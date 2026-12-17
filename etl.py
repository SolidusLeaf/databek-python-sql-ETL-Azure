"""
ETL pipeline: mandat.uzbmb.uz 2025 admission results -> Azure SQL Server.

Extract   : read every CSV in the data folder and stack them into one DataFrame.
Transform : derive `status` from "TR class", convert "Ball" to float, rename columns.
Load      : bulk-insert into a staging table, then MERGE into `abituriyent_2024`
            so re-running the pipeline never creates duplicate rows.

Usage:
    py etl.py                    # full run (needs DB settings in .env / environment)
    py etl.py --dry-run          # extract + transform only, no database
    py etl.py --data-dir path/to/csvs
"""

import argparse
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.types import Float, Integer, NVARCHAR

TARGET_TABLE = "abituriyent_2024"
STAGING_TABLE = "abituriyent_2024_staging"
DEFAULT_DATA_DIR = Path(__file__).parent / "mandat_uzbmb_uz_2025"

# Raw CSV header -> SQL-friendly column name
COLUMN_MAP = {
    "ID": "applicant_id",
    "F.I.SH": "full_name",
    "Ball": "score",
    "Yo'nalish": "direction",
    "Oliy ta'lim muassasasi": "university",
    "Ta'lim tili": "language",
    "Ta'lim shakli": "study_form",
    "TR class": "tr_class",
}

# Column types in SQL Server. NVARCHAR (not VARCHAR) keeps Cyrillic / Uzbek letters intact.
SQL_TYPES = {
    "applicant_id": Integer(),
    "full_name": NVARCHAR(100),
    "score": Float(),
    "direction": NVARCHAR(255),
    "university": NVARCHAR(255),
    "language": NVARCHAR(50),
    "study_form": NVARCHAR(50),
    "tr_class": NVARCHAR(100),
    "status": NVARCHAR(20),
    "source_file": NVARCHAR(100),
}


