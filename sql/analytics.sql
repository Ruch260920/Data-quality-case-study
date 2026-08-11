-- ============================================================================
-- DATA QUALITY ANALYTICS LAYER
-- DuckDB-compatible SQL
-- ============================================================================


-- ============================================================================
-- SECTION 1 — MASTER VIEWS
-- ============================================================================

CREATE OR REPLACE VIEW v_record_master AS
SELECT
    record_id,
    providerkey                             AS provider_key,
    NULLIF(TRIM(companynameofficial), '')   AS company_name,
    timevalue                               AS fiscal_year,
    revenue,
    NULLIF(TRIM(unit_revenue), '')          AS revenue_currency,
    NULLIF(TRIM(geonameen), '')             AS country,
    CAST(fiscalperiodend AS VARCHAR)        AS fiscal_period_end_raw,
    operationstatustype                     AS operation_status,
    ipostatustype                           AS listing_status
FROM processed_data;


CREATE OR REPLACE VIEW v_issue_master AS
SELECT
    record_id,
    rule_id,
    rule_name,
    dimension,
    severity,

    CASE UPPER(TRIM(severity))
        WHEN 'CRITICAL' THEN 4
        WHEN 'HIGH'     THEN 3
        WHEN 'MEDIUM'   THEN 2
        WHEN 'LOW'      THEN 1
        ELSE 1
    END AS severity_weight,

    issue_detail,
    action AS recommended_action

FROM dq_issues;


-- ============================================================================
-- SECTION 2 — HEADLINE KPIs
-- ============================================================================

CREATE OR REPLACE VIEW v_kpi_headline AS

WITH population AS (

    SELECT
        COUNT(*)::INTEGER AS total_records

    FROM processed_data
),

quality_status AS (

    SELECT

        COUNT(*) FILTER (
            WHERE COALESCE(dq_has_issue, FALSE)
        )::INTEGER
            AS affected_records,

        COUNT(*) FILTER (
            WHERE COALESCE(dq_requires_review, FALSE)
        )::INTEGER
            AS records_requiring_review,

        COUNT(*) FILTER (
            WHERE NOT COALESCE(dq_has_issue, FALSE)
        )::INTEGER
            AS clean_records,

        COUNT(*) FILTER (
            WHERE COALESCE(dq_has_issue, FALSE)
              AND NOT COALESCE(dq_requires_review, FALSE)
        )::INTEGER
            AS auto_standardised_records

    FROM processed_data
),

issue_stats AS (

    SELECT
        COUNT(*)::INTEGER AS issue_instances

    FROM dq_issues
)

SELECT

    p.total_records,

    q.affected_records,

    q.clean_records,

    q.records_requiring_review,

    q.auto_standardised_records,

    i.issue_instances,

    ROUND(
        100.0 * q.clean_records
        / NULLIF(p.total_records, 0),
        2
    ) AS dq_score_pct,

    ROUND(
        1.0 * i.issue_instances
        / NULLIF(q.affected_records, 0),
        2
    ) AS avg_issues_per_affected

FROM population p,
     quality_status q,
     issue_stats i;


-- ============================================================================
-- SECTION 3 — REMEDIATION OUTCOME
-- ============================================================================

CREATE OR REPLACE VIEW v_record_outcome AS

SELECT
    r.record_id,
    r.provider_key,
    r.company_name,
    r.fiscal_year,
    r.revenue,
    r.revenue_currency,
    r.country,

    COALESCE(p.dq_has_issue, FALSE)
        AS has_issue,

    COALESCE(p.dq_requires_review, FALSE)
        AS requires_review,

    (
        COALESCE(p.dq_has_issue, FALSE)
        AND NOT COALESCE(p.dq_requires_review, FALSE)
    )
        AS auto_standardised,

    CASE

        WHEN NOT COALESCE(p.dq_has_issue, FALSE)
            THEN 'Clean'

        WHEN COALESCE(p.dq_requires_review, FALSE)
            THEN 'Requires review'

        WHEN COALESCE(p.dq_has_issue, FALSE)
             AND NOT COALESCE(p.dq_requires_review, FALSE)
            THEN 'Auto-standardised'

        ELSE 'Affected - unclassified'

    END AS outcome

