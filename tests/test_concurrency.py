"""
test_concurrency.py
Fires sp_assign_driver (and COD inserts) from two connections at the same
instant to show that the locking reads inside the procedure and the triggers
serialise the calls. Run after 01-03 on a fresh database; it inserts its own
test orders. Also imported by run_all_tests.py.

Usage: python test_concurrency.py --user root     (password is prompted)
"""
import argparse
import getpass
import threading

import mysql.connector

CFG = {}


def connect():
    return mysql.connector.connect(autocommit=True, **CFG)


def new_order(cur, n, cod=0):
    cur.execute("""INSERT INTO delivery_order (customer_id, created_by, pickup_address, delivery_address,
                   receiver_name, receiver_phone, order_date, shipping_fee, cod_amount)
                   VALUES (1, 5, '1 Xuân Thủy, Cầu Giấy, Hà Nội', '2 Tây Sơn, Đống Đa, Hà Nội',
                           'Concurrency Test', %s, '2026-11-17 15:00:00', 30000, %s)""",
                (f"0999{n:06d}", cod))
    oid = cur.lastrowid
    cur.execute("INSERT INTO order_route (order_id, route_id, sequence_no) VALUES (%s, 1, 1), (%s, 3, 2)",
                (oid, oid))
    return oid


def race(calls):
    """Run each (order_id, driver_id) call in its own connection, released together."""
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def worker(i, order_id, driver_id):
        cnx = connect()
        cur = cnx.cursor()
        barrier.wait()
        try:
            out = cur.callproc("sp_assign_driver", [order_id, driver_id, "2026-11-17 16:00:00", 2, ""])
            results[i] = "OK: " + out[4]
        except mysql.connector.Error as e:          # SQLSTATE 45000 raised by the procedure
            results[i] = "REJECTED: " + e.msg
        cnx.close()

    threads = [threading.Thread(target=worker, args=(i, o, d)) for i, (o, d) in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def c1_same_order_same_driver(cur, rounds=10):
    """Two dispatchers assign the same order to the same driver at once: exactly one attempt."""
    ok_rounds = 0
    for r in range(rounds):
        oid = new_order(cur, 100 + r)
        res = race([(oid, 3), (oid, 3)])
        cur.execute("SELECT COUNT(*) FROM assignment WHERE order_id = %s AND status = 'In Progress'", (oid,))
        open_attempts = cur.fetchone()[0]
        ok_rounds += (open_attempts == 1 and sum(x.startswith("OK") for x in res) == 1)
        # close the attempt so driver 3 does not reach the 5-order capacity limit
        cur.execute("SELECT assignment_id FROM assignment WHERE order_id = %s AND status = 'In Progress'", (oid,))
        for (asg,) in cur.fetchall():
            cur.callproc("sp_complete_delivery", [asg, "2026-11-17 17:00:00", True, None, ""])
    return ok_rounds == rounds, f"{ok_rounds}/{rounds} rounds ended with exactly one open attempt"


def c2_capacity(cur, driver_id=7):
    """Driver at 4 of 5 open orders receives two orders at once: final load must be 5."""
    cur.execute("SELECT COUNT(*) FROM assignment WHERE driver_id = %s AND status = 'In Progress'", (driver_id,))
    load = cur.fetchone()[0]
    for k in range(4 - load):                       # bring the driver to 4 open orders
        cur.callproc("sp_assign_driver", [new_order(cur, 200 + k), driver_id, "2026-11-17 16:00:00", 2, ""])
    o1, o2 = new_order(cur, 300), new_order(cur, 301)
    res = race([(o1, driver_id), (o2, driver_id)])
    cur.execute("SELECT COUNT(*) FROM assignment WHERE driver_id = %s AND status = 'In Progress'", (driver_id,))
    final_load = cur.fetchone()[0]
    accepted = sum(x.startswith("OK") for x in res)
    return final_load == 5 and accepted == 1, f"final load {final_load} (limit 5); results {res}"


def c3_cod_race(cur):
    """Two COD inserts of 600,000 at once on a 1,000,000 COD order: one must be rejected."""
    oid = new_order(cur, 400, cod=1000000)
    cur.callproc("sp_assign_driver", [oid, 1, "2026-11-17 16:00:00", 2, ""])
    cur.execute("SELECT assignment_id FROM assignment WHERE order_id = %s", (oid,))
    cur.callproc("sp_complete_delivery", [cur.fetchone()[0], "2026-11-17 17:00:00", True, None, ""])
    barrier = threading.Barrier(2)
    outcome = []

    def collect():
        c = connect()
        k = c.cursor()
        barrier.wait()
        try:
            k.execute("INSERT INTO cod_collection (order_id, collection_date, amount_collected, payment_method) "
                      "VALUES (%s, '2026-11-17 17:30:00', 600000, 'Cash')", (oid,))
            outcome.append("accepted")
        except mysql.connector.Error as e:
            outcome.append("rejected: " + e.msg)
        c.close()

    ts = [threading.Thread(target=collect) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    cur.execute("SELECT SUM(amount_collected) FROM cod_collection WHERE order_id = %s", (oid,))
    total = cur.fetchone()[0]
    return total <= 1000000 and outcome.count("accepted") == 1, \
        f"collected {total:,.0f} of 1,000,000; {sorted(outcome)}"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=3306)
    p.add_argument("--user", default="root")
    p.add_argument("--password")
    p.add_argument("--database", default="delivery_logistics")
    a = p.parse_args()
    pwd = a.password if a.password is not None else getpass.getpass(f"MySQL password for {a.user}: ")
    CFG.update(host=a.host, port=a.port, user=a.user, password=pwd, database=a.database)

    cnx = connect()
    cur = cnx.cursor()
    for name, fn in [("C1 same order, same driver, 2 concurrent calls x 10", c1_same_order_same_driver),
                     ("C2 driver at 4/5, 2 concurrent calls", c2_capacity),
                     ("C3 two concurrent COD inserts above the COD amount", c3_cod_race)]:
        ok, detail = fn(cur)
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    cur.execute("SELECT rule_name, violations FROM v_data_integrity_check WHERE violations > 0")
    bad = cur.fetchall()
    print("Integrity check after concurrency tests:", "all rules pass" if not bad else bad)
    cnx.close()


if __name__ == "__main__":
    main()
