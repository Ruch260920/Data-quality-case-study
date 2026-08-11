"""
load_to_duckdb.py
=================

Loads the data-quality pipeline output into a DuckDB database and builds the
analytical views that Power BI consumes.

Pipeline position
-----------------
    src/data_quality_pipeline.py  ->  output/processed_data_quality.xlsx
    src/load_to_duckdb.py         ->  output/dq.duckdb  (this file)
    sql/analytics.sql             ->  analytical views inside that database
    Power BI                      ->  reads the views

Why a database sits between Python and Power BI
-----------------------------------------------
Reading the workbook straight into Power BI works, but it pushes every
aggregation into DAX, where it is hard to test and impossible to reuse. Landing
the output in a database means the rule-level and record-level aggregations are
expressed once, in SQL, and can be verified with a query rather than by reading
a chart.

Why DuckDB rather than a server database
----------------------------------------
The dataset is 372 rows. A client-server database would add credentials, a
service to keep running, and a network hop, in exchange for concurrency and
durability guarantees this workload does not need. DuckDB runs in-process and
stores the whole database in one file that can sit next to the code. The SQL is
close enough to standard that moving to PostgreSQL later is a connection-string
change plus a handful of dialect fixes.

Usage
-----
    pip install duckdb pandas openpyxl
    python src/load_to_duckdb.py
    python src/load_to_duckdb.py --verify-only
    python src/load_to_duckdb.py --sql-only     # rebuild views, skip reload
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

import duckdb
import pandas as pd

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKBOOK_PATH = PROJECT_ROOT / "output" / "processed_data_quality.xlsx"
DATABASE_PATH = PROJECT_ROOT / "output" / "dq.duckdb"
ANALYTICS_SQL_PATH = PROJECT_ROOT / "sql" / "analytics.sql"

# Row counts the pipeline reports. The load is rejected if these do not match,
# so a stale or partial workbook cannot silently reach the report.
EXPECTED_ROWS = {
    "processed_data": 372,
    "dq_issues": 168,
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("load_to_duckdb")


# ---------------------------------------------------------------------------
# Column handling
# ---------------------------------------------------------------------------

def normalise_column(name: str) -> str:
    """Convert a source column name to lowercase snake_case.

        REVENUE              -> revenue
        unit_REVENUE         -> unit_revenue
        C01_missing_revenue  -> c01_missing_revenue

    Normalising once here means no SQL downstream needs quoted identifiers,
    and the same query works if the project later moves to PostgreSQL, which
    folds unquoted identifiers to lowercase anyway.
    """
    name = re.sub(r"[^\w]+", "_", name.strip())
    return re.sub(r"_+", "_", name).strip("_").lower()


BOOLEAN_HINTS = (
    "dq_", "c01_", "c02_", "c03_", "s0", "v0",
    "has_", "requires_", "_flag", "standard", "inconsistent",
)

TRUTHY = {"true", "t", "yes", "y", "1", "1.0"}
FALSY = {"false", "f", "no", "n", "0", "0.0", "", "nan", "none", "<na>"}


def coerce_booleans(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Convert flag-looking columns to a real boolean dtype.

    Excel round-trips booleans inconsistently: the same pipeline can emit
    True/False, "True"/"False" and 1/0 in different columns depending on how
    each was constructed. Left alone, some arrive in DuckDB as VARCHAR and
    then fail every `= TRUE` predicate silently.
    """
    converted: list[str] = []

    for col in df.columns:
        if df[col].dtype == bool:
            converted.append(col)
            continue

        if not any(hint in col for hint in BOOLEAN_HINTS):
            continue

        values = df[col].astype(str).str.strip().str.lower()
        if set(values.unique()).issubset(TRUTHY | FALSY):
            df[col] = values.map(
                lambda v: True if v in TRUTHY else (False if v in FALSY else None)
            ).astype("boolean")
            converted.append(col)

    return df, converted


