# Sage X3 GraphQL Data Extractor: Enterprise GL Pipeline

![Python](https://img.shields.io/badge/Python-3.8+-blue.svg)
![SQL Server](https://img.shields.io/badge/SQL%20Server-ODBC-red.svg)
![GraphQL](https://img.shields.io/badge/GraphQL-API-e10098.svg)

A production-ready data pipeline designed to incrementally extract General Ledger (GL) transactions from Sage X3 via its GraphQL API and stage them into a Microsoft SQL Server database. 

This repository provides a scalable, fault-tolerant architecture for feeding ERP data into Business Intelligence tools like Power BI, completely bypassing the performance bottlenecks associated with direct database connections.

## 📖 The Architecture: Why Do We Need This?

### The Problem: ERP Performance vs. Analytical Reporting
Connecting analytical tools like Power BI directly to an active ERP database (OLTP) is a widely recognized anti-pattern. 
1. **Database Contention:** Power BI queries involve heavy aggregations and table scans. Running these against the live Sage X3 SQL Server causes locking, blocking, and severe performance degradation for end-users trying to post transactions.
2. **API Throttling:** Attempting to connect Power BI directly to the Sage X3 web API often fails at scale. Native BI web connectors struggle with complex cursor-based pagination, token refreshing, and API rate limits.
3. **Hierarchical Complexity:** Sage X3 returns data in nested JSON structures (e.g., a single Document Header containing multiple Lines). BI tools perform poorly when forced to unpack this data on the fly.

### The Solution: An Intermediate Staging Layer
This Python pipeline solves these issues by creating a lightweight Data Warehouse (Staging) layer. 
* **Zero ERP Impact:** The script runs asynchronously, gracefully paginating through the GraphQL API without touching the underlying X3 database engine. 
* **Delta Synchronization:** Using `_updateStamp` tracking, the pipeline only extracts records that have been created or modified since the last successful run (Incremental Sync).
* **Flattened Relational Output:** The script automatically unpacks the nested Header/Line JSON from Sage X3 and uses T-SQL `MERGE` statements to upsert the data into a highly performant, flattened SQL Server table (`stg_gl_entries`).

---

## 📊 Leveraging the Data in Power BI

The primary goal of this pipeline is to prepare data specifically for Power BI consumption. By flattening the Sage X3 Document Headers and Lines into a single `stg_gl_entries` table, the data is instantly ready to be modeled.

### How to Connect and Model:
1. **Connect Power BI to SQL Server:** Open Power BI Desktop, select **Get Data > SQL Server**, and enter your staging server credentials. Import the `stg_gl_entries` table.
2. **Star Schema Readiness:** Because the data is flattened, `stg_gl_entries` acts as your central **Fact Table**. 
3. **Relationships:** You can easily build dimension tables (e.g., a `Dim_Date` table linked to `accounting_date`, or a `Dim_Account` table linked to the `account` column) to create a high-performance Star Schema.
4. **Time Intelligence:** With the granular `accounting_date` and `amount` columns immediately available at the line level, DAX measures for Year-to-Date (YTD), Month-over-Month (MoM), and rolling averages will calculate instantly without the overhead of expanding JSON records.

---

## ⚙️ Features

* **Cursor-Based Pagination:** Handles massive datasets by safely paginating through Sage X3's GraphQL edges.
* **T-SQL MERGE Upserts:** Ensures data integrity. If a historical GL entry is modified in X3, the script updates the existing row in SQL Server rather than creating duplicates or throwing primary key errors.
* **Configuration-Driven:** Authentication, endpoints, batch sizes, and connection strings are managed externally via `config.yaml`, ensuring no hardcoded secrets in the repository.
* **Modular Queries:** GraphQL queries are stored as independent `.graphql` files for easy testing in tools like Postman or Insomnia.

---

## 🚀 Installation & Setup

### 1. Prerequisites
* Python 3.8+
* [ODBC Driver 17 for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server) installed on the executing machine.
* A target SQL Server instance with a dedicated database (e.g., `X3_DataWarehouse`).

### 2. Environment Setup
Clone the repository and install the required dependencies:
```bash
git clone [https://github.com/yourusername/sage-x3-gl-extractor.git](https://github.com/yourusername/sage-x3-gl-extractor.git)
cd sage-x3-gl-extractor
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configuration
Copy the provided configuration template and update it with your environment details:

YAML
# config.yaml
```bash
sage_x3:
  endpoint: "https://your-syracuse-server:8124/api1/v1/graphql"
  auth_token: "YOUR_OAUTH_TOKEN_HERE" 

extraction:
  batch_size: 100
  default_start_date: "2024-01-01T00:00:00Z"

database:
  driver: "{ODBC Driver 17 for SQL Server}"
  server: "YOUR_SQL_SERVER_NAME"
  database: "X3_DataWarehouse"
  trusted_connection: "yes" # Set to 'no' to use explicit username/password below
  username: ""
  password: ""
```
### 4. Execution
Run the extractor manually or schedule it via Windows Task Scheduler / SQL Server Agent:

```bash
python src/x3_extractor.py
```
### 5. 🛠 Extensibility
This framework can easily be extended to other Sage X3 entities (Sales Orders, Inventory, Business Partners).

Add a new .graphql query file in the /queries folder.

Add a new CREATE TABLE schema in the _init_db() method.

Duplicate and modify the fetch/stage methods to map the new JSON response to your new SQL table.