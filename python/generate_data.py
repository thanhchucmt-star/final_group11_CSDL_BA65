"""
generate_data.py
Generates synthetic, internally consistent sample data for the
delivery_logistics database and writes it as SQL INSERT statements.

All people, phone numbers, plates and licence numbers are fictitious,
built from random combinations of common Vietnamese name parts
(fixed seed, so the output is reproducible).
Distances and travel times are rough estimates for a demo network.

Usage:  python generate_data.py  ../sql/data_inserts.sql
"""
import random
import sys
import unicodedata
from datetime import datetime, timedelta

SEED = 65
random.seed(SEED)

NOW = datetime(2026, 11, 17, 17, 0, 0)        # data "as of" timestamp
START = datetime(2025, 12, 1, 7, 0, 0)        # first order
N_CUSTOMERS = 25
N_HIST_ORDERS = 150                            # orders older than 3 days
N_RECENT_ORDERS = 16                           # orders in the last 3 days
MAX_ACTIVE_PER_DRIVER = 5

# ----------------------------------------------------------------------
# Network: one central hub (My Dinh) + 10 inner-city areas + 5 provinces
# (area, distance from hub in km, streets, is_province)
# ----------------------------------------------------------------------
AREAS = [
    ("Cầu Giấy",     4,  ["Xuân Thủy", "Trần Duy Hưng", "Hoàng Quốc Việt"], False),
    ("Từ Liêm",      3,  ["Lê Đức Thọ", "Hàm Nghi", "Mỹ Đình"], False),
    ("Đống Đa",      8,  ["Tây Sơn", "Xã Đàn", "Chùa Bộc", "Thái Hà"], False),
    ("Thanh Xuân",   7,  ["Nguyễn Trãi", "Khương Đình", "Vũ Trọng Phụng"], False),
    ("Hà Đông",      9,  ["Quang Trung", "Tô Hiệu", "Nguyễn Văn Lộc"], False),
    ("Hoàn Kiếm",   11,  ["Hàng Bạc", "Hàng Gai", "Lý Thường Kiệt"], False),
    ("Hai Bà Trưng",12,  ["Bạch Mai", "Minh Khai", "Lò Đúc"], False),
    ("Hoàng Mai",   14,  ["Giải Phóng", "Tam Trinh", "Lĩnh Nam"], False),
    ("Tây Hồ",       9,  ["Âu Cơ", "Xuân Diệu", "Lạc Long Quân"], False),
    ("Long Biên",   16,  ["Nguyễn Văn Cừ", "Ngọc Lâm", "Nguyễn Sơn"], False),
    ("Bắc Ninh",    38,  ["Ngô Gia Tự", "Lý Thái Tổ"], True),
    ("Hưng Yên",    60,  ["Nguyễn Văn Linh", "Điện Biên"], True),
    ("Vĩnh Yên (Phú Thọ)", 50, ["Mê Linh", "Kim Ngọc"], True),
    ("Thái Nguyên", 82,  ["Hoàng Văn Thụ", "Lương Ngọc Quyến"], True),
    ("Hải Phòng",  115,  ["Lạch Tray", "Văn Cao"], True),
]
INNER = [a for a in AREAS if not a[3]]


def est_minutes(km, province):
    return int(round(km * 1.5 + 20)) if province else int(round(km * 4 + 10))


ROUTES = []  # (route_id, name, type, km, minutes, area)
for i, (area, km, _s, prov) in enumerate(AREAS, start=1):
    ROUTES.append((i, f"Mỹ Đình Hub - {area}", "Inter-Province" if prov else "Inner City",
                   km, est_minutes(km, prov), area))
ROUTE_BY_AREA = {r[5]: r for r in ROUTES}
AREA_BY_NAME = {a[0]: a for a in AREAS}


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def unaccent(s):
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


_used_phones = set()


def phone():
    while True:
        p = random.choice(["09", "03", "08", "07"]) + "".join(random.choices("0123456789", k=8))
        if p not in _used_phones:
            _used_phones.add(p)
            return p


def address(area_name):
    area = AREA_BY_NAME[area_name]
    street = random.choice(area[2])
    num = random.randint(1, 350)
    if area[3]:
        return f"{num} {street}, {area_name}"
    return f"{num} {street}, {area_name}, Hà Nội"


