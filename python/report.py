"""
report.py - reporting program for the delivery_logistics database.

Connects to MySQL, reads the views and calls the stored procedure
sp_monthly_cod_report, then writes charts (PNG) and data extracts (CSV)
and prints a short management summary.

Usage
    python report.py                         # latest month with COD data
    python report.py --year 2026 --month 10  # a chosen month
    python report.py --user root             # another account (password is prompted)

Connection settings come from command-line options or environment
variables DL_DB_HOST, DL_DB_PORT, DL_DB_USER, DL_DB_PASSWORD, DL_DB_NAME.
The default account is report_app (read-only role dl_analyst,
created by 03_security_roles.sql).

Requires: mysql-connector-python, pandas, matplotlib
"""
import argparse
import getpass
import os
import sys
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import mysql.connector
import pandas as pd

# ----------------------------------------------------------------------
# Chart style: one categorical order (validated for colour-vision
# deficiency), recessive axes and grid, no dual axes.
# ----------------------------------------------------------------------
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK_2, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#fcfcfb"

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    # Times New Roman first; Liberation Serif / TeX Gyre Termes are metric-compatible fallbacks
    "font.family": "serif",
    "font.serif": ["Times New Roman", "Liberation Serif", "TeX Gyre Termes", "Nimbus Roman", "DejaVu Serif"],
    "font.size": 10.5,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_2, "axes.titlecolor": INK,
    "axes.titlesize": 12, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "xtick.color": MUTED, "ytick.color": MUTED,
    "legend.frameon": False, "legend.fontsize": 10,
})

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def parse_args():
    p = argparse.ArgumentParser(description="Delivery & logistics reports from MySQL")
    p.add_argument("--host", default=os.getenv("DL_DB_HOST", "localhost"))
    p.add_argument("--port", type=int, default=int(os.getenv("DL_DB_PORT", "3306")))
    p.add_argument("--user", default=os.getenv("DL_DB_USER", "report_app"))
    p.add_argument("--password", default=os.getenv("DL_DB_PASSWORD"))
    p.add_argument("--database", default=os.getenv("DL_DB_NAME", "delivery_logistics"))
    p.add_argument("--year", type=int, help="year for the monthly COD report")
    p.add_argument("--month", type=int, choices=range(1, 13), help="month for the monthly COD report")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "output"),
                   help="output folder (charts/ and csv/ are created inside)")
    return p.parse_args()


class Db:
    """Thin wrapper: every read returns a pandas DataFrame."""

    def __init__(self, args):
        password = args.password if args.password is not None else getpass.getpass(
            f"MySQL password for {args.user}: ")
        self.cnx = mysql.connector.connect(host=args.host, port=args.port, user=args.user,
                                           password=password, database=args.database,
                                           charset="utf8mb4", collation="utf8mb4_unicode_ci")

    def query(self, sql, params=None):
        cur = self.cnx.cursor(dictionary=True)
        cur.execute(sql, params or ())
        rows = cur.fetchall()
        cur.close()
        return self._typed(pd.DataFrame(rows))

    def call(self, proc, args):
        """Call a procedure; return (result-set DataFrame, OUT parameter values)."""
        cur = self.cnx.cursor()
        out = cur.callproc(proc, args)
        frames = []
        with warnings.catch_warnings():          # stored_results() is deprecated in
            warnings.simplefilter("ignore")      # connector 9.x+ but still the portable call
            results = list(cur.stored_results())
        for res in results:
            cols = [c[0] for c in res.description]
            frames.append(pd.DataFrame(res.fetchall(), columns=cols))
        cur.close()
        df = frames[0] if frames else pd.DataFrame()
        return self._typed(df), out

    @staticmethod
    def _typed(df):
        # DECIMAL columns arrive as decimal.Decimal: convert to float for pandas maths
        for col in df.columns:
            if df[col].dtype == object:
                try:
                    df[col] = pd.to_numeric(df[col])
                except (ValueError, TypeError):
                    pass
            # whole numbers (counts, VND amounts) stay integers in the CSV output
            if pd.api.types.is_float_dtype(df[col]) and df[col].notna().any() \
                    and (df[col].dropna() % 1 == 0).all():
                df[col] = df[col].astype("Int64")
        return df

    def close(self):
        self.cnx.close()


