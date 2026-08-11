from pathlib import Path
from datetime import datetime, date
import re

import pandas as pd


# ============================================================
# Project paths
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FILE = BASE_DIR / "data" / "CaseStudy_Quality_sample25 1.xlsx"
OUTPUT_FILE = BASE_DIR / "output" / "processed_data_quality.xlsx"


# ============================================================
# Expected input schema
# ============================================================

EXPECTED_COLUMNS = [
    "timevalue",
    "providerkey",
    "companynameofficial",
    "fiscalperiodend",
    "operationstatustype",
    "ipostatustype",
    "geonameen",
    "industrycode",
    "REVENUE",
    "unit_REVENUE",
]


# ============================================================
# Rule definitions
# ============================================================

RULEBOOK = [
    {
        "rule_id": "C01",
        "dimension": "Completeness",
        "rule_name": "Missing Revenue",
        "condition": "REVENUE is null",
        "severity": "High",
        "action": "Flag for review",
    },
    {
        "rule_id": "C02",
        "dimension": "Completeness",
        "rule_name": "Missing Revenue Currency",
        "condition": "REVENUE is available but unit_REVENUE is null",
        "severity": "High",
        "action": "Flag for review",
    },
    {
        "rule_id": "C03",
        "dimension": "Completeness",
        "rule_name": "Missing Company Name",
        "condition": "companynameofficial is null or blank",
        "severity": "High",
        "action": "Flag for review",
    },
    {
        "rule_id": "V01",
        "dimension": "Validity",
        "rule_name": "Negative Revenue",
        "condition": "REVENUE < 0",
        "severity": "High",
        "action": "Flag for review",
    },
    {
        "rule_id": "V02",
        "dimension": "Validity",
        "rule_name": "Zero Revenue",
        "condition": "REVENUE = 0",
        "severity": "Medium",
        "action": "Flag for review",
    },
    {
        "rule_id": "S01",
        "dimension": "Consistency",
        "rule_name": "Country Inconsistency",
        "condition": "Country differs from provider historical baseline",
        "severity": "Medium",
        "action": "Flag for review",
    },
    {
        "rule_id": "S02",
        "dimension": "Consistency",
        "rule_name": "Currency Inconsistency",
        "condition": "Currency differs from provider historical baseline",
        "severity": "High",
        "action": "Flag for review",
    },
    {
        "rule_id": "S03",
        "dimension": "Consistency",
        "rule_name": "Fiscal Period Format",
        "condition": "fiscalperiodend supplied as full date rather than DD-MMM",
        "severity": "Low",
        "action": "Standardize and retain original",
    },
]


RULE_COLUMN_MAP = {
    "C01": "C01_missing_revenue",
    "C02": "C02_missing_revenue_currency",
    "C03": "C03_missing_company_name",
    "V01": "V01_negative_revenue",
    "V02": "V02_zero_revenue",
    "S01": "S01_country_inconsistent",
    "S02": "S02_currency_inconsistent",
    "S03": "S03_fiscal_period_format",
}


SEVERITY_RANK = {
    "None": 0,
    "Low": 1,
    "Medium": 2,
    "High": 3,
}


# ============================================================
# Input validation
# ============================================================

def validate_schema(df):
    missing_columns = [
        column
        for column in EXPECTED_COLUMNS
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required columns: {missing_columns}"
        )


def load_data(file_path):
    if not file_path.exists():
        raise FileNotFoundError(
            f"Input file not found: {file_path}"
        )

    df = pd.read_excel(file_path)

    validate_schema(df)

    # providerkey is an identifier, not a numeric measure.
    # Standardize mixed source types to pandas string dtype.
    df["providerkey"] = (
        df["providerkey"]
        .astype("string")
        .str.strip()
    )

    print(f"Loaded {len(df)} records.")

    return df


# ============================================================
# Helper functions
# ============================================================

def most_common_value(series):
    values = series.dropna()

    if values.empty:
        return None

    modes = values.mode()

    if modes.empty:
        return None

    return modes.iloc[0]


# ============================================================
# Record ID
# ============================================================

def add_record_id(df):
    df = df.copy()

    if "record_id" not in df.columns:
        df.insert(
            0,
            "record_id",
            range(1, len(df) + 1),
        )

    return df


# ============================================================
# Historical baselines
# ============================================================

def add_historical_baselines(df):
    df = df.copy()

    expected_currency = (
        df.groupby(
            "providerkey",
            dropna=False,
        )["unit_REVENUE"]
        .agg(most_common_value)
    )

    expected_country = (
        df.groupby(
            "providerkey",
            dropna=False,
        )["geonameen"]
        .agg(most_common_value)
    )

    df["expected_currency"] = (
        df["providerkey"]
        .map(expected_currency)
    )

    df["expected_country"] = (
        df["providerkey"]
        .map(expected_country)
    )

    return df


