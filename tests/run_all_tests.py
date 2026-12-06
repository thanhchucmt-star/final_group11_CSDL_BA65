#!/usr/bin/env python3
"""
run_all_tests.py: one command that rebuilds the delivery_logistics database
from the SQL files and runs every automated check, then prints a PASS/FAIL
total. Each check tests one declared rule: a constraint, a trigger, a
procedure branch, a view total against the base tables, a privilege, or a
concurrency guarantee.

Usage
    python tests/run_all_tests.py --user root            (password is prompted)
    DL_DB_PASSWORD=... python tests/run_all_tests.py --user root

Warning: the script DROPS and recreates the database delivery_logistics, once
before the tests and once after them (so the database is left exactly as
01-03 create it). Use --keep to leave the post-test state for inspection.
Results are written to output/test_results.txt and output/test_results.csv.
"""
import argparse
import csv
import datetime as dt
import getpass
import os
import subprocess
import sys
import tempfile
import warnings
from decimal import Decimal
from pathlib import Path

import mysql.connector

ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT / "sql"
BUILD_FILES = ["01_schema_and_data.sql", "02_views_procedures_triggers.sql", "03_security_roles.sql"]
DB = "delivery_logistics"
DEMO_USERS = {"dispatch_user": "Dispatch#2026", "account_user": "Account#2026", "report_app": "Report#2026"}

warnings.simplefilter("ignore", DeprecationWarning)   # stored_results() in connector 9.x
RESULTS = []          # (id, group, description, passed, detail)
CFG = {}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def split_sql(text):
    """Split a MySQL script into statements, honouring DELIMITER, quotes and comments."""
    stmts, buf, delim = [], [], ";"
    for line in text.splitlines(keepends=True):
        if line.strip().upper().startswith("DELIMITER "):
            delim = line.strip().split()[1]
            continue
        i, n, quote = 0, len(line), None
        while i < n:
            ch = line[i]
            if quote:
                buf.append(ch)
                if ch == "\\" and quote != "`" and i + 1 < n:
                    buf.append(line[i + 1])
                    i += 1
                elif ch == quote:
                    quote = None
            elif ch in ("'", '"', "`"):
                quote = ch
                buf.append(ch)
            elif line.startswith("--", i) and (i + 2 >= n or line[i + 2] in " \t\r\n"):
                break                                  # comment to end of line
            elif ch == "#":
                break
            elif line.startswith(delim, i):
                stmt = "".join(buf).strip()
                if stmt:
                    stmts.append(stmt)
                buf = []
                i += len(delim)
                continue
            else:
                buf.append(ch)
            i += 1
        if not buf or buf[-1] != "\n":
            buf.append("\n")
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def connect(user=None, password=None, database=DB):
    kw = dict(CFG)
    if user:
        kw["user"], kw["password"] = user, password
    if database:
        kw["database"] = database
    return mysql.connector.connect(autocommit=True, charset="utf8mb4",
                                   collation="utf8mb4_unicode_ci", **kw)


def rebuild():
    cnx = connect(database=None)
    cur = cnx.cursor()
    for name in BUILD_FILES:
        for stmt in split_sql((SQL_DIR / name).read_text(encoding="utf-8")):
            cur.execute(stmt)
            if cur.with_rows:
                cur.fetchall()
    cnx.close()


def record(tid, group, desc, ok, detail=""):
    RESULTS.append((tid, group, desc, bool(ok), str(detail)))
    print(f"[{'PASS' if ok else 'FAIL'}] {tid:<6} {desc}" + (f"  ({detail})" if detail and not ok else ""))


def q(cur, sql, params=None):
    cur.execute(sql, params or ())
    rows = cur.fetchall()
    return rows[0][0] if rows else None


def rows(cur, sql, params=None):
    cur.execute(sql, params or ())
    return cur.fetchall()


def expect_error(cnx, tid, group, desc, sql, contains=None, params=None):
    """Run one statement inside a transaction that is always rolled back; PASS if MySQL rejects it."""
    cur = cnx.cursor()
    cnx.start_transaction()
    try:
        cur.execute(sql, params or ())
        if cur.with_rows:
            cur.fetchall()
        ok, detail = False, "statement was accepted"
    except mysql.connector.Error as e:
        ok = contains is None or contains.lower() in e.msg.lower()
        detail = e.msg
    finally:
        try:
            cnx.rollback()
        except mysql.connector.Error:
            pass
        cur.close()
    record(tid, group, desc, ok, detail)


def expect_ok(cnx, tid, group, desc, sql, params=None, keep=False):
    cur = cnx.cursor()
    if not keep:
        cnx.start_transaction()
    try:
        cur.execute(sql, params or ())
        if cur.with_rows:
            cur.fetchall()
        ok, detail = True, ""
    except mysql.connector.Error as e:
        ok, detail = False, e.msg
    finally:
        if not keep:
            cnx.rollback()
        cur.close()
    record(tid, group, desc, ok, detail)


def call(cur, proc, args):
    return cur.callproc(proc, args)


def call_error(cur, proc, args, contains):
    try:
        cur.callproc(proc, args)
        return False, "call was accepted"
    except mysql.connector.Error as e:
        return contains.lower() in e.msg.lower(), e.msg