# ----------------------------------------------------------------------
# Charts
# ----------------------------------------------------------------------
def month_labels(df):
    return [f"{MONTHS[m - 1]}\n{y}" if (i == 0 or m == 1) else MONTHS[m - 1]
            for i, (y, m) in enumerate(zip(df["year"], df["month"]))]


def chart_monthly_orders(df, last_partial, path):
    fig, ax = plt.subplots(figsize=(9, 4.2))
    x = range(len(df))
    other = df["total_orders"] - df["delivered_orders"] - df["cancelled_orders"]
    parts = [(df["delivered_orders"], "Delivered", BLUE),
             (other, "Pending / in transit", AQUA),
             (df["cancelled_orders"], "Cancelled", ORANGE)]
    bottom = pd.Series([0] * len(df))
    for values, label, color in parts:
        ax.bar(x, values, bottom=bottom, width=0.62, color=color, label=label,
               edgecolor=SURFACE, linewidth=1.5)
        bottom = bottom + values.values
    for i, total in enumerate(df["total_orders"]):
        ax.text(i, total + 0.4, str(int(total)), ha="center", va="bottom", color=INK_2, fontsize=8.5)
    ax.set_xticks(list(x), month_labels(df))
    ax.set_ylabel("Orders")
    ax.grid(axis="x", visible=False)
    ax.set_title("Orders created per month, by current status")
    if last_partial:
        ax.annotate("month in progress", xy=(len(df) - 1, df["total_orders"].iloc[-1]),
                    xytext=(0, 16), textcoords="offset points", ha="center",
                    color=MUTED, fontsize=8)
    ax.legend(loc="upper left", ncol=3)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def chart_monthly_money(df, path):
    # two panels instead of a dual axis: fee (thousands) and COD (millions) differ ~30x
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 5.6), sharex=True)
    x = list(range(len(df)))
    a1.plot(x, df["total_shipping_fee"] / 1e3, color=BLUE, lw=2, marker="o", ms=5, label="Fee billed")
    a1.plot(x, df["shipping_fee_received"] / 1e3, color=ORANGE, lw=2, marker="o", ms=5, label="Fee received")
    a1.set_ylabel("Thousand VND")
    a1.set_title("Shipping fee: billed (by order month) vs received (by payment month)")
    a1.legend(loc="upper left", ncol=2)
    a1.yaxis.set_major_formatter(mtick.StrMethodFormatter("{x:,.0f}"))
    a1.grid(axis="x", visible=False)
    a1.set_ylim(bottom=0)
    a2.bar(x, df["total_cod_collected"] / 1e6, width=0.62, color=BLUE)
    a2.set_ylabel("Million VND")
    a2.set_title("COD collected from receivers (by collection month)")
    a2.grid(axis="x", visible=False)
    a2.set_xticks(x, month_labels(df))
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def chart_driver_performance(df, path):
    d = df[(df["successful_deliveries"] + df["failed_deliveries"]) > 0].copy()
    d = d.sort_values(["region", "success_rate_pct"], ascending=[False, True])
    fig, ax = plt.subplots(figsize=(9, 5))
    colors = [BLUE if r == "Inner City" else ORANGE for r in d["region"]]
    y = range(len(d))
    ax.barh(y, d["success_rate_pct"], color=colors, height=0.62, edgecolor=SURFACE)
    labels = [f"{n}{'  (on leave)' if s == 'On Leave' else ''}"
              for n, s in zip(d["driver_name"], d["driver_status"])]
    ax.set_yticks(list(y), labels)
    for i, (rate, ok, bad) in enumerate(zip(d["success_rate_pct"], d["successful_deliveries"],
                                            d["failed_deliveries"])):
        ax.text(rate + 0.6, i, f"{rate:.1f}%  ({int(ok)} ok / {int(bad)} failed)",
                va="center", color=INK_2, fontsize=8.5)
    ax.set_xlim(50, 122)
    ax.set_xticks(range(50, 101, 10))
    ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax.grid(axis="y", visible=False)
    ax.set_title("Delivery success rate per driver (closed attempts)")
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=ORANGE)],
              labels=["Inner City fleet", "Inter-Province fleet"], loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def chart_cod_daily(df, year, month, total, path):
    fig, ax = plt.subplots(figsize=(9, 4))
    days = pd.to_datetime(df["collection_day"]).dt.day
    ax.bar(days, df["cash_amount"] / 1e6, width=0.7, color=BLUE, label="Cash", edgecolor=SURFACE)
    ax.bar(days, df["transfer_amount"] / 1e6, width=0.7, bottom=df["cash_amount"] / 1e6,
           color=ORANGE, label="Transfer", edgecolor=SURFACE)
    ax.set_xlim(0.3, 31.7)
    ax.set_xticks(range(1, 32, 2))
    ax.set_xlabel("Day of month")
    ax.set_ylabel("Million VND")
    ax.grid(axis="x", visible=False)
    ax.set_title(f"COD collected per day, {MONTHS[month - 1]} {year}  "
                 f"(total {total / 1e6:,.2f} million VND)")
    ax.legend(loc="upper left", ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def chart_lead_time(df, path):
    fig, ax = plt.subplots(figsize=(9, 3.8))
    groups = [("Inner City", BLUE), ("Inter-Province", ORANGE)]
    data = [df.loc[df["fleet"] == g, "lead_hours"] for g, _ in groups]
    style = dict(widths=0.45, patch_artist=True, showfliers=True,
                 medianprops={"color": INK, "lw": 2},
                 flierprops={"marker": "o", "markersize": 5, "markerfacecolor": MUTED,
                             "markeredgecolor": SURFACE})
    try:                                   # matplotlib >= 3.10
        bp = ax.boxplot(data, orientation="horizontal", **style)
    except TypeError:                      # older matplotlib
        bp = ax.boxplot(data, vert=False, **style)
    for patch, (_, c) in zip(bp["boxes"], groups):
        patch.set_facecolor(c)
        patch.set_alpha(0.85)
        patch.set_edgecolor(SURFACE)
    ax.set_yticks([1, 2], [f"{g}\n(n = {len(d)})" for (g, _), d in zip(groups, data)])
    for i, d in enumerate(data, start=1):
        ax.text(d.median(), i + 0.33, f"median {d.median():.1f} h", ha="center", color=INK_2, fontsize=8.5)
    ax.set_xlabel("Hours from order creation to delivery")
    ax.grid(axis="y", visible=False)
    ax.set_title("Delivery lead time by fleet (delivered orders)")
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


# ----------------------------------------------------------------------
# main
# ----------------------------------------------------------------------
LEAD_TIME_SQL = """
WITH fleet AS (
    SELECT orr.order_id,
           IF(SUM(r.route_type = 'Inter-Province') > 0, 'Inter-Province', 'Inner City') AS fleet
    FROM order_route AS orr JOIN route AS r ON r.route_id = orr.route_id
    GROUP BY orr.order_id),
attempts AS (SELECT order_id, COUNT(*) AS n_attempts FROM assignment GROUP BY order_id)
SELECT o.order_id, f.fleet, a.n_attempts,
       TIMESTAMPDIFF(MINUTE, o.order_date, o.delivery_date) / 60 AS lead_hours
FROM delivery_order AS o
JOIN fleet AS f    ON f.order_id = o.order_id
JOIN attempts AS a ON a.order_id = o.order_id
WHERE o.order_status = 'Delivered'
"""

STAGE_SQL = """
WITH steps AS (
    SELECT order_id, new_status, changed_at,
           LEAD(changed_at) OVER (PARTITION BY order_id ORDER BY changed_at, history_id) AS next_change
    FROM order_status_history)
SELECT new_status AS stage, COUNT(*) AS episodes,
       ROUND(AVG(TIMESTAMPDIFF(MINUTE, changed_at, next_change)) / 60, 2) AS avg_hours
FROM steps WHERE next_change IS NOT NULL GROUP BY new_status
"""


def main():
    args = parse_args()
    out = Path(args.out)
    (out / "charts").mkdir(parents=True, exist_ok=True)
    (out / "csv").mkdir(parents=True, exist_ok=True)

    db = Db(args)
    try:
        monthly = db.query("SELECT * FROM v_monthly_shipping_revenue")
        drivers = db.query("SELECT * FROM v_driver_performance")
        orders = db.query("SELECT * FROM v_order_summary")
        outstanding = db.query("SELECT * FROM v_cod_outstanding ORDER BY remaining_amount DESC")
        integrity = db.query("SELECT * FROM v_data_integrity_check")
        lead = db.query(LEAD_TIME_SQL)
        stages = db.query(STAGE_SQL)
        as_of = db.query("SELECT as_of FROM v_data_as_of")["as_of"].iloc[0]   # same reference date as the views

        if args.year and args.month:
            year, month = args.year, args.month
        else:  # latest month that has COD collections
            last = db.query("SELECT YEAR(MAX(collection_date)) AS y, MONTH(MAX(collection_date)) AS m "
                            "FROM cod_collection").iloc[0]
            year, month = int(last["y"]), int(last["m"])
        daily, out_params = db.call("sp_monthly_cod_report", [year, month, 0])
        cod_total = float(out_params[2] or 0)
    finally:
        db.close()

    # ---- CSV extracts
    for name, df in {"monthly_shipping_revenue": monthly, "driver_performance": drivers,
                     "order_summary": orders, "cod_outstanding": outstanding,
                     "data_integrity_check": integrity, "delivery_lead_time": lead,
                     "time_in_status": stages, f"cod_daily_{year}_{month:02d}": daily}.items():
        df.to_csv(out / "csv" / f"{name}.csv", index=False, encoding="utf-8-sig")

    # ---- charts
    last_partial = pd.Timestamp(as_of).day < 28 if as_of is not None else False
    chart_monthly_orders(monthly, last_partial, out / "charts" / "01_monthly_orders.png")
    chart_monthly_money(monthly, out / "charts" / "02_monthly_revenue_cod.png")
    chart_driver_performance(drivers, out / "charts" / "03_driver_performance.png")
    if not daily.empty:
        chart_cod_daily(daily, year, month, cod_total, out / "charts" / f"04_cod_daily_{year}_{month:02d}.png")
    chart_lead_time(lead, out / "charts" / "05_lead_time_by_fleet.png")

    # ---- console summary
    delivered = int(monthly["delivered_orders"].sum())
    total = int(monthly["total_orders"].sum())
    fadr = 100 * (lead["n_attempts"] == 1).mean()
    cash_on_hand = drivers.loc[drivers["cod_cash_on_hand"] > 0, ["driver_name", "cod_cash_on_hand"]]
    bad_rules = integrity.loc[integrity["violations"] > 0, "rule_name"].tolist()
    line = "-" * 64
    print(line)
    print(f"DELIVERY & LOGISTICS REPORT   data as of {as_of}")
    print(line)
    print(f"Orders: {total} created, {delivered} delivered ({100 * delivered / total:.1f}%)")
    print(f"First-attempt delivery rate: {fadr:.1f}% of delivered orders")
    print(f"Shipping fee billed: {monthly['total_shipping_fee'].sum():,.0f} VND, "
          f"received: {monthly['shipping_fee_received'].sum():,.0f} VND")
    print(f"COD collected (all months): {monthly['total_cod_collected'].sum():,.0f} VND")
    print(f"COD collected in {MONTHS[month - 1]} {year} (sp_monthly_cod_report): {cod_total:,.0f} VND")
    print(f"COD still owed by receivers: {outstanding['remaining_amount'].sum():,.0f} VND "
          f"on {len(outstanding)} delivered orders")
    if not cash_on_hand.empty:
        print("COD cash not yet handed over by drivers:")
        for n, v in cash_on_hand.itertuples(index=False):
            print(f"   {n:<22} {v:>14,.0f} VND")
    for s in stages.itertuples(index=False):
        print(f"Average time in '{s.stage}': {s.avg_hours:.2f} h over {s.episodes} episodes")
    print("Integrity check:", "all 9 rules pass" if not bad_rules else f"VIOLATIONS in {bad_rules}")
    print(f"Charts -> {out / 'charts'}\nCSV    -> {out / 'csv'}")
    return 0 if not bad_rules else 1


if __name__ == "__main__":
    sys.exit(main())