# ============================================================
# Fiscal period functions
# ============================================================

def identify_fiscal_format(value):
    if pd.isna(value):
        return "Missing"

    if isinstance(
        value,
        (pd.Timestamp, datetime, date),
    ):
        return "Full date"

    value = str(value).strip()

    if re.fullmatch(
        r"\d{2}-[A-Za-z]{3}",
        value,
    ):
        return "DD-MMM"

    parsed = pd.to_datetime(
        value,
        errors="coerce",
    )

    if pd.notna(parsed):
        return "Full date"

    return "Unrecognized"


def normalize_fiscal_period(value):
    if pd.isna(value):
        return None

    if isinstance(
        value,
        (pd.Timestamp, datetime, date),
    ):
        return value.strftime("%d-%b")

    value = str(value).strip()

    if re.fullmatch(
        r"\d{2}-[A-Za-z]{3}",
        value,
    ):
        return value

    parsed = pd.to_datetime(
        value,
        errors="coerce",
    )

    if pd.notna(parsed):
        return parsed.strftime("%d-%b")

    return None


def prepare_fiscal_period(df):
    df = df.copy()

    df["fiscalperiod_format"] = (
        df["fiscalperiodend"]
        .apply(identify_fiscal_format)
    )

    df["fiscalperiodend_normalized"] = (
        df["fiscalperiodend"]
        .apply(normalize_fiscal_period)
    )

    return df


# ============================================================
# Apply quality rules
# ============================================================

def apply_quality_rules(df):
    df = df.copy()

    # -------------------------
    # Completeness
    # -------------------------

    df["C01_missing_revenue"] = (
        df["REVENUE"].isna()
    )

    df["C02_missing_revenue_currency"] = (
        df["REVENUE"].notna()
        & df["unit_REVENUE"].isna()
    )

    df["C03_missing_company_name"] = (
        df["companynameofficial"].isna()
        | (
            df["companynameofficial"]
            .fillna("")
            .astype(str)
            .str.strip()
            .eq("")
        )
    )

    # -------------------------
    # Validity
    # -------------------------

    df["V01_negative_revenue"] = (
        df["REVENUE"].notna()
        & (df["REVENUE"] < 0)
    )

    df["V02_zero_revenue"] = (
        df["REVENUE"].notna()
        & (df["REVENUE"] == 0)
    )

    # -------------------------
    # Consistency
    # -------------------------

    df["S01_country_inconsistent"] = (
        df["geonameen"].notna()
        & df["expected_country"].notna()
        & (
            df["geonameen"]
            != df["expected_country"]
        )
    )

    df["S02_currency_inconsistent"] = (
        df["unit_REVENUE"].notna()
        & df["expected_currency"].notna()
        & (
            df["unit_REVENUE"]
            != df["expected_currency"]
        )
    )

    df["S03_fiscal_period_format"] = (
        df["fiscalperiod_format"]
        == "Full date"
    )

    return df


# ============================================================
# Issue descriptions
# ============================================================

def get_issue_message(rule_id, row):
    if rule_id == "C01":
        return "Revenue is missing."

    if rule_id == "C02":
        return (
            "Revenue is available but its currency is missing."
        )

    if rule_id == "C03":
        return "Company name is missing."

    if rule_id == "V01":
        return (
            "Revenue is negative and should be validated "
            "before downstream use."
        )

    if rule_id == "V02":
        return (
            "Revenue is zero and should be reviewed."
        )

    if rule_id == "S01":
        return (
            f"Country '{row['geonameen']}' differs from "
            f"the provider's historical baseline "
            f"'{row['expected_country']}'."
        )

    if rule_id == "S02":
        return (
            f"Currency '{row['unit_REVENUE']}' differs from "
            f"the provider's historical baseline "
            f"'{row['expected_currency']}'."
        )

    if rule_id == "S03":
        return (
            "Fiscal period end was supplied as a full date "
            "and was standardized to DD-MMM."
        )

    return "Quality issue detected."


# ============================================================
# Long-form issue table
# ============================================================

