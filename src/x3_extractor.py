import requests
import pyodbc
import yaml
from pathlib import Path
from typing import Dict, Any

class SageX3DataExtractor:
    def __init__(self, config_path: str = "../config.yaml"):
        self.config = self._load_config(config_path)
        self.base_url = self.config['sage_x3']['endpoint']
        self.headers = {
            "Authorization": f"Bearer {self.config['sage_x3']['auth_token']}",
            "Content-Type": "application/json"
        }
        self.conn_str = self._build_connection_string()
        self._init_db()

    def _load_config(self, filepath: str) -> Dict[str, Any]:
        try:
            with open(filepath, 'r') as file:
                return yaml.safe_load(file)
        except FileNotFoundError:
            raise FileNotFoundError(f"Configuration file not found at {filepath}.")

    def _build_connection_string(self) -> str:
        """Builds the ODBC connection string from config."""
        db_cfg = self.config['database']
        conn_str = f"DRIVER={db_cfg['driver']};SERVER={db_cfg['server']};DATABASE={db_cfg['database']};"
        if db_cfg.get('trusted_connection', '').lower() == 'yes':
            conn_str += "Trusted_Connection=yes;"
        else:
            conn_str += f"UID={db_cfg['username']};PWD={db_cfg['password']};"
        return conn_str

    def _load_query(self, query_filename: str) -> str:
        query_path = Path(__file__).parent.parent / "queries" / query_filename
        with open(query_path, 'r') as file:
            return file.read()

    def _init_db(self):
        """Initializes tables in SQL Server if they do not exist."""
        with pyodbc.connect(self.conn_str) as conn:
            cursor = conn.cursor()
            
            # Create Watermark Table
            cursor.execute("""
                IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='sync_watermarks' and xtype='U')
                CREATE TABLE sync_watermarks (
                    entity_name VARCHAR(50) PRIMARY KEY,
                    last_sync_stamp VARCHAR(50)
                )
            """)
            
            # Create GL Entries Staging Table
            cursor.execute("""
                IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='stg_gl_entries' and xtype='U')
                CREATE TABLE stg_gl_entries (
                    document_number VARCHAR(100),
                    line_number INT,
                    company VARCHAR(10),
                    site VARCHAR(10),
                    document_type VARCHAR(20),
                    accounting_date DATE,
                    account VARCHAR(50),
                    amount DECIMAL(18,4),
                    description NVARCHAR(255),
                    update_stamp VARCHAR(50),
                    PRIMARY KEY (document_number, line_number)
                )
            """)
            conn.commit()

    def get_last_watermark(self, entity_name: str) -> str:
        with pyodbc.connect(self.conn_str) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT last_sync_stamp FROM sync_watermarks WHERE entity_name = ?", (entity_name,))
            result = cursor.fetchone()
            return result[0] if result else self.config['extraction']['default_start_date']

    def update_watermark(self, entity_name: str, new_stamp: str):
        """Uses T-SQL MERGE for upserting the high-water mark."""
        merge_sql = """
            MERGE INTO sync_watermarks AS target
            USING (SELECT ? AS entity_name, ? AS last_sync_stamp) AS source
            ON target.entity_name = source.entity_name
            WHEN MATCHED THEN
                UPDATE SET last_sync_stamp = source.last_sync_stamp
            WHEN NOT MATCHED THEN
                INSERT (entity_name, last_sync_stamp)
                VALUES (source.entity_name, source.last_sync_stamp);
        """
        with pyodbc.connect(self.conn_str) as conn:
            cursor = conn.cursor()
            cursor.execute(merge_sql, (entity_name, new_stamp))
            conn.commit()

    def fetch_gl_entries_incrementally(self):
        entity = "GLEntry"
        last_sync = self.get_last_watermark(entity)
        batch_size = self.config['extraction']['batch_size']
        
        print(f"Starting extraction for GL Entries updated after: {last_sync}")

        has_next_page = True
        after_cursor = None
        highest_stamp_in_run = last_sync
        query_template = self._load_query("gl_entries.graphql")

        while has_next_page:
            variables = {"first": batch_size, "after": after_cursor, "filterDate": last_sync}

            try:
                response = requests.post(self.base_url, headers=self.headers, json={"query": query_template, "variables": variables})
                response.raise_for_status()
                data = response.json()
            except requests.exceptions.RequestException as e:
                print(f"API Request failed: {e}")
                break

            gl_data = data.get("data", {}).get("x3Finance", {}).get("accountingEntry", {}).get("query", {})
            edges = gl_data.get("edges", [])
            page_info = gl_data.get("pageInfo", {})

            if not edges:
                print("No new records found.")
                break

            self._stage_gl_entries(edges)

            for edge in edges:
                stamp = edge["node"]["_updateStamp"]
                if stamp > highest_stamp_in_run:
                    highest_stamp_in_run = stamp

            has_next_page = page_info.get("hasNextPage", False)
            after_cursor = page_info.get("endCursor")
            print(f"Processed batch of {len(edges)} GL headers. More pages: {has_next_page}")

        self.update_watermark(entity, highest_stamp_in_run)
        print(f"Incremental sync complete. High watermark set to {highest_stamp_in_run}")

    def _stage_gl_entries(self, edges: list):
        """Uses T-SQL MERGE to accurately upsert GL Lines into SQL Server."""
        merge_sql = """
            MERGE INTO stg_gl_entries AS target
            USING (SELECT ? AS doc_num, ? AS line_num, ? AS company, ? AS site, 
                          ? AS doc_type, ? AS acct_date, ? AS account, ? AS amt, 
                          ? AS descr, ? AS stamp) AS source
            ON target.document_number = source.doc_num AND target.line_number = source.line_num
            WHEN MATCHED THEN
                UPDATE SET 
                    company = source.company,
                    site = source.site,
                    document_type = source.doc_type,
                    accounting_date = source.acct_date,
                    account = source.account,
                    amount = source.amt,
                    description = source.descr,
                    update_stamp = source.stamp
            WHEN NOT MATCHED THEN
                INSERT (document_number, line_number, company, site, document_type, 
                        accounting_date, account, amount, description, update_stamp)
                VALUES (source.doc_num, source.line_num, source.company, source.site, 
                        source.doc_type, source.acct_date, source.account, source.amt, 
                        source.descr, source.stamp);
        """
        
        with pyodbc.connect(self.conn_str) as conn:
            cursor = conn.cursor()
            for edge in edges:
                node = edge["node"]
                doc_num = node.get("documentNumber")
                company = node.get("company")
                site = node.get("site")
                doc_type = node.get("documentType")
                acct_date = node.get("accountingDate")
                update_stamp = node.get("_updateStamp")
                
                for line in node.get("lines", []):
                    # Execute the MERGE for each line. 
                    cursor.execute(merge_sql, (
                        doc_num, line.get("lineNumber"), company, site, doc_type, 
                        acct_date, line.get("account"), line.get("amount"), 
                        line.get("description"), update_stamp
                    ))
            conn.commit()

if __name__ == "__main__":
    extractor = SageX3DataExtractor()
    extractor.fetch_gl_entries_incrementally()