def sql_val(v):
    if v is None:
        return "NULL"
    if isinstance(v, datetime):
        return f"'{v:%Y-%m-%d %H:%M:%S}'"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def insert(table, cols, rows, batch=50):
    out = []
    for k in range(0, len(rows), batch):
        chunk = rows[k:k + batch]
        vals = ",\n".join("  (" + ", ".join(sql_val(v) for v in r) + ")" for r in chunk)
        out.append(f"INSERT INTO {table} ({', '.join(cols)}) VALUES\n{vals};")
    return "\n".join(out)


def money(x, step=1000):
    return int(round(x / step) * step)


SURNAMES = (["Nguyễn"] * 8 + ["Trần"] * 3 + ["Lê"] * 3 + ["Phạm"] * 2 + ["Hoàng", "Vũ", "Đặng",
            "Bùi", "Đỗ", "Ngô", "Dương", "Phan", "Đinh", "Trịnh", "Lương", "Tạ"])
MIDDLE = {"m": ["Văn", "Đức", "Minh", "Quang", "Hữu", "Thành", "Công", "Tuấn", "Xuân", "Mạnh"],
          "f": ["Thị", "Thu", "Ngọc", "Thanh", "Phương", "Hồng", "Minh", "Khánh", "Mai", "Bảo"]}
GIVEN = {"m": ["Anh", "Hùng", "Dũng", "Tuấn", "Long", "Nam", "Hải", "Sơn", "Thắng", "Phong",
               "Khoa", "Hiếu", "Đạt", "Trung", "Kiên", "Bình", "Quân", "Tùng", "Lâm", "Vinh"],
         "f": ["Lan", "Hương", "Linh", "Trang", "Hà", "Mai", "Thảo", "Ngọc", "Huyền", "Nhung",
               "Yến", "Vân", "Hằng", "Giang", "Châu", "Thủy", "Hoa", "Quỳnh", "Duyên", "Nga"]}


def person_name(sex=None):
    sex = sex or random.choice("mf")
    return f"{random.choice(SURNAMES)} {random.choice(MIDDLE[sex])} {random.choice(GIVEN[sex])}"


# ----------------------------------------------------------------------
# 1. STAFF (10)
# ----------------------------------------------------------------------
staff_roles = (["Manager"] + ["Dispatcher"] * 3 + ["Customer Service"] * 3
               + ["Accountant"] * 2 + ["Warehouse"])
staff = []
for sid, role in enumerate(staff_roles, start=1):
    n = person_name()
    parts = unaccent(n).lower().split()
    email = f"{parts[-1]}.{parts[0]}{sid}@company.example"
    staff.append((sid, n, role, phone(), email))
DISPATCHERS = [s[0] for s in staff if s[2] == "Dispatcher"]
CS_STAFF = [s[0] for s in staff if s[2] == "Customer Service"]

# ----------------------------------------------------------------------
# 2. DRIVERS (12): 8 inner city (motorbike), 4 inter-province (van)
# ----------------------------------------------------------------------
drivers = []
for did in range(1, 13):
    region = "Inner City" if did <= 8 else "Inter-Province"
    if region == "Inner City":
        plate = f"29-{random.choice('BCDEFGHKLMN')}{random.randint(1, 9)} {random.randint(100, 999)}.{random.randint(10, 99)}"
    else:
        plate = f"29H-{random.randint(100, 999)}.{random.randint(10, 99)}"
    lic = "".join(random.choices("0123456789", k=12))
    status = "On Leave" if did == 8 else "Active"
    drivers.append((did, person_name("m" if did != 5 else "f"), phone(), plate, lic, region, status))
INNER_DRIVERS = [d[0] for d in drivers if d[5] == "Inner City"]
PROV_DRIVERS = [d[0] for d in drivers if d[5] == "Inter-Province"]
LEAVE_FROM = datetime(2026, 10, 1)   # driver 8 is on leave since October

# ----------------------------------------------------------------------
# 3. CUSTOMERS (25): 15 shops + 10 individuals, all based in Hanoi
# ----------------------------------------------------------------------
SHOP_TYPES = ["Thời trang", "Mỹ phẩm", "Đồ gia dụng", "Sách", "Phụ kiện điện thoại",
              "Đồ chơi trẻ em", "Thực phẩm sạch", "Giày dép", "Văn phòng phẩm", "Đồ handmade"]