def create_issue_table(df):
    rulebook_lookup = {
        rule["rule_id"]: rule
        for rule in RULEBOOK
    }

    issue_rows = []

    for _, row in df.iterrows():
        for rule_id, rule_column in RULE_COLUMN_MAP.items():
            if bool(row[rule_column]):
                rule = rulebook_lookup[rule_id]

                issue_rows.append(
                    {
                        "record_id": int(row["record_id"]),
                        "providerkey": row["providerkey"],
                        "companynameofficial": row["companynameofficial"],
                        "timevalue": row["timevalue"],
                        "geonameen": row["geonameen"],
                        "REVENUE": row["REVENUE"],
                        "unit_REVENUE": row["unit_REVENUE"],
                        "rule_id": rule_id,
                        "dimension": rule["dimension"],
                        "rule_name": rule["rule_name"],
                        "severity": rule["severity"],
                        "action": rule["action"],
                        "issue_detail": get_issue_message(
                            rule_id,
                            row,
                        ),
                    }
                )

    issue_columns = [
        "record_id",
        "providerkey",
        "companynameofficial",
        "timevalue",
        "geonameen",
        "REVENUE",
        "unit_REVENUE",
        "rule_id",
        "dimension",
        "rule_name",
        "severity",
        "action",
        "issue_detail",
    ]

    return pd.DataFrame(
        issue_rows,
        columns=issue_columns,
    )


# ============================================================
# Row-level summary fields for Power BI
# ============================================================

def add_quality_summary_columns(df, issues):
    df = df.copy()

    # -------------------------
    # Dimension-level status
    # -------------------------

    df["dq_completeness"] = (
        df[
            [
                "C01_missing_revenue",
                "C02_missing_revenue_currency",
                "C03_missing_company_name",
            ]
        ]
        .any(axis=1)
        .map({
            True: "FLAG",
            False: "PASS",
        })
    )

    df["dq_validity"] = (
        df[
            [
                "V01_negative_revenue",
                "V02_zero_revenue",
            ]
        ]
        .any(axis=1)
        .map({
            True: "FLAG",
            False: "PASS",
        })
    )

    df["dq_consistency"] = (
        df[
            [
                "S01_country_inconsistent",
                "S02_currency_inconsistent",
                "S03_fiscal_period_format",
            ]
        ]
        .any(axis=1)
        .map({
            True: "FLAG",
            False: "PASS",
        })
    )

    # -------------------------
    # Total issues
    # -------------------------

    rule_columns = list(
        RULE_COLUMN_MAP.values()
    )

    df["dq_issue_count"] = (
        df[rule_columns]
        .sum(axis=1)
        .astype(int)
    )

    df["dq_has_issue"] = (
        df["dq_issue_count"] > 0
    )

    # -------------------------
    # Human review required
    # -------------------------

    review_issue_ids = (
        issues.loc[
            issues["severity"]
            .isin(["High", "Medium"]),
            "record_id",
        ]
        .drop_duplicates()
    )

    df["dq_requires_review"] = (
        df["record_id"]
        .isin(review_issue_ids)
    )

    # -------------------------
    # Severity counts
    # -------------------------

    if not issues.empty:
        severity_counts = (
            issues
            .pivot_table(
                index="record_id",
                columns="severity",
                values="rule_id",
                aggfunc="count",
                fill_value=0,
            )
        )
    else:
        severity_counts = pd.DataFrame()

    for severity in ["High", "Medium", "Low"]:
        if severity not in severity_counts.columns:
            severity_counts[severity] = 0

    if not severity_counts.empty:
        severity_counts = (
            severity_counts[
                ["High", "Medium", "Low"]
            ]
            .rename(
                columns={
                    "High": "dq_high_issue_count",
                    "Medium": "dq_medium_issue_count",
                    "Low": "dq_low_issue_count",
                }
            )
        )

        df = df.merge(
            severity_counts,
            on="record_id",
            how="left",
        )
    else:
        df["dq_high_issue_count"] = 0
        df["dq_medium_issue_count"] = 0
        df["dq_low_issue_count"] = 0

    for column in [
        "dq_high_issue_count",
        "dq_medium_issue_count",
        "dq_low_issue_count",
    ]:
        if column not in df.columns:
            df[column] = 0

        df[column] = (
            df[column]
            .fillna(0)
            .astype(int)
        )

    # -------------------------
    # Highest severity
    # -------------------------

    if not issues.empty:
        highest_severity = (
            issues
            .assign(
                severity_rank=issues["severity"]
                .map(SEVERITY_RANK)
            )
            .sort_values(
                [
                    "record_id",
                    "severity_rank",
                ],
                ascending=[
                    True,
                    False,
                ],
            )
            .drop_duplicates(
                subset=["record_id"]
            )[
                [
                    "record_id",
                    "severity",
                ]
            ]
            .rename(
                columns={
                    "severity": "dq_severity"
                }
            )
        )

        df = df.merge(
            highest_severity,
            on="record_id",
            how="left",
        )

    if "dq_severity" not in df.columns:
        df["dq_severity"] = "None"
    else:
        df["dq_severity"] = (
            df["dq_severity"]
            .fillna("None")
        )

    # -------------------------
    # Dimension list
    # -------------------------

    if not issues.empty:
        dimensions = (
            issues
            .groupby("record_id")["dimension"]
            .apply(
                lambda values: " | ".join(
                    sorted(set(values))
                )
            )
            .rename("dq_dimensions")
        )

        df = df.merge(
            dimensions,
            on="record_id",
            how="left",
        )

    if "dq_dimensions" not in df.columns:
        df["dq_dimensions"] = "None"
    else:
        df["dq_dimensions"] = (
            df["dq_dimensions"]
            .fillna("None")
        )

    # -------------------------
    # Rule IDs
    # -------------------------

    if not issues.empty:
        rule_ids = (
            issues
            .groupby("record_id")["rule_id"]
            .apply(
                lambda values: " | ".join(values)
            )
            .rename("dq_rule_ids")
        )

        df = df.merge(
            rule_ids,
            on="record_id",
            how="left",
        )

    if "dq_rule_ids" not in df.columns:
        df["dq_rule_ids"] = ""
    else:
        df["dq_rule_ids"] = (
            df["dq_rule_ids"]
            .fillna("")
        )

    # -------------------------
    # Issue descriptions
    # -------------------------

    if not issues.empty:
        issue_details = (
            issues
            .groupby("record_id")["issue_detail"]
            .apply(
                lambda values: " | ".join(values)
            )
            .rename("dq_issue_details")
        )

        df = df.merge(
            issue_details,
            on="record_id",
            how="left",
        )

    if "dq_issue_details" not in df.columns:
        df["dq_issue_details"] = ""
    else:
        df["dq_issue_details"] = (
            df["dq_issue_details"]
            .fillna("")
        )

    # -------------------------
    # Stakeholder-facing status
    # -------------------------

    def determine_record_status(row):
        if row["dq_requires_review"]:
            return "Review required"

        if row["dq_has_issue"]:
            return "Standardized"

        return "Clean"

    df["dq_record_status"] = (
        df.apply(
            determine_record_status,
            axis=1,
        )
    )

    return df