FROM v_record_master r

JOIN processed_data p
    USING (record_id);


-- ============================================================================
-- SECTION 4 — REMEDIATION FUNNEL
-- ============================================================================

CREATE OR REPLACE VIEW v_remediation_funnel AS

SELECT

    COUNT(*)::INTEGER
        AS total_records,

    COUNT(*) FILTER (
        WHERE outcome = 'Clean'
    )::INTEGER
        AS clean_records,

    COUNT(*) FILTER (
        WHERE outcome = 'Auto-standardised'
    )::INTEGER
        AS auto_standardised_records,

    COUNT(*) FILTER (
        WHERE outcome = 'Requires review'
    )::INTEGER
        AS records_requiring_review,

    COUNT(*) FILTER (
        WHERE outcome = 'Affected - unclassified'
    )::INTEGER
        AS unclassified_records,

    ROUND(
        100.0
        * COUNT(*) FILTER (
            WHERE outcome = 'Auto-standardised'
        )
        / NULLIF(
            COUNT(*) FILTER (
                WHERE outcome <> 'Clean'
            ),
            0
        ),
        2
    )
        AS auto_remediation_rate_pct

FROM v_record_outcome;


CREATE OR REPLACE VIEW v_remediation_funnel_stages AS

SELECT
    1 AS stage_sort,
    'Clean' AS stage,
    'No rule violations' AS stage_description,
    COUNT(*)::INTEGER AS records

FROM v_record_outcome

WHERE outcome = 'Clean'


UNION ALL


SELECT
    2 AS stage_sort,
    'Auto-standardised' AS stage,
    'Corrected by the pipeline without human input'
        AS stage_description,
    COUNT(*)::INTEGER AS records

FROM v_record_outcome

WHERE outcome = 'Auto-standardised'


UNION ALL


SELECT
    3 AS stage_sort,
    'Requires review' AS stage,
    'Escalated because automated correction was not considered safe'
        AS stage_description,
    COUNT(*)::INTEGER AS records

FROM v_record_outcome

WHERE outcome = 'Requires review'

ORDER BY stage_sort;


-- ============================================================================
-- SECTION 5 — RULE SUMMARY
-- ============================================================================

CREATE OR REPLACE VIEW v_rule_summary AS

WITH population AS (

    SELECT
        COUNT(*)::DOUBLE AS total_records

    FROM v_record_master
)

SELECT
    i.rule_id,
    i.rule_name,
    i.dimension,
    i.severity,

    MAX(i.severity_weight)
        AS severity_weight,

    COUNT(*)::INTEGER
        AS issue_instances,

    COUNT(DISTINCT i.record_id)::INTEGER
        AS affected_records,

    ROUND(
        100.0
        * COUNT(DISTINCT i.record_id)
        / NULLIF(p.total_records, 0),
        2
    ) AS affected_pct,

    ROUND(
        100.0
        * (
            p.total_records
            - COUNT(DISTINCT i.record_id)
        )
        / NULLIF(p.total_records, 0),
        2
    ) AS pass_rate_pct,

    SUM(i.severity_weight)::INTEGER
        AS weighted_score

FROM v_issue_master i,
     population p

GROUP BY
    i.rule_id,
    i.rule_name,
    i.dimension,
    i.severity,
    p.total_records

ORDER BY issue_instances DESC;


-- ============================================================================
-- SECTION 6 — RULE PARETO
-- ============================================================================

CREATE OR REPLACE VIEW v_rule_pareto AS

WITH ranked AS (

    SELECT
        rule_id,
        rule_name,
        dimension,
        severity,
        issue_instances,

        SUM(issue_instances) OVER ()
            AS total_instances,

        SUM(issue_instances) OVER (
            ORDER BY issue_instances DESC, rule_id
            ROWS BETWEEN UNBOUNDED PRECEDING
            AND CURRENT ROW
        ) AS running_instances,

        ROW_NUMBER() OVER (
            ORDER BY issue_instances DESC, rule_id
        ) AS rule_rank

    FROM v_rule_summary
)