customers = []
cust_area = {}
cust_weight = {}
for cid in range(1, N_CUSTOMERS + 1):
    n = person_name()
    area = random.choice(INNER)[0]
    is_shop = cid <= 15
    biz = f"{random.choice(SHOP_TYPES)} {n.split()[-1]} {random.choice(['Store', 'House', 'Shop', 'Mart'])}" if is_shop else None
    email = f"{unaccent(n).lower().replace(' ', '.')}{random.randint(10, 99)}@example.com" if random.random() < 0.9 else None
    customers.append((cid, n, phone(), email, address(area), biz))
    cust_area[cid] = area
    cust_weight[cid] = 4 if is_shop else 1

# ----------------------------------------------------------------------
# 4. ORDERS
# ----------------------------------------------------------------------
def random_work_time(day):
    return day.replace(hour=random.randint(7, 19), minute=random.randint(0, 59), second=0)


order_times = []
span_days = (NOW - timedelta(days=3) - START).days
for _ in range(N_HIST_ORDERS):
    u = random.random() ** 0.75        # more orders in later months (growth)
    day = START + timedelta(days=int(u * span_days))
    order_times.append(random_work_time(day))
for k in range(N_RECENT_ORDERS):
    lo, hi = (30, 10 * 60) if k < 5 else (10 * 60, 3 * 24 * 60 - 60)   # 5 orders in the last 10 h
    t = NOW - timedelta(minutes=random.randint(lo, hi))
    order_times.append(t.replace(second=0))
order_times.sort()

orders, order_routes, assignments, cod_rows, pay_rows, history = [], [], [], [], [], []
active_load = {d[0]: 0 for d in drivers}

FAIL_NOTES = ["Receiver not reachable by phone", "Receiver not at home",
              "Receiver asked to reschedule", "Wrong address, need confirmation"]


def pick_driver(province, when, require_capacity=False):
    pool = PROV_DRIVERS if province else INNER_DRIVERS
    pool = [d for d in pool if not (d == 8 and when >= LEAVE_FROM)]
    if require_capacity:
        pool = [d for d in pool if active_load[d] < MAX_ACTIVE_PER_DRIVER]
    return random.choice(pool)


cids = list(cust_weight)
weights = [cust_weight[c] for c in cids]