# ============================================================
# Reporting tables
# ============================================================

def create_rule_summary(df):
    summary_rows = []

    for rule in RULEBOOK:
        rule_id = rule["rule_id"]
        rule_column = RULE_COLUMN_MAP[rule_id]

        summary_rows.append(
            {
                "rule_id": rule_id,
                "dimension": rule["dimension"],
                "rule_name": rule["rule_name"],
                "severity": rule["severity"],
                "affected_records": int(
                    df[rule_column].sum()
                ),
            }
        )

    return pd.DataFrame(summary_rows)


def create_overall_summary(df, issues):
    total_records = len(df)

    records_with_any_issue = int(
        df["dq_has_issue"].sum()
    )

    records_requiring_review = int(
        df["dq_requires_review"].sum()
    )

    clean_records = int(
        (
            df["dq_record_status"]
            == "Clean"
        ).sum()
    )

    standardized_records = int(
        (
            df["dq_record_status"]
            == "Standardized"
        ).sum()
    )

    high_severity_records = int(
        (
            df["dq_severity"]
            == "High"
        ).sum()
    )

    completeness_flags = int(
        (
            df["dq_completeness"]
            == "FLAG"
        ).sum()
    )

    validity_flags = int(
        (
            df["dq_validity"]
            == "FLAG"
        ).sum()
    )

    consistency_flags = int(
        (
            df["dq_consistency"]
            == "FLAG"
        ).sum()
    )

    clean_pct = (
        round(
            clean_records / total_records * 100,
            2,
        )
        if total_records
        else 0
    )

    review_pct = (
        round(
            records_requiring_review
            / total_records * 100,
            2,
        )
        if total_records
        else 0
    )

    summary = pd.DataFrame(
        [
            {
                "metric": "Total Records",
                "value": total_records,
            },
            {
                "metric": "Records With Any Issue",
                "value": records_with_any_issue,
            },
            {
                "metric": "Records Requiring Review",
                "value": records_requiring_review,
            },
            {
                "metric": "Standardized Records",
                "value": standardized_records,
            },
            {
                "metric": "Clean Records",
                "value": clean_records,
            },
            {
                "metric": "Clean Record %",
                "value": clean_pct,
            },
            {
                "metric": "Review Required %",
                "value": review_pct,
            },
            {
                "metric": "High Severity Records",
                "value": high_severity_records,
            },
            {
                "metric": "Completeness Flagged Records",
                "value": completeness_flags,
            },
            {
                "metric": "Validity Flagged Records",
                "value": validity_flags,
            },
            {
                "metric": "Consistency Flagged Records",
                "value": consistency_flags,
            },
            {
                "metric": "Total Issue Instances",
                "value": len(issues),
            },
        ]
    )

    return summary