# --------------------------------------------------------------------------
# G1 build and schema
# --------------------------------------------------------------------------
def g1_schema(cur):
    g = "Schema"
    s = DB
    exp = [
        ("B01", "10 base tables", "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE'", 10),
        ("B02", "6 views", "SELECT COUNT(*) FROM information_schema.views WHERE table_schema=%s", 6),
        ("B03", "3 stored procedures", "SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema=%s AND routine_type='PROCEDURE'", 3),
        ("B04", "9 triggers", "SELECT COUNT(*) FROM information_schema.triggers WHERE trigger_schema=%s", 9),
        ("B05", "10 foreign keys", "SELECT COUNT(*) FROM information_schema.referential_constraints WHERE constraint_schema=%s", 10),
        ("B06", "15 CHECK constraints", "SELECT COUNT(*) FROM information_schema.check_constraints WHERE constraint_schema=%s", 15),
        ("B07", "9 UNIQUE constraints", "SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema=%s AND constraint_type='UNIQUE'", 9),
        ("B08", "every table uses InnoDB", "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' AND engine<>'InnoDB'", 0),
        ("B09", "every table uses utf8mb4", "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' AND table_collation NOT LIKE 'utf8mb4%%'", 0),
        ("B10", "every table has a primary key", "SELECT COUNT(*) FROM information_schema.tables t WHERE t.table_schema=%s AND t.table_type='BASE TABLE' AND NOT EXISTS (SELECT 1 FROM information_schema.table_constraints c WHERE c.table_schema=t.table_schema AND c.table_name=t.table_name AND c.constraint_type='PRIMARY KEY')", 0),
    ]
    for tid, desc, sql, want in exp:
        got = q(cur, sql, (s,))
        record(tid, g, desc, got == want, f"found {got}")
    v = q(cur, "SELECT VERSION()")
    major = tuple(int(x) for x in v.split("-")[0].split(".")[:3])
    record("B11", g, "server is MySQL 8.0.16 or later (CHECK constraints enforced)", major >= (8, 0, 16), v)


# --------------------------------------------------------------------------
# G2 sample data against the minimums of the brief
# --------------------------------------------------------------------------
def g2_data(cur):
    g = "Sample data"
    for tid, table, minimum in [("D01", "customer", 20), ("D02", "delivery_order", 40), ("D03", "driver", 10),
                                ("D04", "route", 15), ("D05", "cod_collection", 50), ("D06", "staff", 10)]:
        n = q(cur, f"SELECT COUNT(*) FROM {table}")
        record(tid, g, f"{table}: at least {minimum} rows", n >= minimum, f"{n} rows")
    record("D07", g, "some orders paid their COD in part (Partially Collected)",
           q(cur, "SELECT COUNT(*) FROM delivery_order WHERE cod_status='Partially Collected'") > 0)
    record("D08", g, "some orders paid their COD in full (Fully Collected)",
           q(cur, "SELECT COUNT(*) FROM delivery_order WHERE cod_status='Fully Collected'") > 0)
    record("D09", g, "some COD was collected in two or more parts",
           q(cur, "SELECT COUNT(*) FROM (SELECT order_id FROM cod_collection GROUP BY order_id HAVING COUNT(*)>1) x") > 0)
    statuses = {r[0] for r in rows(cur, "SELECT DISTINCT order_status FROM delivery_order")}
    record("D10", g, "orders in Pending, In Transit and Delivered are present",
           {"Pending", "In Transit", "Delivered"} <= statuses, sorted(statuses))