def read_sheet(sheet_name: str, table_name: str) -> pd.DataFrame:
    """Read one sheet from the pipeline workbook and prepare it for loading."""
    if not WORKBOOK_PATH.exists():
        raise FileNotFoundError(
            f"{WORKBOOK_PATH} not found. Run src/data_quality_pipeline.py first."
        )

    df = pd.read_excel(WORKBOOK_PATH, sheet_name=sheet_name)
    df.columns = [normalise_column(c) for c in df.columns]

    # providerkey is forced to text deliberately. The source mixes numeric keys
    # (19457) with ticker-style keys (20MICRONS.NS). Type inference over that
    # column destroys the minority format: when Power Query first read this
    # workbook it sampled the leading rows, saw only digits, committed to a
    # 64-bit integer and errored 39% of the column. Identifiers are not
    # arithmetic values.
    if "providerkey" in df.columns:
        df["providerkey"] = (
            df["providerkey"].astype(str)
            .str.replace(r"\.0$", "", regex=True)      # 19457.0 -> 19457
            .str.strip()
            .replace({"nan": None, "None": None})
        )

    df, booleans = coerce_booleans(df)

    expected = EXPECTED_ROWS.get(table_name)
    if expected is not None and len(df) != expected:
        raise ValueError(
            f"{sheet_name}: expected {expected} rows, found {len(df)}. "
            "The workbook is stale or the pipeline output changed. Re-run the "
            "pipeline, and update EXPECTED_ROWS only if the change is intended."
        )

    log.info("  %-16s %3d rows, %2d columns", sheet_name, len(df), len(df.columns))
    if booleans:
        log.info("  %-16s booleans: %s", "", ", ".join(booleans))

    return df


# ---------------------------------------------------------------------------
# SQL execution
# ---------------------------------------------------------------------------

def split_statements(script: str) -> list[str]:
    """Split a SQL script into statements, ignoring comments.

    Executed one at a time so a failure reports which statement broke rather
    than failing the whole script anonymously.
    """
    without_block = re.sub(r"/\*.*?\*/", "", script, flags=re.DOTALL)
    without_line = re.sub(r"--[^\n]*", "", without_block)
    return [s.strip() for s in without_line.split(";") if s.strip()]


def run_analytics_sql(conn: duckdb.DuckDBPyConnection) -> None:
    """Execute sql/analytics.sql to build the analytical views."""
    if not ANALYTICS_SQL_PATH.exists():
        log.warning("%s not found — skipping view creation", ANALYTICS_SQL_PATH)
        return

    statements = split_statements(ANALYTICS_SQL_PATH.read_text(encoding="utf-8"))
    log.info("Building views from %s (%d statements)",
             ANALYTICS_SQL_PATH.name, len(statements))

    for index, statement in enumerate(statements, start=1):
        try:
            conn.execute(statement)
        except Exception as exc:                            # noqa: BLE001
            name = re.search(
                r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(\w+)",
                statement, re.IGNORECASE,
            )
            label = name.group(1) if name else f"statement {index}"
            log.error("Failed building %s", label)
            log.error("  %s", str(exc).splitlines()[0])
            log.error(
                "  If this is a missing column, check the actual column names "
                "with:  DESCRIBE processed_data;"
            )
            raise

    log.info("  %d views built", len(statements))


# ---------------------------------------------------------------------------
# Integrity checks
# ---------------------------------------------------------------------------

def check_keys(conn: duckdb.DuckDBPyConnection) -> bool:
    """Validate the star schema's key assumptions.

    DuckDB does not support adding a primary key to an existing table, so the
    constraints are enforced as checks rather than declared. The join key must
    be unique on the dimension side, or Power BI silently infers a
    many-to-many relationship and every count downstream is wrong.
    """
    passed = True

    duplicates = conn.execute("""
        SELECT record_id, COUNT(*) AS occurrences
        FROM processed_data
        GROUP BY record_id
        HAVING COUNT(*) > 1
    """).fetchall()

    if duplicates:
        log.error("  record_id is NOT unique in processed_data (%d duplicates)",
                  len(duplicates))
        passed = False
    else:
        log.info("  record_id unique in processed_data")

    orphans = conn.execute("""
        SELECT COUNT(*) FROM dq_issues i
        LEFT JOIN processed_data p USING (record_id)
        WHERE p.record_id IS NULL
    """).fetchone()[0]

    if orphans:
        log.error("  %d issues reference a record that does not exist", orphans)
        passed = False
    else:
        log.info("  no orphaned issues")

    return passed


VERIFICATION_QUERIES = {
    "Headline KPIs":            "SELECT * FROM v_kpi_headline",
    "Remediation funnel":       "SELECT * FROM v_remediation_funnel",
    "Funnel partition check":   "SELECT * FROM v_check_funnel_partition",
    "Rule Pareto":              "SELECT * FROM v_rule_pareto",
    "Fiscal period formats":    "SELECT * FROM v_fiscal_format_distribution",
    "Python vs SQL":            "SELECT * FROM v_reconciliation_summary",
    "Duplicate keys":           "SELECT * FROM v_check_uniqueness",
    "Duplicate company-year":   "SELECT * FROM v_check_duplicate_period",
    "Orphaned issues":          "SELECT * FROM v_check_orphan_issues",
}

MUST_BE_EMPTY = {
    "Duplicate keys", "Duplicate company-year", "Orphaned issues",
}