def create_rulebook_df():
    return pd.DataFrame(RULEBOOK)


def create_provider_baseline_table(df):
    baseline_columns = [
        "providerkey",
        "expected_country",
        "expected_currency",
    ]

    baseline_df = (
        df[baseline_columns]
        .drop_duplicates()
        .copy()
    )

    # Explicitly ensure sortable text type
    baseline_df["providerkey"] = (
        baseline_df["providerkey"]
        .astype("string")
    )

    baseline_df = (
        baseline_df
        .sort_values(
            "providerkey",
            na_position="last",
        )
        .reset_index(drop=True)
    )

    return baseline_df


# ============================================================
# Export
# ============================================================

def export_results(
    processed_df,
    issues_df,
    summary_df,
    rule_summary_df,
    rulebook_df,
    provider_baselines_df,
    output_file,
):
    output_file.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with pd.ExcelWriter(
        output_file,
        engine="openpyxl",
    ) as writer:

        processed_df.to_excel(
            writer,
            sheet_name="Processed_Data",
            index=False,
        )

        issues_df.to_excel(
            writer,
            sheet_name="DQ_Issues",
            index=False,
        )

        summary_df.to_excel(
            writer,
            sheet_name="DQ_Summary",
            index=False,
        )

        rule_summary_df.to_excel(
            writer,
            sheet_name="DQ_Rule_Summary",
            index=False,
        )

        rulebook_df.to_excel(
            writer,
            sheet_name="DQ_Rulebook",
            index=False,
        )

        provider_baselines_df.to_excel(
            writer,
            sheet_name="Provider_Baselines",
            index=False,
        )

    print(
        f"\nProcessed workbook saved to:\n{output_file}"
    )


# ============================================================
# Console summaries
# ============================================================

def print_rule_summary(df):
    print("\nData Quality Rule Summary")
    print("-" * 60)

    for rule in RULEBOOK:
        rule_id = rule["rule_id"]
        column = RULE_COLUMN_MAP[rule_id]

        print(
            f"{rule_id:<5}"
            f"{rule['rule_name']:<32}"
            f"{int(df[column].sum()):>6}"
        )


def print_final_summary(df, issues):
    print("\nPipeline Summary")
    print("-" * 60)

    print(
        f"Total records: "
        f"{len(df)}"
    )

    print(
        f"Records with any issue: "
        f"{int(df['dq_has_issue'].sum())}"
    )

    print(
        f"Records requiring review: "
        f"{int(df['dq_requires_review'].sum())}"
    )

    print(
        f"Clean records: "
        f"{int((df['dq_record_status'] == 'Clean').sum())}"
    )

    print(
        f"Automatically standardized records: "
        f"{int((df['dq_record_status'] == 'Standardized').sum())}"
    )

    print(
        f"Total issue instances: "
        f"{len(issues)}"
    )


# ============================================================
# Main pipeline
# ============================================================

def main():
    print("Starting data quality pipeline...")

    # 1. Load raw data
    df = load_data(INPUT_FILE)

    # 2. Add unique row identifier
    df = add_record_id(df)

    # 3. Build historical baselines
    df = add_historical_baselines(df)

    # 4. Standardize fiscal period representation
    df = prepare_fiscal_period(df)

    # 5. Apply all automated quality checks
    df = apply_quality_rules(df)

    # 6. Create issue-level table for Power BI
    issues = create_issue_table(df)

    # 7. Add row-level reporting fields
    df = add_quality_summary_columns(
        df,
        issues,
    )

    # 8. Create reporting tables
    overall_summary = create_overall_summary(
        df,
        issues,
    )

    rule_summary = create_rule_summary(df)

    rulebook = create_rulebook_df()

    provider_baselines = (
        create_provider_baseline_table(df)
    )

    # 9. Print console results
    print_rule_summary(df)

    print_final_summary(
        df,
        issues,
    )

    # 10. Export Power BI-ready workbook
    export_results(
        processed_df=df,
        issues_df=issues,
        summary_df=overall_summary,
        rule_summary_df=rule_summary,
        rulebook_df=rulebook,
        provider_baselines_df=provider_baselines,
        output_file=OUTPUT_FILE,
    )


if __name__ == "__main__":
    main()