for oid, odate in enumerate(order_times, start=1):
    cid = random.choices(cids, weights)[0]
    p_area = cust_area[cid]
    # destination: 70% inner city, 30% province
    if random.random() < 0.70:
        d_area = random.choice(INNER)[0]
    else:
        d_area = random.choice([a for a in AREAS if a[3]])[0]
    province = AREA_BY_NAME[d_area][3]
    legs = [ROUTE_BY_AREA[p_area]] if p_area == d_area else [ROUTE_BY_AREA[p_area], ROUTE_BY_AREA[d_area]]
    total_km = sum(r[3] for r in legs)
    total_min = sum(r[4] for r in legs)
    fee = money(30000 + 350 * total_km) if province else money(18000 + 900 * total_km)
    cod = money(random.uniform(80_000, 4_500_000), 5000) if random.random() < 0.65 else 0
    for seq, r in enumerate(legs, start=1):
        order_routes.append((oid, r[0], seq))

    age_h = (NOW - odate).total_seconds() / 3600
    status, delivery_date = "Pending", None
    attempts = []          # (driver, assigned, start, end, status, note)

    def attempt(assigned, success, in_progress=False):
        drv = pick_driver(province, assigned, require_capacity=in_progress)
        start = assigned + timedelta(minutes=random.randint(10, 90))
        if in_progress:
            return [drv, assigned, start, None, "In Progress", None]
        if success:
            end = start + timedelta(minutes=int(total_min * random.uniform(0.8, 1.6)) + random.randint(20, 120))
            return [drv, assigned, start, end, "Delivered", None]
        end = start + timedelta(minutes=random.randint(60, 240))
        return [drv, assigned, start, end, "Failed", random.choice(FAIL_NOTES)]

    first_assign = odate + timedelta(minutes=random.randint(30, 360))
    if age_h > 72:                                  # historical orders
        r = random.random()
        if r < 0.03:                                # cancelled before pickup
            status = "Cancelled"
        elif r < 0.06:                              # failed, then cancelled
            attempts.append(attempt(first_assign, False))
            status = "Cancelled"
        else:
            if random.random() < 0.10:              # one failed attempt first
                a = attempt(first_assign, False)
                attempts.append(a)
                first_assign = a[3] + timedelta(hours=random.uniform(12, 30))
            a = attempt(first_assign, True)
            if a[3] > NOW:                          # cannot finish in the future
                a = attempt(first_assign, True, in_progress=True)
                status = "In Transit"
                active_load[a[0]] += 1
            else:
                status, delivery_date = "Delivered", a[3]
            attempts.append(a)
    else:                                           # last 3 days
        if age_h < 12 or first_assign > NOW:
            status = "Pending"
        else:
            done = attempt(first_assign, True)
            if age_h > 30 and random.random() < 0.5 and done[3] <= NOW:
                attempts.append(done)
                status, delivery_date = "Delivered", done[3]
            else:
                a = attempt(first_assign, True, in_progress=True)
                attempts.append(a)
                status = "In Transit"
                active_load[a[0]] += 1

    for a in attempts:
        assignments.append([oid, a[0], random.choice(DISPATCHERS), a[1], a[2], a[3], a[4], a[5]])

    # audit trail consistent with the attempts
    history.append([oid, None, "Pending", odate])
    for a in attempts:
        history.append([oid, "Pending", "In Transit", a[1]])
        if a[4] == "Failed":
            history.append([oid, "In Transit", "Pending", a[3]])
        elif a[4] == "Delivered":
            history.append([oid, "In Transit", "Delivered", a[3]])
    if status == "Cancelled":
        last = attempts[-1][3] if attempts else odate
        history.append([oid, "Pending", "Cancelled", last + timedelta(hours=random.uniform(1, 20))])

    # ---------------- COD collections ----------------
    collected = 0
    if cod > 0 and status == "Delivered":
        t0 = delivery_date
        r = random.random()
        plan = []
        if r < 0.70:
            plan = [(t0, cod, "Cash", "Collected in full at delivery")]
        elif r < 0.80:
            plan = [(t0, cod, "Transfer", "Receiver transferred in full at delivery")]
        elif r < 0.90:
            part = money(cod * random.uniform(0.3, 0.7))
            plan = [(t0, part, "Cash", "Partial cash at delivery"),
                    (t0 + timedelta(days=random.randint(1, 6), hours=random.randint(1, 8)),
                     cod - part, "Transfer", "Remaining balance by transfer")]
        elif r < 0.95:
            part = money(cod * random.uniform(0.3, 0.6))
            plan = [(t0, part, "Cash", "Partial payment, balance pending")]
        else:
            p1, p2 = money(cod * 0.4), money(cod * 0.3)
            plan = [(t0, p1, "Cash", "First installment at delivery"),
                    (t0 + timedelta(days=3, hours=2), p2, "Transfer", "Second installment"),
                    (t0 + timedelta(days=10, hours=4), cod - p1 - p2, "Transfer", "Final installment")]
        for when, amt, method, rem in plan:
            if when <= NOW:
                cod_rows.append([oid, when, amt, method, rem])
                collected += amt
                remit_p = 0.5 if (NOW - when).days < 5 else 0.97     # recent cash may still be with the driver
                if method == "Cash" and random.random() < remit_p:   # driver hands cash over
                    hand = when + timedelta(hours=random.uniform(2, 30))
                    if hand <= NOW:
                        pay_rows.append([oid, hand, amt, "Driver",
                                         random.choices(["Cash", "Transfer"], [0.7, 0.3])[0],
                                         "COD cash handover to accounting"])

    # ---------------- Shipping fee paid by the sender ----------------
    fee_paid = 0
    if status != "Cancelled":
        r = random.random()
        method = random.choices(["Transfer", "E-wallet", "Cash"], [0.5, 0.3, 0.2])[0]
        if age_h > 72:
            if r < 0.85:
                plan = [(odate + timedelta(hours=random.uniform(0, 48)), fee, "Shipping fee")]
            elif r < 0.93:
                half = money(fee / 2)
                plan = [(odate + timedelta(hours=random.uniform(0, 24)), half, "Shipping fee, first part")]
                if random.random() < 0.6:           # some senders still owe the second part
                    plan.append((odate + timedelta(days=random.uniform(2, 10)), fee - half,
                                 "Shipping fee, second part"))
            else:
                plan = []
        else:
            plan = [(odate + timedelta(hours=random.uniform(0, 3)), fee, "Shipping fee")] if r < 0.5 else []
        for when, amt, note in plan:
            if when <= NOW:
                pay_rows.append([oid, when, amt, "Customer", method, note])
                fee_paid += amt

    cod_status = ("Not Required" if cod == 0 else "Uncollected" if collected == 0
                  else "Partially Collected" if collected < cod else "Fully Collected")
    fee_status = "Unpaid" if fee_paid == 0 else "Partially Paid" if fee_paid < fee else "Paid"
    status_changed_at = history[-1][3]          # time of this order's last status change
    orders.append((oid, cid, random.choice(CS_STAFF), customers[cid - 1][4], address(d_area),
                   person_name(), phone(), odate, delivery_date, fee, cod,
                   status, status_changed_at, cod_status, fee_status))