def verify(conn: duckdb.DuckDBPyConnection) -> bool:
    """Run the verification queries and print the results."""
    all_passed = True

    for label, query in VERIFICATION_QUERIES.items():
        print(f"\n--- {label} ---")
        try:
            df = conn.execute(query).fetchdf()
        except Exception as exc:                            # noqa: BLE001
            print(f"  UNAVAILABLE: {str(exc).splitlines()[0]}")
            all_passed = False
            continue

        if df.empty:
            if label in MUST_BE_EMPTY:
                print("  PASS (no rows, as expected)")
            else:
                print("  (no rows)")
        else:
            if label in MUST_BE_EMPTY:
                print(f"  FAIL — {len(df)} row(s) returned, expected none")
                all_passed = False
            print(df.to_string(index=False))

    # The three remediation outcomes must partition the population exactly.
    try:
        row = conn.execute("SELECT * FROM v_check_funnel_partition").fetchone()
        total, stages, unclassified, passed = row[0], row[1], row[2], row[3]
        print("\n--- Funnel partition ---")
        if passed:
            print(f"  PASS  {stages} == {total}")
        else:
            print(f"  FAIL  {stages} != {total}  "
                  f"({unclassified} records unclassified)")
            print("  The three outcome flags overlap or leave a gap. "
                  "Check the CASE order in v_record_outcome.")
            all_passed = False
    except Exception:                                       # noqa: BLE001
        pass

    return all_passed


def export_for_powerbi(conn: duckdb.DuckDBPyConnection) -> None:
    """Write CSV copies of the reporting views.

    Power BI can read the .duckdb file over ODBC, but flat exports keep the
    report portable and let a reviewer inspect the numbers without installing
    anything.
    """
    export_dir = PROJECT_ROOT / "output" / "bi"
    export_dir.mkdir(parents=True, exist_ok=True)

    views = [
        "v_record_scorecard",
        "v_rule_summary",
        "v_rule_pareto",
        "v_dimension_summary",
        "v_company_summary",
        "v_yearly_trend",
        "v_remediation_funnel_stages",
        "v_reconciliation",
        "v_fiscal_format_distribution",
    ]

    for view in views:
        try:
            target = export_dir / f"{view.removeprefix('v_')}.csv"
            conn.execute(
                f"COPY (SELECT * FROM {view}) TO '{target.as_posix()}' "
                "(HEADER, DELIMITER ',')"
            )
        except Exception as exc:                            # noqa: BLE001
            log.warning("  export skipped for %s: %s",
                        view, str(exc).splitlines()[0])

    log.info("  CSV exports written to %s", export_dir)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true",
                        help="Run verification against the existing database.")
    parser.add_argument("--sql-only", action="store_true",
                        help="Rebuild views without reloading the tables.")
    parser.add_argument("--no-export", action="store_true",
                        help="Skip writing CSV exports.")
    args = parser.parse_args()

    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(DATABASE_PATH))
    log.info("Database: %s", DATABASE_PATH)

    try:
        if args.verify_only:
            return 0 if verify(conn) else 1

        if not args.sql_only:
            log.info("Reading %s", WORKBOOK_PATH.name)
            processed = read_sheet("Processed_Data", "processed_data")
            issues = read_sheet("DQ_Issues", "dq_issues")

            log.info("Loading tables")
            conn.register("processed_df", processed)
            conn.register("issues_df", issues)
            conn.execute(
                "CREATE OR REPLACE TABLE processed_data AS "
                "SELECT * FROM processed_df"
            )
            conn.execute(
                "CREATE OR REPLACE TABLE dq_issues AS SELECT * FROM issues_df"
            )
            conn.unregister("processed_df")
            conn.unregister("issues_df")
            log.info("  tables written")

            log.info("Checking key integrity")
            if not check_keys(conn):
                log.error("Key integrity failed — stopping before view creation")
                return 1

        run_analytics_sql(conn)

        if not args.no_export:
            export_for_powerbi(conn)

    except Exception as exc:                                # noqa: BLE001
        log.error("Load failed: %s", exc)
        return 1

    log.info("Load complete — running verification")
    passed = verify(conn)

    print("\n" + ("All checks passed." if passed
                  else "One or more checks failed — see above."))
    print(f"\nDatabase:  {DATABASE_PATH}")
    print(f"CSV views: {PROJECT_ROOT / 'output' / 'bi'}")
    print("Power BI:  Get Data -> Text/CSV -> output/bi/*.csv")
    print("Inspect:   duckdb output/dq.duckdb   then   DESCRIBE processed_data;")

    conn.close()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