SELECT
    rule_rank,
    rule_id,
    rule_name,
    dimension,
    severity,
    issue_instances,

    ROUND(
        100.0
        * issue_instances
        / NULLIF(total_instances, 0),
        2
    ) AS share_pct,

    running_instances,

    ROUND(
        100.0
        * running_instances
        / NULLIF(total_instances, 0),
        2
    ) AS cumulative_pct,

    (
        100.0
        * running_instances
        / NULLIF(total_instances, 0)
        <= 80
    ) AS within_top_80_pct

FROM ranked

ORDER BY rule_rank;


-- ============================================================================
-- SECTION 7 — DIMENSION SUMMARY
-- ============================================================================

CREATE OR REPLACE VIEW v_dimension_summary AS

SELECT
    dimension,

    COUNT(*)::INTEGER
        AS issue_instances,

    COUNT(DISTINCT record_id)::INTEGER
        AS affected_records,

    COUNT(DISTINCT rule_id)::INTEGER
        AS rules_in_dimension,

    SUM(severity_weight)::INTEGER
        AS weighted_score,

    COUNT(*) FILTER (
        WHERE severity_weight >= 3
    )::INTEGER
        AS high_or_critical,

    ROUND(
        AVG(severity_weight),
        2
    ) AS avg_severity_weight

FROM v_issue_master

GROUP BY dimension

ORDER BY weighted_score DESC;


-- ============================================================================
-- SECTION 8 — RECORD SCORECARD
-- ============================================================================

CREATE OR REPLACE VIEW v_record_scorecard AS

SELECT
    o.record_id,
    o.provider_key,
    o.company_name,
    o.fiscal_year,
    o.revenue,
    o.revenue_currency,
    o.country,
    o.outcome,

    COUNT(i.rule_id)::INTEGER
        AS issue_count,

    COALESCE(
        SUM(i.severity_weight),
        0
    )::INTEGER
        AS weighted_score,

    COALESCE(
        MAX(i.severity_weight),
        0
    )::INTEGER
        AS max_severity_weight,

    CASE COALESCE(
        MAX(i.severity_weight),
        0
    )

        WHEN 4 THEN 'Critical'
        WHEN 3 THEN 'High'
        WHEN 2 THEN 'Medium'
        WHEN 1 THEN 'Low'
        ELSE 'Clean'

    END AS highest_severity,

    STRING_AGG(
        DISTINCT i.rule_id,
        ', '
    ) AS rules_violated

FROM v_record_outcome o

LEFT JOIN v_issue_master i
    USING (record_id)

GROUP BY
    o.record_id,
    o.provider_key,
    o.company_name,
    o.fiscal_year,
    o.revenue,
    o.revenue_currency,
    o.country,
    o.outcome;


-- ============================================================================
-- SECTION 9 — COMPANY SUMMARY
-- ============================================================================

CREATE OR REPLACE VIEW v_company_summary AS

SELECT
    provider_key,

    MAX(company_name)
        AS company_name,

    COUNT(*)::INTEGER
        AS records,

    SUM(issue_count)::INTEGER
        AS issue_instances,

    COUNT(*) FILTER (
        WHERE issue_count > 0
    )::INTEGER
        AS affected_records,

    ROUND(
        100.0
        * COUNT(*) FILTER (
            WHERE issue_count > 0
        )
        / NULLIF(COUNT(*), 0),
        2
    ) AS affected_pct,

    SUM(weighted_score)::INTEGER
        AS weighted_score,

    MAX(max_severity_weight)::INTEGER
        AS worst_severity_weight

FROM v_record_scorecard

GROUP BY provider_key

ORDER BY weighted_score DESC;


-- ============================================================================
-- SECTION 10 — YEARLY TREND
-- ============================================================================

CREATE OR REPLACE VIEW v_yearly_trend AS

SELECT
    fiscal_year,

    COUNT(*)::INTEGER
        AS records,

    COUNT(*) FILTER (
        WHERE issue_count > 0
    )::INTEGER
        AS affected_records,

    SUM(issue_count)::INTEGER
        AS issue_instances,

    COUNT(*) FILTER (
        WHERE outcome = 'Auto-standardised'
    )::INTEGER
        AS auto_standardised,

    COUNT(*) FILTER (
        WHERE outcome = 'Requires review'
    )::INTEGER
        AS requiring_review,

    ROUND(
        100.0
        * COUNT(*) FILTER (
            WHERE issue_count = 0
        )
        / NULLIF(COUNT(*), 0),
        2
    ) AS dq_score_pct