# chronological IDs for event tables
assignments.sort(key=lambda a: a[3])
cod_rows.sort(key=lambda c: c[1])
pay_rows.sort(key=lambda p: p[1])
assignments = [[i] + a for i, a in enumerate(assignments, start=1)]
cod_rows = [[i] + c for i, c in enumerate(cod_rows, start=1)]
pay_rows = [[i] + p for i, p in enumerate(pay_rows, start=1)]
history.sort(key=lambda h: (h[3], h[0]))
history = [[i] + h for i, h in enumerate(history, start=1)]

# ----------------------------------------------------------------------
# output
# ----------------------------------------------------------------------
sql = [
    "-- =====================================================================",
    "-- SAMPLE DATA (synthetic, generated by python/generate_data.py, seed 65)",
    f"-- Data as of {NOW:%Y-%m-%d %H:%M}",
    "-- =====================================================================",
    "USE delivery_logistics;",
    "SET NAMES utf8mb4;",
    "",
    insert("staff", ["staff_id", "full_name", "role", "phone", "email"], staff),
    insert("driver", ["driver_id", "full_name", "phone_number", "vehicle_number",
                      "license_number", "region", "driver_status"], drivers),
    insert("customer", ["customer_id", "full_name", "phone_number", "email", "address",
                        "business_name"], customers),
    insert("route", ["route_id", "route_name", "route_type", "distance_km", "estimated_time_min"],
           [r[:5] for r in ROUTES]),
    insert("delivery_order", ["order_id", "customer_id", "created_by", "pickup_address",
                              "delivery_address", "receiver_name", "receiver_phone",
                              "order_date", "delivery_date", "shipping_fee", "cod_amount",
                              "order_status", "status_changed_at", "cod_status", "fee_status"], orders),
    insert("order_route", ["order_id", "route_id", "sequence_no"], order_routes),
    insert("assignment", ["assignment_id", "order_id", "driver_id", "assigned_by",
                          "assigned_date", "delivery_start_time", "delivery_end_time",
                          "status", "note"], assignments),
    insert("cod_collection", ["collection_id", "order_id", "collection_date",
                              "amount_collected", "payment_method", "remarks"], cod_rows),
    insert("payment", ["payment_id", "order_id", "payment_date", "amount", "payment_type",
                       "payment_method", "notes"], pay_rows),
    insert("order_status_history", ["history_id", "order_id", "old_status", "new_status",
                                    "changed_at"], history),
    "",
]
out = sys.argv[1] if len(sys.argv) > 1 else "data_inserts.sql"
with open(out, "w", encoding="utf-8") as f:
    f.write("\n\n".join(sql))

from collections import Counter
print("staff", len(staff), "drivers", len(drivers), "customers", len(customers),
      "routes", len(ROUTES), "orders", len(orders), "order_routes", len(order_routes),
      "assignments", len(assignments), "cod", len(cod_rows), "payments", len(pay_rows), "history", len(history), file=sys.stderr)
print("order_status", Counter(o[11] for o in orders), file=sys.stderr)
print("cod_status", Counter(o[13] for o in orders), file=sys.stderr)
print("fee_status", Counter(o[14] for o in orders), file=sys.stderr)
print("asg_status", Counter(a[7] for a in assignments), file=sys.stderr)
print("active_load", active_load, file=sys.stderr)
print("orders/month", sorted(Counter(o[7].strftime('%Y-%m') for o in orders).items()), file=sys.stderr)
