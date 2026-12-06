# Delivery & Logistics Management System (Group 11, Business Analytics 65)

MySQL database, Python reporting and automated tests for Case 02 (Delivery Logistics) of the Business Databases final project.
Report: `report/Final_Group11_CSDL_BA65.pdf` (Word source `report/Final_Group11_CSDL_BA65.docx`).

Requires MySQL 8.0.16 or later (older versions parse CHECK constraints but do not enforce them). Tested on MySQL 8.0.46 (command line) and 8.4.11 (MySQL Workbench).

## Build the database

**MySQL Workbench:** File > Open SQL Script > `sql/00_full_build.sql` > Execute (lightning icon). Refresh the Schemas panel: `delivery_logistics` shows 10 tables, 6 views and 3 stored procedures.

**Command line:**

```bash
mysql -u root -p < sql/00_full_build.sql
```

`00_full_build.sql` is `01_schema_and_data.sql` + `02_views_procedures_triggers.sql` + `03_security_roles.sql` in the required order (data first, triggers after, so loading does not fire them). It drops and recreates `delivery_logistics`.

## Run the reports and the tests

```bash
pip install -r python/requirements.txt
python python/report.py --user report_app          # read-only account; password in sql/03_security_roles.sql
python tests/run_all_tests.py --user root           # rebuilds the database, runs 176 checks, prints PASS/FAIL totals
python tests/test_concurrency.py --user root        # concurrency tests C1 to C3 only
```

`run_all_tests.py` drops and recreates `delivery_logistics` before and after the run, so point it at a server that holds no other copy of that database. Results are written to `output/test_results.txt` and `output/test_results.csv`.

Scenario script for MySQL Workbench: `sql/04_test_scenarios.sql` (changes data; rebuild with `00_full_build.sql` afterwards). Analytical queries: `sql/05_analytics_queries.sql`.

## Folder contents

| Path | Content |
|---|---|
| `sql/` | Build scripts (00 to 03), scenario tests (04), analytical queries (05), `workbench_screenshots.sql` |
| `python/report.py` | Reporting program: 5 charts and 8 CSV extracts; calls `sp_monthly_cod_report` |
| `python/generate_data.py` | Event-driven sample data generator (seed 65) |
| `tests/` | `run_all_tests.py` (176 checks), `test_concurrency.py` |
| `tools/` | Scripts that draw the ERD and architecture figure and render query outputs from real runs |
| `output/` | Charts, CSV files, test results and logs |
| `docs/` | ERD, diagrams, MySQL Workbench screenshots, query-output figures |
| `report/` | Final report (PDF and DOCX) |

All data is synthetic. Names, phone numbers, plates and licence numbers are fictitious.