# --------------------------------------------------------------------------
# G3 declarative constraints: every CHECK, FOREIGN KEY and UNIQUE is enforced
# --------------------------------------------------------------------------
def g3_constraints(cnx):
    g = "Constraints"
    E = lambda tid, desc, sql, name: expect_error(cnx, tid, g, desc, sql, name)
    # CHECK (15)
    E("K01", "chk_customer_email rejects a malformed e-mail",
      "INSERT INTO customer (full_name, phone_number, email, address) VALUES ('T', '0900000001', 'not-an-email', 'x')", "chk_customer_email")
    E("K02", "chk_route_dist rejects distance 0",
      "INSERT INTO route (route_name, route_type, distance_km, estimated_time_min) VALUES ('T route', 'Inner City', 0, 10)", "chk_route_dist")
    E("K03", "chk_route_time rejects time 0",
      "INSERT INTO route (route_name, route_type, distance_km, estimated_time_min) VALUES ('T route', 'Inner City', 5, 0)", "chk_route_time")
    E("K04", "chk_order_fee rejects a negative fee",
      "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (1,'a','b','c','0900000000','2026-11-17 18:00:00',-1)", "chk_order_fee")
    E("K05", "chk_order_cod rejects a negative COD amount",
      "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee, cod_amount) VALUES (1,'a','b','c','0900000000','2026-11-17 18:00:00',30000,-5)", "chk_order_cod")
    E("K06", "chk_order_dates rejects delivery before order",
      "UPDATE delivery_order SET delivery_date = '2020-01-01' WHERE order_id = 1", "chk_order_dates")
    E("K07", "chk_order_cod_flag rejects COD status that contradicts the COD amount",
      "UPDATE delivery_order SET cod_amount = 0 WHERE order_id = 1", "chk_order_cod_flag")
    E("K08", "chk_order_status_time rejects a status time before the order date",
      "UPDATE delivery_order SET status_changed_at = '2020-01-01' WHERE order_id = 1", "chk_order_status_time")
    E("K09", "chk_or_seq rejects leg number 11",
      "INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (1, 15, 11)", "chk_or_seq")
    E("K10", "chk_asg_start rejects a start before the assignment",
      "UPDATE assignment SET delivery_start_time = '2020-01-01' WHERE assignment_id = 1", "chk_asg_start")
    E("K11", "chk_asg_end rejects an end before the start",
      "UPDATE assignment SET delivery_end_time = '2020-01-01' WHERE assignment_id = 1", "chk_asg_end")
    E("K12", "chk_asg_done rejects a closed attempt without end time",
      "UPDATE assignment SET delivery_end_time = NULL WHERE assignment_id = 1", "chk_asg_done")
    E("K13", "chk_cod_amount rejects a zero collection",
      "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (151, '2026-11-17 18:00:00', 0, 'Cash')", "chk_cod_amount")
    E("K14", "chk_pay_amount rejects a zero payment",
      "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 18:00:00', 0, 'Customer', 'Cash')", "chk_pay_amount")
    cur = cnx.cursor()
    cnx.start_transaction()
    cur.execute("UPDATE delivery_order SET delivery_date = NULL WHERE order_id = 1")
    kept = q(cur, "SELECT delivery_date IS NOT NULL FROM delivery_order WHERE order_id = 1")
    cnx.rollback()
    record("K15", g, "chk_order_delivered: a Delivered order keeps a delivery date (trigger refills it, CHECK backs it)", kept == 1)
    # FOREIGN KEY (10)
    E("F01", "fk_order_customer rejects an unknown customer",
      "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (999,'a','b','c','0900000000','2026-11-17 18:00:00',30000)", "fk_order_customer")
    E("F02", "fk_order_staff rejects an unknown staff member",
      "INSERT INTO delivery_order (customer_id, created_by, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (1,999,'a','b','c','0900000000','2026-11-17 18:00:00',30000)", "fk_order_staff")
    E("F03", "fk_or_order rejects a leg for an unknown order",
      "INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (9999, 1, 3)", "fk_or_order")
    E("F04", "fk_or_route rejects an unknown route",
      "INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (1, 999, 3)", "fk_or_route")
    E("F05", "fk_asg_order: an order with attempts cannot be deleted (RESTRICT)",
      "DELETE FROM delivery_order WHERE order_id = 1", "fk_asg_order")
    E("F06", "fk_asg_driver: a driver with attempts cannot be deleted (RESTRICT)",
      "DELETE FROM driver WHERE driver_id = 1", "fk_asg_driver")
    E("F07", "fk_asg_staff rejects an unknown dispatcher",
      "UPDATE assignment SET assigned_by = 999 WHERE assignment_id = 1", "fk_asg_staff")
    E("F08", "fk_cod_order rejects COD for an unknown order",
      "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (9999, '2026-11-17 18:00:00', 1000, 'Cash')", "fk_cod_order")
    E("F09", "fk_pay_order rejects a payment for an unknown order",
      "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (9999, '2026-11-17 18:00:00', 1000, 'Customer', 'Cash')", "fk_pay_order")
    E("F10", "fk_osh_order rejects history for an unknown order",
      "INSERT INTO order_status_history (order_id, old_status, new_status, changed_at) VALUES (9999, NULL, 'Pending', '2026-11-17 18:00:00')", "fk_osh_order")
    # UNIQUE (9)
    c1 = rows(cur, "SELECT phone_number, email FROM customer WHERE email IS NOT NULL LIMIT 1")[0]
    d1 = rows(cur, "SELECT phone_number, vehicle_number, license_number FROM driver WHERE driver_id = 1")[0]
    s1 = rows(cur, "SELECT phone, email FROM staff WHERE staff_id = 1")[0]
    r1 = q(cur, "SELECT route_name FROM route WHERE route_id = 1")
    cur.close()
    E("U01", "uq_customer_phone rejects a duplicate phone",
      f"INSERT INTO customer (full_name, phone_number, address) VALUES ('T', '{c1[0]}', 'x')", "uq_customer_phone")
    E("U02", "uq_customer_email rejects a duplicate e-mail",
      f"INSERT INTO customer (full_name, phone_number, email, address) VALUES ('T', '0900000002', '{c1[1]}', 'x')", "uq_customer_email")
    E("U03", "uq_driver_phone rejects a duplicate phone",
      f"INSERT INTO driver (full_name, phone_number, vehicle_number, license_number, region) VALUES ('T', '{d1[0]}', 'T-1', 'T-1', 'Inner City')", "uq_driver_phone")
    E("U04", "uq_driver_vehicle rejects a duplicate plate",
      f"INSERT INTO driver (full_name, phone_number, vehicle_number, license_number, region) VALUES ('T', '0900000003', '{d1[1]}', 'T-2', 'Inner City')", "uq_driver_vehicle")
    E("U05", "uq_driver_license rejects a duplicate licence",
      f"INSERT INTO driver (full_name, phone_number, vehicle_number, license_number, region) VALUES ('T', '0900000004', 'T-3', '{d1[2]}', 'Inner City')", "uq_driver_license")
    E("U06", "uq_staff_phone rejects a duplicate phone",
      f"INSERT INTO staff (full_name, role, phone, email) VALUES ('T', 'Manager', '{s1[0]}', 't1@x.vn')", "uq_staff_phone")
    E("U07", "uq_staff_email rejects a duplicate e-mail",
      f"INSERT INTO staff (full_name, role, phone, email) VALUES ('T', 'Manager', '0900000005', '{s1[1]}')", "uq_staff_email")
    E("U08", "uq_route_name rejects a duplicate route name",
      f"INSERT INTO route (route_name, route_type, distance_km, estimated_time_min) VALUES ('{r1}', 'Inner City', 5, 10)", "uq_route_name")
    E("U09", "uq_order_route_seq rejects two legs with the same sequence number",
      "INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (1, 15, 1)", "uq_order_route_seq")
    # NOT NULL / ENUM samples
    E("N01", "NOT NULL: an order needs a receiver phone",
      "INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone, order_date, shipping_fee) VALUES (1,'a','b','c',NULL,'2026-11-17 18:00:00',30000)", "cannot be null")
    E("N02", "ENUM: an unknown payment type is rejected (strict mode)",
      "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 18:00:00', 1000, 'Bank', 'Cash')", "payment_type")