# --------------------------------------------------------------------------- #
# Extract
# --------------------------------------------------------------------------- #
def extract(data_dir: Path) -> pd.DataFrame:
    files = sorted(data_dir.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No CSV files found in {data_dir}")

    frames = []
    for f in files:
        # dtype=str: read everything as text first, we convert types ourselves in transform()
        df = pd.read_csv(f, dtype=str, keep_default_na=False, encoding="utf-8")
        df["source_file"] = f.name  # lineage: which file the row came from
        frames.append(df)

    combined = pd.concat(frames, ignore_index=True)
    print(f"[extract] {len(files)} files -> {len(combined):,} rows")
    return combined


# --------------------------------------------------------------------------- #
# Transform
# --------------------------------------------------------------------------- #
def classify_status(tr_class: pd.Series) -> pd.Series:
    """table-success -> Grant, table-warning -> Kontrakt, anything else -> Yiqilgan.

    A cell can hold several CSS classes, e.g. "table-success custom-border-info-imt",
    so we look for the class as a separate word instead of testing exact equality.
    """
    def has_class(name: str) -> pd.Series:
        return tr_class.str.contains(rf"(?:^|\s){name}(?:\s|$)", regex=True)

    conditions = [has_class("table-success"), has_class("table-warning")]
    choices = ["Grant", "Kontrakt"]
    return pd.Series(np.select(conditions, choices, default="Yiqilgan"), index=tr_class.index)


def transform(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns=COLUMN_MAP)

    df["status"] = classify_status(df["tr_class"])

    # "110,9" -> "110.9" -> 110.9 ; errors="raise" makes bad values fail loudly
    df["score"] = pd.to_numeric(df["score"].str.replace(",", ".", regex=False), errors="raise").astype(float)
    df["applicant_id"] = pd.to_numeric(df["applicant_id"], errors="raise").astype("int64")

    # "Batafsil" ("Details") is only the text of a link on the website -> no information
    df = df.drop(columns=["Batafsil"])

    # Strip stray whitespace in text columns
    for c in ["full_name", "direction", "university", "language", "study_form", "tr_class"]:
        df[c] = df[c].str.strip()

    df = df[list(SQL_TYPES)]  # fixed column order

    # Natural key: one applicant appears once per program file
    dupes = df.duplicated(["applicant_id", "source_file"]).sum()
    if dupes:
        raise ValueError(f"{dupes} duplicate (applicant_id, source_file) pairs found")

    print(f"[transform] {len(df):,} rows; status counts: {df['status'].value_counts().to_dict()}")
    return df


# --------------------------------------------------------------------------- #
# Load
# --------------------------------------------------------------------------- #
def get_engine() -> Engine:
    """Build a SQLAlchemy engine from environment variables (never hardcoded)."""
    load_dotenv()  # reads .env in the current folder, if present

    server = os.environ["SQL_SERVER"]        # e.g. myserver.database.windows.net
    database = os.environ["SQL_DATABASE"]
    username = os.getenv("SQL_USERNAME", "")
    password = os.getenv("SQL_PASSWORD", "")
    driver = os.getenv("SQL_DRIVER", "ODBC Driver 18 for SQL Server")
    trust_cert = os.getenv("SQL_TRUST_SERVER_CERT", "no")

    query = {"driver": driver, "Encrypt": "yes", "TrustServerCertificate": trust_cert}
    if not username:  # no username -> Windows authentication (for a local test server)
        query["Trusted_Connection"] = "yes"

    # URL.create escapes special characters in the password for us
    url = URL.create(
        "mssql+pyodbc",
        username=username or None,
        password=password or None,
        host=server,
        database=database,
        query=query,
    )
    # fast_executemany sends rows to the server in large batches instead of one by one
    # timeout=60: a paused serverless Azure DB needs up to ~1 min to wake up on first connect
    return create_engine(url, fast_executemany=True, connect_args={"timeout": 60})


CREATE_TARGET_SQL = f"""
IF OBJECT_ID(N'dbo.{TARGET_TABLE}', N'U') IS NULL
CREATE TABLE dbo.{TARGET_TABLE} (
    applicant_id INT           NOT NULL,
    full_name    NVARCHAR(100) NOT NULL,
    score        FLOAT         NOT NULL,
    direction    NVARCHAR(255) NOT NULL,
    university   NVARCHAR(255) NOT NULL,
    language     NVARCHAR(50)  NOT NULL,
    study_form   NVARCHAR(50)  NOT NULL,
    tr_class     NVARCHAR(100) NOT NULL,
    status       NVARCHAR(20)  NOT NULL,
    source_file  NVARCHAR(100) NOT NULL,
    loaded_at    DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_{TARGET_TABLE} PRIMARY KEY (applicant_id, source_file)
);
"""

# Upsert: update rows that exist, insert new ones, delete rows no longer in the source.
MERGE_SQL = f"""
MERGE dbo.{TARGET_TABLE} AS t
USING dbo.{STAGING_TABLE} AS s
   ON t.applicant_id = s.applicant_id AND t.source_file = s.source_file
WHEN MATCHED THEN UPDATE SET
    full_name = s.full_name, score = s.score, direction = s.direction,
    university = s.university, language = s.language, study_form = s.study_form,
    tr_class = s.tr_class, status = s.status, loaded_at = SYSUTCDATETIME()
WHEN NOT MATCHED BY TARGET THEN INSERT
    (applicant_id, full_name, score, direction, university, language,
     study_form, tr_class, status, source_file)
    VALUES (s.applicant_id, s.full_name, s.score, s.direction, s.university, s.language,
            s.study_form, s.tr_class, s.status, s.source_file)
WHEN NOT MATCHED BY SOURCE THEN DELETE;
"""


def load(df: pd.DataFrame, engine: Engine, chunksize: int = 10_000) -> int:
    # 1) Bulk-copy the DataFrame into a fresh staging table
    t0 = time.time()
    df.to_sql(
        STAGING_TABLE, engine, schema="dbo", if_exists="replace",
        index=False, dtype=SQL_TYPES, chunksize=chunksize,
    )
    print(f"[load] staged {len(df):,} rows in {time.time() - t0:.0f}s")

    # 2) Create target (first run only) and MERGE in one transaction
    t0 = time.time()
    with engine.begin() as conn:  # begin() = commit on success, rollback on error
        conn.execute(text(CREATE_TARGET_SQL))
        conn.execute(text(MERGE_SQL))
        conn.execute(text(f"DROP TABLE dbo.{STAGING_TABLE}"))
        db_rows = conn.execute(text(f"SELECT COUNT(*) FROM dbo.{TARGET_TABLE}")).scalar_one()
    print(f"[load] merged into {TARGET_TABLE} in {time.time() - t0:.0f}s")
    return db_rows


# --------------------------------------------------------------------------- #
def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # so Cyrillic prints correctly on Windows

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--dry-run", action="store_true", help="skip the database load")
    args = parser.parse_args()

    df = transform(extract(args.data_dir))

    if args.dry_run:
        print(df.head().to_string())
        print(df.dtypes.to_string())
        return

    db_rows = load(df, get_engine())
    print(f"[check] DataFrame rows = {len(df):,} | table rows = {db_rows:,}")
    if db_rows != len(df):
        raise SystemExit("Row count mismatch!")
    print("[done] OK")


if __name__ == "__main__":
    main()
