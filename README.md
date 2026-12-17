# UZBMB 2025 admission results → Azure SQL (ETL)

A Python ETL pipeline that reads the admission results scraped from
[mandat.uzbmb.uz](https://mandat.uzbmb.uz), cleans them with pandas, and loads them
into the `abituriyent_2024` table in Azure SQL Server.

## Data

| | |
|---|---|
| Source | `mandat_uzbmb_uz_2025.zip` |
| CSV files | **4,354** (one file per university × program × language × study form) |
| Total rows | **1,088,341** |
| Unique applicants (`ID`) | 287,597 (one applicant can apply to several programs) |

Every file has the same header:
`ID, F.I.SH, Ball, Yo'nalish, Oliy ta'lim muassasasi, Ta'lim tili, Ta'lim shakli, Batafsil, TR class`

## What the pipeline does

**Extract.** It reads every `*.csv` in the data folder and concatenates them into one DataFrame.
A `source_file` column records which file each row came from.

**Transform**
- `status` is derived from `TR class`:

  | `TR class` contains | `status` | rows |
  |---|---|---|
  | `table-success` | Grant | 28,655 |
  | `table-warning` | Kontrakt | 99,829 |
  | anything else (`table-danger`, `table-secondary`) | Yiqilgan | 959,857 |

  Some cells hold an extra CSS class, for example `table-success custom-border-info-imt`
  (10,975 of the Grant and Kontrakt rows). Because of this, the check looks for the class as a separate word
  instead of requiring exact equality.
- `Ball` → `score`: the decimal comma becomes a dot, then the value is converted to float (`110,9` → `110.9`).
- Columns are renamed to SQL-friendly names. `Batafsil` is dropped because it is only the text "Details" from a link.

**Load**
1. `df.to_sql()` bulk-inserts the rows into a staging table (`fast_executemany`).
2. In a single transaction, `MERGE` moves the rows into `abituriyent_2024`, using the primary key
   `(applicant_id, source_file)`. Existing rows are updated, new rows are inserted, and rows that
   are no longer in the source are deleted.
3. The staging table is dropped. The script checks that the table row count equals the DataFrame row count.

Re-running the pipeline therefore **never creates duplicates**. The primary key guarantees this at the database level.

### Table `abituriyent_2024`

| column | type | from |
|---|---|---|
| applicant_id | INT | ID |
| full_name | NVARCHAR(100) | F.I.SH |
| score | FLOAT | Ball |
| direction | NVARCHAR(255) | Yo'nalish |
| university | NVARCHAR(255) | Oliy ta'lim muassasasi |
| language | NVARCHAR(50) | Ta'lim tili |
| study_form | NVARCHAR(50) | Ta'lim shakli |
| tr_class | NVARCHAR(100) | TR class (raw value, kept for reference) |
| status | NVARCHAR(20) | derived |
| source_file | NVARCHAR(100) | CSV file name |
| loaded_at | DATETIME2 | load time (UTC) |

Primary key: `(applicant_id, source_file)`

## How to run

### 1. Prerequisites
- Python 3.10+
- [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server)
- An Azure SQL database. In its firewall settings, allow your client IP address.

### 2. Install

```bash
git clone <this-repo-url>
cd databek-python-sql-ETL-Azure
pip install -r requirements.txt
```

### 3. Get the data
Extract `mandat_uzbmb_uz_2025.zip` into the project folder, so the CSVs are in
`./mandat_uzbmb_uz_2025/*.csv`. The data is not committed to git. You can also point
the script to another folder with `--data-dir`.

### 4. Configure the connection
Connection details come **only from environment variables**. Copy the template and fill it in:

```bash
cp .env.example .env
```

```
SQL_SERVER=your-server.database.windows.net
SQL_DATABASE=your-database
SQL_USERNAME=your-user
SQL_PASSWORD=your-password
```

`.env` is in `.gitignore`. Regular environment variables also work and take priority over `.env`.

### 5. Run

```bash
python etl.py --dry-run   # extract + transform only, prints a preview (no DB needed)
python etl.py             # full ETL into Azure SQL
```

Expected output:

```
[extract] 4354 files -> 1,088,341 rows
[transform] 1,088,341 rows; status counts: {'Yiqilgan': 959857, 'Kontrakt': 99829, 'Grant': 28655}
[load] staged 1,088,341 rows in 32s
[load] merged into abituriyent_2024 in 11s
[check] DataFrame rows = 1,088,341 | table rows = 1,088,341
[done] OK
```

Timing: about 50 s against a local SQL Server, and **about 8–9 minutes against Azure SQL**
(free / serverless tier, measured on a home connection). Most of that time is the network upload in the staging step.

### Verify in SQL

```sql
SELECT COUNT(*) FROM dbo.abituriyent_2024;                         -- 1088341
SELECT status, COUNT(*) FROM dbo.abituriyent_2024 GROUP BY status;
-- duplicates check: must return 0 rows
SELECT applicant_id, source_file, COUNT(*) FROM dbo.abituriyent_2024
GROUP BY applicant_id, source_file HAVING COUNT(*) > 1;
```

## Analysis (`analysis.sql`)

`analysis.sql` answers four questions about the loaded table. All queries are T-SQL and run directly on
`abituriyent_2024`. To run them, open the file in VS Code with the **SQL Server (mssql)** extension (or the
Azure Portal Query editor), connect to the same database, and run each query separately.

> **Note on counting.** Each row is one *application* (applicant × program), not one person:
> 1,088,341 rows come from 287,597 unique applicants. The percentages and rates below are therefore
> shares of applications.

Percentages and average scores are rounded to two decimal places.

### 1. Distribution by status

```sql
WITH counts AS (
    SELECT COUNT(*) AS total_count FROM abituriyent_2024
)
SELECT status, ROUND(100.0*COUNT(*)/(SELECT total_count FROM counts), 2) AS percentage
FROM abituriyent_2024
GROUP BY status
```

| status | rows | percentage |
|---|---|---|
| Yiqilgan | 959,857 | 88.19 |
| Kontrakt | 99,829 | 9.17 |
| Grant | 28,655 | 2.63 |
| **Total** | **1,088,341** | **99.99** |

**Conclusion.** 88.19% of applications were not admitted, 9.17% were admitted on a contract and only 2.63% on a state grant.

*About the 99.99%:* the group counts add up exactly to the table total (1,088,341), so no rows are missing.
The 0.01 gap appears only because each share is rounded separately. Changing data types doesn't remove it.
Assigning the leftover 0.01 to the largest group (Yiqilgan → 88.20) would make the total exactly 100.00.
The proof queries are included as comments in `analysis.sql`.

### 2. University ranking (highest average grant score)

```sql
SELECT university, ROUND(AVG(score), 2) AS avg_score, COUNT(*) AS total_students
FROM abituriyent_2024
WHERE status = 'Grant'
GROUP BY university
HAVING COUNT(*) >= 100
ORDER BY avg_score DESC
```

| university | avg_score | total_students |
|---|---|---|
| Samarqand davlat chet tillar instituti | 168.84 | 468 |

**Conclusion.** Among universities with at least 100 grant admissions, *Samarqand davlat chet tillar instituti*
has the highest average grant score (168.84 across 468 grant students), so winning a grant there was the hardest.

*Why `HAVING COUNT(*) >= 100`:* without it, small branch faculties (sometimes with only 2 grant students) appear
at the top, but their averages are not reliable. The filter keeps only universities with enough grant students
for a meaningful average.

### 3. Breakdown by field of study

**Chosen field:** `Yurisprudensiya` (Law)

```sql
SELECT TOP(1) applicant_id, full_name, MAX(score) AS max_score
FROM abituriyent_2024
WHERE status = 'Yiqilgan' AND direction = 'Yurisprudensiya'
GROUP BY applicant_id, full_name
ORDER BY max_score DESC
```

| applicant_id | full_name | max_score |
|---|---|---|
| 5565525 | XOLMAMATOV A. B. | 214.8 |

**Conclusion.** The highest-scoring applicant in *Yurisprudensiya* who was not admitted is XOLMAMATOV A. B.
with 214.8 points. A high score alone does not guarantee a spot: in the same direction, ORÍNBAEV A. B.
received a state grant with a lower score of 192.7.

*Bonus:* `analysis.sql` also has a query that finds, for every direction, the top rejected score that is higher
than the top admitted score.

### 4. Language of instruction and results

```sql
SELECT language,
       COUNT(*) AS total_students,
       SUM(CASE WHEN status IN ('Kontrakt', 'Grant') THEN 1 ELSE 0 END) AS admitted_students,
       SUM(CASE WHEN status = 'Grant' THEN 1 ELSE 0 END) AS grant_students,
       ROUND(
        100.0 * SUM(CASE WHEN status = 'Grant' THEN 1 ELSE 0 END) /
        SUM(CASE WHEN status IN ('Kontrakt', 'Grant') THEN 1 ELSE 0 END)
        ,2) AS grant_rate
FROM abituriyent_2024
WHERE language IN ('O''zbekcha', N'Русский')
GROUP BY language;
```

| language | total_students | admitted_students | grant_students | grant_rate |
|---|---|---|---|---|
| O'zbekcha | 970311 | 113050 | 25712 | 22.74 |
| Русский | 87843 | 10342 | 1469 | 14.20 |

**Metric:** grant rate = grant admissions ÷ all admissions (Grant + Kontrakt) within each language group.
Both groups are compared with the same metric.

**Conclusion.** Among admitted applicants, 22.74% of the Uzbek-language group received a state grant, compared with
14.20% of the Russian-language group: a gap of 8.54 percentage points. This shows that the groups' results differ,
but not that language itself causes the difference. The two groups may apply to different universities and directions,
each with its own number of grant seats.

*Technical note:* the Cyrillic literal needs the `N` prefix (`N'Русский'`). Without it, SQL Server converts the
string to the database's Latin code page (`???????`), and the filter matches nothing.

## Project files

```
etl.py             the pipeline (extract / transform / load)
analysis.sql       SQL queries answering the four analysis questions
requirements.txt   Python dependencies
.env.example       template for connection settings
README.md          this file
```