# --------------------------------------------------------------------------
# G4 views reconciled with the base tables (on freshly loaded data)
# --------------------------------------------------------------------------
def g4_views(cur):
    g = "Views"
    V = lambda tid, desc, a, b: record(tid, g, desc, a == b, f"view {a} vs base {b}")
    V("V01", "v_order_summary has one row per non-cancelled order",
      q(cur, "SELECT COUNT(*) FROM v_order_summary"),
      q(cur, "SELECT COUNT(*) FROM delivery_order WHERE order_status <> 'Cancelled'"))
    V("V02", "v_order_summary: total COD collected equals COD_COLLECTION",
      q(cur, "SELECT SUM(total_collected) FROM v_order_summary"),
      q(cur, "SELECT SUM(c.amount_collected) FROM cod_collection c JOIN delivery_order o USING (order_id) WHERE o.order_status <> 'Cancelled'"))
    V("V03", "v_order_summary: cod_remaining = cod_amount - total_collected on every row",
      q(cur, "SELECT COUNT(*) FROM v_order_summary WHERE cod_remaining <> cod_amount - total_collected"), 0)
    V("V04", "v_order_summary: driver is the driver of the latest attempt on every row",
      q(cur, """SELECT COUNT(*) FROM v_order_summary v
                LEFT JOIN (SELECT a.order_id, d.full_name FROM assignment a JOIN driver d USING (driver_id)
                           WHERE a.assignment_id = (SELECT MAX(assignment_id) FROM assignment x WHERE x.order_id = a.order_id)) t
                       ON t.order_id = v.order_id
                WHERE NOT (v.driver_name <=> t.full_name)"""), 0)
    V("V05", "v_monthly_shipping_revenue: orders per month add up to all orders",
      q(cur, "SELECT SUM(total_orders) FROM v_monthly_shipping_revenue"), q(cur, "SELECT COUNT(*) FROM delivery_order"))
    V("V06", "v_monthly_shipping_revenue: delivered orders add up",
      q(cur, "SELECT SUM(delivered_orders) FROM v_monthly_shipping_revenue"),
      q(cur, "SELECT COUNT(*) FROM delivery_order WHERE order_status='Delivered'"))
    V("V07", "v_monthly_shipping_revenue: fee billed equals the fees of non-cancelled orders",
      q(cur, "SELECT SUM(total_shipping_fee) FROM v_monthly_shipping_revenue"),
      q(cur, "SELECT SUM(shipping_fee) FROM delivery_order WHERE order_status <> 'Cancelled'"))
    V("V08", "v_monthly_shipping_revenue: fee received equals customer payments",
      q(cur, "SELECT SUM(shipping_fee_received) FROM v_monthly_shipping_revenue"),
      q(cur, "SELECT SUM(amount) FROM payment WHERE payment_type='Customer'"))
    V("V09", "v_monthly_shipping_revenue: COD collected equals COD_COLLECTION",
      q(cur, "SELECT SUM(total_cod_collected) FROM v_monthly_shipping_revenue"),
      q(cur, "SELECT SUM(amount_collected) FROM cod_collection"))
    V("V10", "v_driver_performance: successful deliveries equal delivered attempts",
      q(cur, "SELECT SUM(successful_deliveries) FROM v_driver_performance"),
      q(cur, "SELECT COUNT(*) FROM assignment a JOIN driver d USING (driver_id) WHERE a.status='Delivered' AND d.driver_status<>'Inactive'"))
    V("V11", "v_driver_performance: failed deliveries equal failed attempts",
      q(cur, "SELECT SUM(failed_deliveries) FROM v_driver_performance"),
      q(cur, "SELECT COUNT(*) FROM assignment a JOIN driver d USING (driver_id) WHERE a.status='Failed' AND d.driver_status<>'Inactive'"))
    V("V12", "v_driver_performance: cash on hand = cash collected - cash handed over (every driver)",
      q(cur, "SELECT COUNT(*) FROM v_driver_performance WHERE cod_cash_on_hand <> cod_cash_collected - cod_cash_remitted"), 0)
    V("V13", "v_driver_performance: success rate between 0 and 100",
      q(cur, "SELECT COUNT(*) FROM v_driver_performance WHERE success_rate_pct < 0 OR success_rate_pct > 100"), 0)
    V("V14", "v_cod_outstanding lists every delivered COD order not fully collected",
      q(cur, "SELECT COUNT(*) FROM v_cod_outstanding"),
      q(cur, "SELECT COUNT(*) FROM delivery_order WHERE order_status='Delivered' AND cod_amount>0 AND cod_status<>'Fully Collected'"))
    V("V15", "v_cod_outstanding: remaining amount equals COD amount minus collections",
      q(cur, "SELECT SUM(remaining_amount) FROM v_cod_outstanding"),
      q(cur, """SELECT SUM(o.cod_amount - COALESCE(c.s,0)) FROM delivery_order o
                LEFT JOIN (SELECT order_id, SUM(amount_collected) s FROM cod_collection GROUP BY order_id) c USING (order_id)
                WHERE o.order_status='Delivered' AND o.cod_amount>0 AND o.cod_status<>'Fully Collected'"""))
    as_of = q(cur, "SELECT as_of FROM v_data_as_of")
    latest = q(cur, """SELECT GREATEST((SELECT MAX(changed_at) FROM order_status_history),
                                       (SELECT MAX(collection_date) FROM cod_collection),
                                       (SELECT MAX(payment_date) FROM payment),
                                       (SELECT MAX(delivery_end_time) FROM assignment))""")
    V("V16", "v_data_as_of equals the latest business event in the data", as_of, latest)
    V("V17", "v_cod_outstanding: ages are measured from v_data_as_of, not the server clock",
      q(cur, "SELECT COUNT(*) FROM v_cod_outstanding v CROSS JOIN v_data_as_of r WHERE v.days_since_delivery <> DATEDIFF(r.as_of, v.delivery_date)"), 0)
    V("V18", "v_cod_outstanding: order 107 is 83 days old on any run date (reproducible)",
      q(cur, "SELECT days_since_delivery FROM v_cod_outstanding WHERE order_id = 107"), 83)
    bad = rows(cur, "SELECT rule_name, violations FROM v_data_integrity_check WHERE violations <> 0")
    record("V19", g, "v_data_integrity_check: all 9 rules return 0 on the loaded data", not bad, bad)
    # overall_status recomputed independently for every order
    mism = 0
    for order_status, cod_status, fee_status, overall in rows(
            cur, "SELECT order_status, cod_status, fee_status, overall_status FROM delivery_order"):
        if order_status in ("Pending", "Cancelled"):
            want = order_status
        elif order_status == "Delivered" or cod_status == "Fully Collected":
            want = "Paid" if fee_status == "Paid" and cod_status in ("Not Required", "Fully Collected") else "Delivered"
        else:
            want = "In Transit"
        mism += want != overall
    record("V20", g, "overall_status follows the brief's rules on every order (recomputed in Python)", mism == 0, f"{mism} mismatches")
    V("V21", "v_order_summary shows overall_status equal to the table",
      q(cur, "SELECT COUNT(*) FROM v_order_summary v JOIN delivery_order o USING (order_id) WHERE v.overall_status <> o.overall_status"), 0)