FROM v_record_scorecard

GROUP BY fiscal_year

ORDER BY fiscal_year;


-- ============================================================================
-- SECTION 11 — SQL REIMPLEMENTATION OF SELECT RULES
-- ============================================================================

CREATE OR REPLACE VIEW v_sql_rule_c01 AS

SELECT
    record_id,
    'C01' AS rule_id

FROM v_record_master

WHERE revenue IS NULL;


CREATE OR REPLACE VIEW v_sql_rule_c02 AS

SELECT
    record_id,
    'C02' AS rule_id

FROM v_record_master

WHERE revenue IS NOT NULL
  AND revenue_currency IS NULL;


CREATE OR REPLACE VIEW v_sql_rule_c03 AS

SELECT
    record_id,
    'C03' AS rule_id

FROM v_record_master

WHERE company_name IS NULL;


-- ============================================================================
-- SECTION 12 — FISCAL FORMAT CHECK
-- ============================================================================

CREATE OR REPLACE VIEW v_sql_rule_s03 AS

SELECT
    record_id,
    'S03' AS rule_id,
    fiscal_period_end_raw,

    CASE
        WHEN regexp_matches(
            fiscal_period_end_raw,
            '^\d{4}-\d{2}-\d{2}'
        )
            THEN 'ISO date'

        WHEN regexp_matches(
            fiscal_period_end_raw,
            '^\d{1,2}-[A-Za-z]{3}$'
        )
            THEN 'Day-Month'

        ELSE 'Unrecognised'
    END AS detected_format

FROM v_record_master

WHERE fiscal_period_end_raw IS NOT NULL
  AND regexp_matches(
      fiscal_period_end_raw,
      '^\d{4}-\d{2}-\d{2}'
  );


CREATE OR REPLACE VIEW v_fiscal_format_distribution AS

SELECT

    CASE

        WHEN fiscal_period_end_raw IS NULL
            THEN 'Missing'

        WHEN regexp_matches(
            fiscal_period_end_raw,
            '^\d+$'
        )
            THEN 'Excel serial'

        WHEN regexp_matches(
            fiscal_period_end_raw,
            '^\d{1,2}-[A-Za-z]{3}$'
        )
            THEN 'Day-Month'

        WHEN regexp_matches(
            fiscal_period_end_raw,
            '^\d{4}-\d{2}-\d{2}'
        )
            THEN 'ISO date'

        ELSE 'Unrecognised'

    END AS detected_format,

    COUNT(*)::INTEGER
        AS records,

    ROUND(
        100.0
        * COUNT(*)
        / SUM(COUNT(*)) OVER (),
        2
    ) AS share_pct

FROM v_record_master

GROUP BY 1

ORDER BY records DESC;


-- ============================================================================
-- SECTION 13 — COUNTRY / CURRENCY REFERENCE CHECK
-- ============================================================================

CREATE OR REPLACE VIEW v_currency_expectation AS

SELECT *

FROM (
    VALUES
        ('United Kingdom', 'GBP'),
        ('United States',  'USD'),
        ('Germany',        'EUR'),
        ('France',         'EUR'),
        ('Netherlands',    'EUR'),
        ('Ireland',        'EUR'),
        ('Spain',          'EUR'),
        ('Italy',          'EUR'),
        ('India',          'INR'),
        ('Japan',          'JPY'),
        ('Switzerland',    'CHF'),
        ('Canada',         'CAD'),
        ('Australia',      'AUD')
) AS t(
    country,
    expected_currency
);


CREATE OR REPLACE VIEW v_sql_rule_currency AS

SELECT
    r.record_id,
    r.country,
    r.revenue_currency
        AS reported_currency,
    e.expected_currency

FROM v_record_master r

JOIN v_currency_expectation e
    USING (country)

WHERE r.revenue_currency IS NOT NULL

  AND UPPER(
      TRIM(r.revenue_currency)
  ) <> e.expected_currency;


-- ============================================================================
-- SECTION 14 — INTEGRITY CHECKS
-- ============================================================================

