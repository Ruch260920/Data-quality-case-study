# Data Quality Case Study

An end-to-end data quality assessment of company financial data using **Python, Pandas, DuckDB, SQL and Power BI**.

The project was developed as a case study to demonstrate how data quality issues can be automatically detected, validated and communicated to both technical and non-technical stakeholders.

---

## Project Objective

The dataset contains company financial information collected from multiple sources such as APIs and web scraping.

The objective was to:

- define meaningful data quality dimensions;
- implement automated quality checks in Python;
- flag and classify problematic records;
- preserve original values and data lineage;
- independently validate important results using SQL;
- create a stakeholder-friendly Power BI report;
- identify which quality problems should be prioritised.

The analysis covers **372 company-year records**.

---

## Solution Overview

The project follows the workflow:

**Raw Excel Data → Python Profiling → Quality Rules → Processed Dataset → DuckDB / SQL Validation → Power BI → Stakeholder Insights**

Python is the primary implementation layer for the data quality checks.

DuckDB and SQL were added as an additional validation layer to independently verify important results and structural assumptions before the metrics were presented in Power BI.

---

## Data Quality Framework

Three quality dimensions were implemented.

### 1. Completeness

Checks whether information required for meaningful financial analysis is available.

| Rule | Check | Severity |
|------|------|----------|
| C01 | Missing revenue | High |
| C02 | Revenue available but currency missing | High |
| C03 | Missing or blank company name | High |

### 2. Validity

Checks whether populated financial values are plausible.

| Rule | Check | Severity |
|------|------|----------|
| V01 | Negative revenue | High |
| V02 | Zero revenue | Medium |

These records are flagged rather than automatically corrected because they may represent legitimate business situations.

### 3. Consistency

Checks whether records follow consistent conventions across the dataset.

| Rule | Check | Severity |
|------|------|----------|
| S01 | Country differs from provider historical baseline | Medium |
| S02 | Currency differs from provider historical baseline | High |
| S03 | Inconsistent fiscal-period format | Low |

Fiscal-period formatting can be safely standardised, while potentially meaningful business inconsistencies are sent for review.

---

## Key Results

The final quality assessment produced:

| Metric | Result |
|--------|-------:|
| Total records analysed | 372 |
| Clean records | 232 |
| Clean record rate | 62.37% |
| Records requiring manual review | 98 |
| Auto-standardised records | 42 |
| Total issue instances | 168 |
| High-severity issues | 96 |
| Quality dimensions | 3 |
| Automated rules | 8 |

The remediation outcomes reconcile to the complete dataset:

**232 Clean + 42 Auto-Standardised + 98 Manual Review = 372 Total Records**

---

## Main Findings

### Missing revenue is the largest quality concern

**91 missing revenue issues** were identified, making completeness the most significant quality dimension.

This is particularly important because revenue is commonly required for company comparisons, growth calculations, financial ratios and aggregations.

### Fiscal-period formatting is the main consistency issue

**69 fiscal-period formatting issues** were detected.

Because this is a deterministic formatting problem, these records can be standardised automatically rather than requiring manual investigation.

### Some records require human judgement

**98 records (26.3%)** require manual review.

The pipeline deliberately avoids automatically changing potentially meaningful business values such as negative revenue or unexpected country/currency combinations.

### High-severity issues should be prioritised

**96 of 168 issue instances are High severity**, representing approximately **57.1%** of all detected issues.

Severity therefore provides an operational mechanism for prioritising remediation work.

---

## Python Data Quality Pipeline

The core implementation was developed in Python using Pandas.

The pipeline:

1. validates the expected input schema;
2. loads the source Excel dataset;
3. generates stable record identifiers;
4. profiles the source data;
5. calculates provider-level historical baselines;
6. detects fiscal-period formats;
7. creates normalised representations where appropriate;
8. evaluates eight automated quality rules;
9. generates issue-level records;
10. derives record-level remediation status;
11. creates reporting summaries;
12. exports the processed dataset.

A key design principle was to **flag rather than blindly overwrite** questionable business values.

Where a deterministic correction is possible, such as formatting standardisation, the original value is retained alongside the normalised value.

---

## Why DuckDB and SQL?

SQL was not required for the original case study.

I added **DuckDB and SQL as an independent validation layer** to reduce the risk of propagating an incorrect calculation from Python into the Power BI report.

The SQL layer was used to verify:

- important Python quality-rule results;
- record counts;
- issue counts;
- record ID uniqueness;
- duplicate company-year observations;
- orphan issue records;
- remediation-funnel reconciliation;
- rule-level reconciliation;
- fiscal-format distributions.

For selected deterministic checks, Python and SQL findings can therefore be compared independently.

DuckDB was selected because the dataset is relatively small and does not require the overhead of a server-based database.

---

## Record-Level vs Issue-Level Analysis

One important modelling decision was to distinguish between an **affected record** and an **issue instance**.

A single company-year record can violate multiple quality rules.

For example:

| Record | Rule | Dimension | Severity |
|-------|------|-----------|----------|
| 101 | C01 | Completeness | High |
| 101 | S03 | Consistency | Low |
| 102 | V02 | Validity | Medium |

Record `101` therefore represents **one affected record but two issue instances**.

Keeping these concepts separate prevents double counting in downstream reporting.

---

## Power BI Report

The Power BI report contains three pages designed around questions a non-technical stakeholder is likely to ask.

### Page 1 — Data Quality Overview

**Question: How healthy is the data?**

Provides:

- clean record rate;
- total and clean records;
- records requiring review;
- automatically standardised records;
- issue instances;
- clean-record trend by year;
- issues by dimension;
- severity distribution.

### Page 2 — Quality Dimensions in Detail

**Question: What is causing the quality problems?**

Explores:

- Completeness;
- Consistency;
- Validity;
- most common individual quality issues;
- missing revenue behaviour over time;
- relative contribution of different issue types.

### Page 3 — Key Problem Areas

**Question: Where should attention be focused first?**

Highlights:

- companies contributing to the quality workload;
- records requiring manual review;
- manual review rate;
- automatically standardised records;
- high-severity issue share.

Interactive filters allow analysis by **Year, Company and Severity**.

---

## Stakeholder-Oriented Design

The reporting layer intentionally translates technical checks into business concepts.

For example:

| Technical Concept | Stakeholder Meaning |
|------------------|--------------------|
| Revenue null check | Financial information required for analysis is missing |
| Historical baseline mismatch | Record differs from the provider's normal reporting pattern |
| Severity classification | Indicates which issues should be investigated first |
| Fiscal-period normalisation | Formatting issue that can be safely corrected |
| Manual review flag | Suspicious record requiring human judgement |
| Issue-level model | A single record can contain multiple quality problems |

The objective is for stakeholders to understand the impact of the findings without needing to understand the underlying Python or SQL implementation.

---

## Repository Structure

```text
Data-quality-case-study/
│
├── notebooks/
│   └── Data quality analysis notebooks
│
├── src/
│   └── Python data quality pipeline
│
├── sql/
│   └── SQL validation and reconciliation checks
│
├── output/
│   └── Processed data and analytical outputs
│
├── README.md
├── requirements.txt
├── load_to_duckdb.py
└── .gitignore