# --------------------------------------------------------------------------
# G5 Python reporting program
# --------------------------------------------------------------------------
def g5_python():
    g = "Python"
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [sys.executable, str(ROOT / "python" / "report.py"), "--host", CFG["host"], "--port", str(CFG["port"]),
               "--user", "report_app", "--password", DEMO_USERS["report_app"], "--out", tmp]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        record("P01", g, "report.py runs under the read-only account and exits with code 0", p.returncode == 0,
               (p.stderr or p.stdout)[-300:])
        charts = list(Path(tmp, "charts").glob("*.png"))
        csvs = list(Path(tmp, "csv").glob("*.csv"))
        record("P02", g, "report.py writes 5 charts and 8 CSV files", len(charts) == 5 and len(csvs) == 8,
               f"{len(charts)} charts, {len(csvs)} CSV")
        record("P03", g, "report.py reads the integrity view and reports all 9 rules passing",
               "all 9 rules pass" in p.stdout)
        record("P04", g, "report.py calls sp_monthly_cod_report and prints its OUT total",
               "sp_monthly_cod_report" in p.stdout)


# --------------------------------------------------------------------------
# G6 triggers (each case in a transaction that is rolled back)
# --------------------------------------------------------------------------
def g6_triggers(cnx):
    g = "Triggers"
    cur = cnx.cursor()
    # T1 / T8
    cnx.start_transaction()
    cur.execute("""INSERT INTO delivery_order (customer_id, created_by, pickup_address, delivery_address, receiver_name,
                   receiver_phone, order_date, shipping_fee, cod_amount, order_status, cod_status, fee_status)
                   VALUES (3, 5, 'a', 'b', 'c', '0912345678', '2026-11-17 18:05:00', 30000, 650000,
                           'Delivered', 'Fully Collected', 'Paid')""")
    oid = cur.lastrowid
    r = rows(cur, "SELECT order_status, cod_status, fee_status, status_changed_at FROM delivery_order WHERE order_id=%s", (oid,))[0]
    record("T01", g, "T1 forces a new order to Pending whatever the INSERT says", r[0] == "Pending", r[0])
    record("T02", g, "T1 derives cod_status Uncollected and fee_status Unpaid", r[1:3] == ("Uncollected", "Unpaid"), r[1:3])
    record("T03", g, "T1 sets the status time to the order time", r[3] == dt.datetime(2026, 11, 17, 18, 5), r[3])
    h = rows(cur, "SELECT old_status, new_status, changed_at FROM order_status_history WHERE order_id=%s", (oid,))
    record("T04", g, "T8 writes the first audit entry (NULL -> Pending) at the order time",
           h == [(None, "Pending", dt.datetime(2026, 11, 17, 18, 5))], h)
    cur.execute("""INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone,
                   order_date, shipping_fee, cod_amount) VALUES (3,'a','b','c','0912345679','2026-11-17 18:06:00',0,0)""")
    r = rows(cur, "SELECT cod_status, fee_status FROM delivery_order WHERE order_id=%s", (cur.lastrowid,))[0]
    record("T05", g, "T1: no COD and no fee gives Not Required and Paid", r == ("Not Required", "Paid"), r)
    cnx.rollback()
    # T2 rejections
    cancelled_cod = q(cur, "SELECT MIN(order_id) FROM delivery_order WHERE order_status='Cancelled' AND cod_amount>0")
    E = lambda tid, desc, sql, txt: expect_error(cnx, tid, g, desc, sql, txt)
    E("T06", "T2 rejects COD on an order not yet picked up",
      "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (166, '2026-11-17 18:00:00', 1000, 'Cash')", "cannot be collected")
    E("T07", "T2 rejects COD on a cancelled order",
      f"INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES ({cancelled_cod}, '2026-11-17 18:00:00', 1000, 'Cash')", "cannot be collected")
    E("T08", "T2 rejects COD on an order without COD",
      "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (159, '2026-11-17 18:00:00', 1000, 'Cash')", "no COD amount")
    E("T09", "T2 rejects a collection above the COD still owed",
      "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (151, '2026-11-17 18:00:00', 3740001, 'Cash')", "over-collection")
    # T3 + overall_status (brief rule: COD complete -> Delivered / Paid)
    cnx.start_transaction()
    cur.execute("INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (158, '2026-11-17 16:20:00', 210000, 'Cash')")
    r1 = rows(cur, "SELECT cod_status, overall_status FROM delivery_order WHERE order_id=158")[0]
    cur.execute("INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (158, '2026-11-17 16:25:00', 1000000, 'Transfer')")
    r2 = rows(cur, "SELECT cod_status, overall_status, order_status FROM delivery_order WHERE order_id=158")[0]
    cnx.rollback()
    record("T10", g, "T3 sets Partially Collected after a partial collection", r1[0] == "Partially Collected", r1)
    record("T11", g, "T3 sets Fully Collected when the total reaches cod_amount", r2[0] == "Fully Collected", r2)
    record("T12", g, "brief rule: COD complete and fee paid -> overall status Paid (order 158)", r2[1] == "Paid", r2)
    record("T13", g, "the physical status is untouched by money (order 158 stays In Transit)", r2[2] == "In Transit", r2)
    # T4 rejections
    E("T14", "T4 rejects a fee payment above the fee still owed",
      "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (1, '2026-11-17 18:00:00', 1000, 'Customer', 'Cash')", "exceeds the amount due")
    E("T15", "T4 rejects a driver hand-over above the cash collected",
      "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (151, '2026-11-17 18:00:00', 1000, 'Driver', 'Cash')", "exceeds the amount due")
    # T5
    cnx.start_transaction()
    cur.execute("INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 18:00:00', 10000, 'Customer', 'Cash')")
    f1 = q(cur, "SELECT fee_status FROM delivery_order WHERE order_id=164")
    cur.execute("INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164, '2026-11-17 18:10:00', 18000, 'Customer', 'Cash')")
    f2 = q(cur, "SELECT fee_status FROM delivery_order WHERE order_id=164")
    cnx.rollback()
    record("T16", g, "T5 sets Partially Paid after part of the fee", f1 == "Partially Paid", f1)
    record("T17", g, "T5 sets Paid when the fee is covered", f2 == "Paid", f2)
    # T7 state machine: all 8 illegal transitions
    cancelled = q(cur, "SELECT MIN(order_id) FROM delivery_order WHERE order_status='Cancelled'")
    illegal = [("Pending", 166, "Delivered"), ("In Transit", 159, "Cancelled"), ("Delivered", 1, "Pending"),
               ("Delivered", 1, "In Transit"), ("Delivered", 1, "Cancelled"), ("Cancelled", cancelled, "Pending"),
               ("Cancelled", cancelled, "In Transit"), ("Cancelled", cancelled, "Delivered")]
    for k, (old, oid, new) in enumerate(illegal, start=1):
        E(f"T{17 + k}", f"T7 rejects {old} -> {new}",
          f"UPDATE delivery_order SET order_status='{new}', delivery_date=COALESCE(delivery_date,'2026-11-17 19:00:00'), "
          f"status_changed_at='2026-11-17 19:00:00' WHERE order_id={oid}", "illegal status change")
    legal = [("Pending", 165, "Cancelled"), ("Pending", 165, "In Transit"), ("In Transit", 159, "Pending"),
             ("In Transit", 159, "Delivered")]
    for k, (old, oid, new) in enumerate(legal, start=1):
        expect_ok(cnx, f"T{25 + k}", g, f"T7 accepts {old} -> {new}",
                  f"UPDATE delivery_order SET order_status='{new}', status_changed_at='2026-11-17 19:00:00' WHERE order_id={oid}")
    E("T30", "T7 rejects a status time earlier than the previous change",
      "UPDATE delivery_order SET order_status='Pending', status_changed_at='2026-11-01 00:00:00' WHERE order_id=159", "earlier than its previous")
    # T9 audit with business time
    cnx.start_transaction()
    cur.execute("UPDATE delivery_order SET order_status='Cancelled', status_changed_at='2026-11-17 18:10:00' WHERE order_id=165")
    h = rows(cur, "SELECT old_status, new_status, changed_at FROM order_status_history WHERE order_id=165 ORDER BY history_id DESC LIMIT 1")
    cnx.rollback()
    record("T31", g, "T9 logs the change with the business time carried by the statement",
           h == [("Pending", "Cancelled", dt.datetime(2026, 11, 17, 18, 10))], h)
    cur.close()