CREATE OR REPLACE VIEW v_check_uniqueness AS

SELECT
    record_id,
    COUNT(*)::INTEGER
        AS occurrences

FROM v_record_master

GROUP BY record_id

HAVING COUNT(*) > 1;


CREATE OR REPLACE VIEW v_check_duplicate_period AS

SELECT
    provider_key,
    fiscal_year,
    COUNT(*)::INTEGER
        AS occurrences

FROM v_record_master

GROUP BY
    provider_key,
    fiscal_year

HAVING COUNT(*) > 1;


CREATE OR REPLACE VIEW v_check_orphan_issues AS

SELECT
    i.record_id,
    i.rule_id

FROM v_issue_master i

LEFT JOIN v_record_master r
    USING (record_id)

WHERE r.record_id IS NULL;


CREATE OR REPLACE VIEW v_check_funnel_partition AS

SELECT
    total_records,

    (
        clean_records
        + auto_standardised_records
        + records_requiring_review
    ) AS sum_of_stages,

    unclassified_records,

    (
        clean_records
        + auto_standardised_records
        + records_requiring_review
        = total_records
    ) AS passed

FROM v_remediation_funnel;


-- ============================================================================
-- SECTION 15 — PYTHON VS SQL RECONCILIATION
-- ============================================================================

CREATE OR REPLACE VIEW v_reconciliation AS

WITH sql_findings AS (

    SELECT record_id, rule_id
    FROM v_sql_rule_c01

    UNION ALL

    SELECT record_id, rule_id
    FROM v_sql_rule_c02

    UNION ALL

    SELECT record_id, rule_id
    FROM v_sql_rule_c03

    UNION ALL

    SELECT record_id, rule_id
    FROM v_sql_rule_s03
),

python_findings AS (

    SELECT
        record_id,
        rule_id

    FROM v_issue_master

    WHERE rule_id IN (
        'C01',
        'C02',
        'C03',
        'S03'
    )
)

SELECT
    COALESCE(
        s.rule_id,
        p.rule_id
    ) AS rule_id,

    COALESCE(
        s.record_id,
        p.record_id
    ) AS record_id,

    CASE

        WHEN s.record_id IS NULL
            THEN 'Python only'

        WHEN p.record_id IS NULL
            THEN 'SQL only'

        ELSE 'Agreed'

    END AS reconciliation_status

FROM sql_findings s

FULL OUTER JOIN python_findings p

    ON s.record_id = p.record_id
   AND s.rule_id   = p.rule_id;


CREATE OR REPLACE VIEW v_reconciliation_summary AS

SELECT
    rule_id,

    COUNT(*)::INTEGER
        AS total,

    COUNT(*) FILTER (
        WHERE reconciliation_status = 'Agreed'
    )::INTEGER
        AS agreed,

    COUNT(*) FILTER (
        WHERE reconciliation_status = 'Python only'
    )::INTEGER
        AS python_only,

    COUNT(*) FILTER (
        WHERE reconciliation_status = 'SQL only'
    )::INTEGER
        AS sql_only,

    ROUND(
        100.0
        * COUNT(*) FILTER (
            WHERE reconciliation_status = 'Agreed'
        )
        / NULLIF(COUNT(*), 0),
        2
    ) AS agreement_pct

FROM v_reconciliation

GROUP BY rule_id

ORDER BY rule_id;


-- ============================================================================
-- SECTION 16 — VERIFICATION
-- ============================================================================
--
-- Expected headline figures:
--
-- Total Records              372
-- Records With Any Issue     140
-- Clean Records              232
-- Requires Review             98
-- Auto-standardised           42
-- Issue Instances            168
--
-- Useful verification queries:
--
-- SELECT * FROM v_kpi_headline;
-- SELECT * FROM v_remediation_funnel;
-- SELECT * FROM v_check_funnel_partition;
-- SELECT * FROM v_rule_pareto;
-- SELECT * FROM v_reconciliation_summary;
-- SELECT * FROM v_fiscal_format_distribution;
-- SELECT * FROM v_check_uniqueness;
-- SELECT * FROM v_check_duplicate_period;
-- SELECT * FROM v_check_orphan_issues;
-- ============================================================================