# --------------------------------------------------------------------------
# G7 stored procedures (these commit; they run on a test copy of the data)
# --------------------------------------------------------------------------
def g7_procedures(cnx):
    g = "Procedures"
    cur = cnx.cursor()
    attempts = lambda oid: q(cur, "SELECT COUNT(*) FROM assignment WHERE order_id=%s", (oid,))
    status = lambda oid: q(cur, "SELECT order_status FROM delivery_order WHERE order_id=%s", (oid,))

    out = call(cur, "sp_assign_driver", [164, 3, "2026-11-17 16:30:00", 2, ""])
    record("S01", g, "sp_assign_driver assigns a Pending order and returns a confirmation",
           out[4] and out[4].startswith("Assignment"), out[4])
    record("S02", g, "the order moves to In Transit", status(164) == "In Transit", status(164))
    h = rows(cur, "SELECT new_status, changed_at FROM order_status_history WHERE order_id=164 ORDER BY history_id DESC LIMIT 1")
    record("S03", g, "the audit trail records In Transit at the assignment time",
           h == [("In Transit", dt.datetime(2026, 11, 17, 16, 30))], h)
    out = call(cur, "sp_assign_driver", [164, 5, "2026-11-17 16:45:00", 2, ""])
    record("S04", g, "reassignment updates the open attempt instead of adding one",
           attempts(164) == 1 and q(cur, "SELECT driver_id FROM assignment WHERE order_id=164") == 5, out[4])
    cases = [("S05", "same driver twice", [164, 5, "2026-11-17 16:50:00", 2, ""], "already assigned"),
             ("S06", "driver on leave", [166, 8, "2026-11-17 16:50:00", 2, ""], "not available"),
             ("S07", "wrong fleet for the route", [162, 3, "2026-11-17 16:50:00", 2, ""], "needs an Inter-Province"),
             ("S08", "order already delivered", [1, 3, "2026-11-17 16:50:00", 2, ""], "already Delivered"),
             ("S09", "unknown order", [9999, 3, "2026-11-17 16:50:00", 2, ""], "does not exist"),
             ("S10", "unknown driver", [166, 999, "2026-11-17 16:50:00", 2, ""], "does not exist"),
             ("S11", "assignment before the order date", [166, 7, "2026-11-01 08:00:00", 2, ""], "earlier than the order date")]
    for tid, desc, args, txt in cases:
        ok, msg = call_error(cur, "sp_assign_driver", args, txt)
        record(tid, g, f"sp_assign_driver raises SQLSTATE 45000: {desc}", ok, msg)
    before = attempts(166)
    ok, msg = call_error(cur, "sp_assign_driver", [166, 7, "2026-11-17 16:50:00", 999, ""], "fk_asg_staff")
    record("S12", g, "an SQL error inside the call is re-raised and rolled back", ok and attempts(166) == before
           and status(166) == "Pending", msg)
    cur.execute("""INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name, receiver_phone,
                   order_date, shipping_fee) VALUES (2, 'a', 'b', 'No route', '0911111111', '2026-11-17 15:00:00', 30000)""")
    noroute = cur.lastrowid
    ok, msg = call_error(cur, "sp_assign_driver", [noroute, 3, "2026-11-17 16:50:00", 2, ""], "no planned route")
    record("S13", g, "sp_assign_driver raises SQLSTATE 45000: order without a planned route", ok, msg)
    # capacity: bring driver 4 to 5 open orders, then a sixth is refused
    load = q(cur, "SELECT COUNT(*) FROM assignment WHERE driver_id=4 AND status='In Progress'")
    for k in range(5 - load):
        cur.execute("""INSERT INTO delivery_order (customer_id, pickup_address, delivery_address, receiver_name,
                       receiver_phone, order_date, shipping_fee) VALUES (2,'a','b','Cap',%s,'2026-11-17 15:00:00',30000)""",
                    (f"09222{k:05d}",))
        oid = cur.lastrowid
        cur.execute("INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (%s, 2, 1)", (oid,))
        call(cur, "sp_assign_driver", [oid, 4, "2026-11-17 16:00:00", 2, ""])
    cur.execute("INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (%s, 2, 1)", (noroute,))
    ok, msg = call_error(cur, "sp_assign_driver", [noroute, 4, "2026-11-17 16:50:00", 2, ""], "orders in progress")
    record("S14", g, "sp_assign_driver refuses a sixth open order for one driver", ok, msg)

    asg = q(cur, "SELECT assignment_id FROM assignment WHERE order_id=164 AND status='In Progress'")
    out = call(cur, "sp_complete_delivery", [asg, "2026-11-17 17:40:00", True, None, ""])
    record("S15", g, "sp_complete_delivery closes the attempt as Delivered", out[4] and "Delivered" in out[4], out[4])
    record("S16", g, "T6 then sets the order Delivered with the delivery time",
           rows(cur, "SELECT order_status, delivery_date FROM delivery_order WHERE order_id=164")
           == [("Delivered", dt.datetime(2026, 11, 17, 17, 40))])
    ok, msg = call_error(cur, "sp_complete_delivery", [asg, "2026-11-17 18:00:00", True, None, ""], "already Delivered")
    record("S17", g, "sp_complete_delivery raises SQLSTATE 45000: attempt already closed", ok, msg)
    ok, msg = call_error(cur, "sp_complete_delivery", [99999, "2026-11-17 18:00:00", True, None, ""], "does not exist")
    record("S18", g, "sp_complete_delivery raises SQLSTATE 45000: unknown attempt", ok, msg)
    asg151 = q(cur, "SELECT assignment_id FROM assignment WHERE order_id=151 AND status='In Progress'")
    ok, msg = call_error(cur, "sp_complete_delivery", [asg151, "2020-01-01 00:00:00", False, None, ""], "earlier than start")
    record("S19", g, "sp_complete_delivery raises SQLSTATE 45000: end before start", ok, msg)
    call(cur, "sp_complete_delivery", [asg151, "2026-11-17 16:10:00", False, "Receiver not reachable", ""])
    record("S20", g, "a failed attempt sends the order back to Pending (T6)", status(151) == "Pending", status(151))
    call(cur, "sp_assign_driver", [151, 7, "2026-11-17 17:00:00", 3, ""])
    record("S21", g, "the order can be reassigned and both attempts are kept",
           status(151) == "In Transit" and attempts(151) == 2, attempts(151))

    # sp_monthly_cod_report: OUT total and result set equal the base table, month by month
    months = rows(cur, "SELECT DISTINCT YEAR(collection_date), MONTH(collection_date) FROM cod_collection ORDER BY 1, 2")
    for k, (y, m) in enumerate(months, start=1):
        out = cur.callproc("sp_monthly_cod_report", [y, m, 0])
        daily = [r for res in cur.stored_results() for r in res.fetchall()]
        base = q(cur, "SELECT SUM(amount_collected) FROM cod_collection WHERE YEAR(collection_date)=%s AND MONTH(collection_date)=%s", (y, m))
        ok = out[2] == base and sum(r[5] for r in daily) == base
        record(f"M{k:02d}", g, f"sp_monthly_cod_report {y}-{m:02d}: OUT total and daily rows equal COD_COLLECTION", ok,
               f"OUT {out[2]}, rows {sum(r[5] for r in daily)}, base {base}")
    n = len(months)
    out = cur.callproc("sp_monthly_cod_report", [2025, 1, 0])
    daily = [r for res in cur.stored_results() for r in res.fetchall()]
    record(f"M{n + 1:02d}", g, "sp_monthly_cod_report: a month without COD returns no rows and total 0",
           out[2] == 0 and not daily, out[2])
    for k, bad in enumerate((0, 13), start=n + 2):
        ok, msg = call_error(cur, "sp_monthly_cod_report", [2026, bad, 0], "between 1 and 12")
        record(f"M{k:02d}", g, f"sp_monthly_cod_report rejects month {bad}", ok, msg)
    cur.close()


# --------------------------------------------------------------------------
# G8 roles and privileges
# --------------------------------------------------------------------------
def g8_roles():
    g = "Security"
    disp = connect("dispatch_user", DEMO_USERS["dispatch_user"])
    acc = connect("account_user", DEMO_USERS["account_user"])
    rep = connect("report_app", DEMO_USERS["report_app"])
    expect_ok(disp, "R01", g, "dispatcher can read v_order_summary", "SELECT COUNT(*) FROM v_order_summary")
    expect_error(disp, "R02", g, "dispatcher cannot UPDATE delivery_order directly",
                 "UPDATE delivery_order SET order_status='Cancelled' WHERE order_id=165", "denied")
    expect_error(disp, "R03", g, "dispatcher cannot DELETE assignment rows",
                 "DELETE FROM assignment WHERE assignment_id=1", "denied")
    expect_error(disp, "R04", g, "dispatcher cannot INSERT payments",
                 "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (164,'2026-11-17 18:00:00',1,'Customer','Cash')", "denied")
    c = disp.cursor()
    ok, msg = call_error(c, "sp_assign_driver", [166, 8, "2026-11-17 16:50:00", 2, ""], "not available")
    record("R05", g, "dispatcher can EXECUTE sp_assign_driver (reaches the business check, not a privilege error)", ok, msg)
    ok, msg = call_error(c, "sp_monthly_cod_report", [2026, 10, 0], "denied")
    record("R06", g, "dispatcher cannot EXECUTE sp_monthly_cod_report", ok, msg)
    expect_ok(acc, "R07", g, "accountant can INSERT a payment (rolled back)",
              "INSERT INTO payment (order_id, payment_date, amount, payment_type, payment_method) VALUES (166,'2026-11-17 18:00:00',1000,'Customer','Cash')")
    expect_error(acc, "R08", g, "accountant cannot UPDATE a payment",
                 "UPDATE payment SET amount=1 WHERE payment_id=1", "denied")
    expect_error(acc, "R09", g, "accountant cannot DELETE a payment",
                 "DELETE FROM payment WHERE payment_id=1", "denied")
    expect_error(acc, "R10", g, "accountant cannot DELETE a COD collection",
                 "DELETE FROM cod_collection WHERE collection_id=1", "denied")
    expect_ok(rep, "R11", g, "analyst account can read every view", "SELECT * FROM v_monthly_shipping_revenue")
    expect_error(rep, "R12", g, "analyst account cannot INSERT",
                 "INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) VALUES (151,'2026-11-17 18:00:00',1,'Cash')", "denied")
    expect_error(rep, "R13", g, "analyst account cannot UPDATE",
                 "UPDATE driver SET driver_status='Inactive' WHERE driver_id=1", "denied")
    c = rep.cursor()
    try:
        c.callproc("sp_monthly_cod_report", [2026, 10, 0])
        [r.fetchall() for r in c.stored_results()]
        record("R14", g, "analyst account can EXECUTE sp_monthly_cod_report", True)
    except mysql.connector.Error as e:
        record("R14", g, "analyst account can EXECUTE sp_monthly_cod_report", False, e.msg)
    ok, msg = call_error(c, "sp_assign_driver", [166, 7, "2026-11-17 16:50:00", 2, ""], "denied")
    record("R15", g, "analyst account cannot EXECUTE sp_assign_driver", ok, msg)
    for x in (disp, acc, rep):
        x.close()


# --------------------------------------------------------------------------
# G9 concurrency and G10 final integrity
# --------------------------------------------------------------------------
def g9_concurrency(cur):
    g = "Concurrency"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_concurrency as tc
    tc.CFG.update({k: v for k, v in CFG.items()}, database=DB)
    for tid, desc, fn in [("C01", "same order, same driver, 2 concurrent calls x 10: one attempt each round", tc.c1_same_order_same_driver),
                          ("C02", "driver at 4/5 receives 2 orders at once: load stops at 5", tc.c2_capacity),
                          ("C03", "two concurrent COD inserts above the COD amount: one rejected", tc.c3_cod_race)]:
        ok, detail = fn(cur)
        record(tid, g, desc, ok, detail)


def g10_integrity(cur):
    g = "Integrity"
    for k, (rule, n) in enumerate(rows(cur, "SELECT rule_name, violations FROM v_data_integrity_check"), start=1):
        record(f"I{k:02d}", g, f"after all tests: {rule}", n == 0, f"{n} violations")


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Rebuild delivery_logistics and run every automated check")
    ap.add_argument("--host", default=os.getenv("DL_DB_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.getenv("DL_DB_PORT", "3306")))
    ap.add_argument("--user", default=os.getenv("DL_DB_USER", "root"))
    ap.add_argument("--password", default=os.getenv("DL_DB_PASSWORD"))
    ap.add_argument("--keep", action="store_true", help="leave the post-test data instead of rebuilding")
    a = ap.parse_args()
    pwd = a.password if a.password is not None else getpass.getpass(f"MySQL password for {a.user}: ")
    CFG.update(host=a.host, port=a.port, user=a.user, password=pwd)

    started = dt.datetime.now()
    print("Rebuilding delivery_logistics from", ", ".join(BUILD_FILES))
    rebuild()
    cnx = connect()
    cur = cnx.cursor()
    g1_schema(cur)
    g2_data(cur)
    g3_constraints(cnx)
    g4_views(cur)
    g5_python()
    g6_triggers(cnx)
    g7_procedures(cnx)
    g8_roles()
    g9_concurrency(cur)
    g10_integrity(cur)
    cnx.close()
    if not a.keep:
        rebuild()

    passed = sum(r[3] for r in RESULTS)
    total = len(RESULTS)
    groups = {}
    for _, grp, _, ok, _ in RESULTS:
        p, t = groups.get(grp, (0, 0))
        groups[grp] = (p + ok, t + 1)
    lines = [f"{grp:<12} {p:>3}/{t:<3}" for grp, (p, t) in groups.items()]
    summary = (f"\n{'=' * 60}\nTOTAL: {passed}/{total} checks passed, {total - passed} failed"
               f"  (run {started:%Y-%m-%d %H:%M}, {(dt.datetime.now() - started).seconds}s)\n" + "\n".join(lines))
    print(summary)

    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    with open(out / "test_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "group", "check", "result", "detail"])
        for tid, grp, desc, ok, detail in RESULTS:
            w.writerow([tid, grp, desc, "PASS" if ok else "FAIL", detail])
    with open(out / "test_results.txt", "w", encoding="utf-8") as f:
        for tid, grp, desc, ok, detail in RESULTS:
            f.write(f"[{'PASS' if ok else 'FAIL'}] {tid:<6} {grp:<12} {desc}\n")
        f.write(summary + "\n")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
