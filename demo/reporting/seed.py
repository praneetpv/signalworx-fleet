"""Made-up reporting data for the fleet business, for a reporting tool to chart.

Run with REPORTING_ADMIN_URL set to a database that holds nothing else of value.
It creates the tables once and does nothing if they already hold data (--reset rebuilds them).
If REPORTING_READER_PASSWORD is set, it also creates the read-only login "reporting_reader".
"""

import os
import random
import sys
from datetime import date, datetime, time, timedelta

SCHEMA = """
create table customers (customer_id text primary key, customer_name text not null, industry text, city text,
    contract_start date);
create table workshops (workshop_id text primary key, workshop_name text not null, city text, bays int);
create table vehicles (vehicle_id text primary key, registration text, vehicle_class text, model text,
    customer_id text references customers, in_service_date date, odometer int, monthly_lease numeric(10,2));
create table repairs (repair_id text primary key, vehicle_id text references vehicles,
    workshop_id text references workshops, work_type text, reported_date date, approved_date date,
    planned_completion_date date, actual_completion_date date, status text, decided_by text,
    quoted_amount numeric(10,2), invoiced_amount numeric(10,2), labour_cost numeric(10,2),
    parts_cost numeric(10,2), parts_in_stock boolean);
create table spare_part_purchases (purchase_id text primary key, repair_id text references repairs,
    part_name text, supplier text, quantity int, unit_price numeric(10,2), total_amount numeric(10,2),
    ordered_date date, promised_date date, received_date date);
create table deliveries (delivery_id text primary key, vehicle_id text references vehicles,
    customer_id text references customers, planned_at timestamp, actual_at timestamp, delay_minutes int,
    status text, delay_reason text, distance_km numeric(8,1));
create table customer_ratings (rating_id text primary key, customer_id text references customers,
    repair_id text references repairs, rated_date date, rating int, topic text, comment text);
create table breakdowns (breakdown_id text primary key, vehicle_id text references vehicles,
    reported_at timestamp, fault text, roadside_minutes int, replacement_hired boolean,
    hire_cost numeric(10,2), resolved_at timestamp);
create table yard_bay_usage (usage_date date, workshop_id text references workshops, bays int,
    bay_hours_available numeric(8,1), bay_hours_used numeric(8,1), primary key (usage_date, workshop_id));
"""
TABLES = ["customers", "workshops", "vehicles", "repairs", "spare_part_purchases", "deliveries",
          "customer_ratings", "breakdowns", "yard_bay_usage"]

CUSTOMERS = [("C01", "Harbour Couriers", "Parcel delivery"), ("C02", "Northside Plumbing", "Trades"),
             ("C03", "Metro Concrete", "Construction"), ("C04", "Southern Freight", "Road freight"),
             ("C05", "Greenline Foods", "Food distribution"), ("C06", "Coastal Facilities", "Facility services"),
             ("C07", "Summit Electrical", "Trades"), ("C08", "Redgum Landscaping", "Landscaping")]
CITIES = ["Sydney", "Melbourne", "Brisbane", "Perth"]
WORKSHOPS = [("W1", "City Auto", "Sydney", 4), ("W2", "Freight Diesel", "Melbourne", 2),
             ("W3", "Quick Stop Motors", "Brisbane", 3)]
# The seven vehicles the live demo talks about keep the same ids here.
NAMED = [("VH-101", "light", "Delivery van", "C01", 48200), ("VH-102", "light", "Utility", "C01", 61900),
         ("VH-103", "light", "Delivery van", "C01", 72400), ("VH-202", "light", "Utility", "C02", 33100),
         ("VH-301", "heavy", "Rigid truck", "C04", 212500), ("VH-302", "heavy", "Prime mover", "C04", 431000),
         ("VH-303", "heavy", "Tipper truck", "C03", 188000)]
# work: (class, planned days, usual cost, part, part price, supplier)
WORK = {"brake pad replacement": ("light", 1, 480, "brake pad", 180, "PartsHub"),
        "battery replacement": ("light", 1, 320, "battery", 210, "PartsHub"),
        "scheduled service": ("any", 1, 390, "filter kit", 95, "AutoLine Supplies"),
        "tyre replacement": ("any", 1, 760, "tyre set", 520, "Roadgrip"),
        "clutch replacement": ("heavy", 3, 4400, "clutch", 1900, "PartsHub"),
        "gearbox replacement": ("heavy", 4, 9600, "gearbox", 6400, "PartsHub")}
FAULTS = ["flat battery", "overheating", "tyre blowout", "clutch failure", "electrical fault", "brake warning"]
REASONS = ["traffic", "vehicle breakdown", "customer not ready", "loading delay", "weather"]
COMMENTS = {5: "Back on the road quickly.", 4: "Good service, small wait.", 3: "Acceptable, could be faster.",
            2: "Took longer than promised.", 1: "Vehicle was off the road far too long."}


def build(today: date, seed: int = 7) -> dict[str, list[tuple]]:
    pick = random.Random(seed)
    start = today - timedelta(days=540)
    rows: dict[str, list[tuple]] = {name: [] for name in TABLES}
    rows["customers"] = [(cid, name, industry, CITIES[i % 4], start - timedelta(days=pick.randrange(100, 900)))
                         for i, (cid, name, industry) in enumerate(CUSTOMERS)]
    rows["workshops"] = list(WORKSHOPS)
    fleet = list(NAMED)
    for n in range(73):
        heavy = pick.random() < 0.3
        model = pick.choice(["Rigid truck", "Prime mover", "Tipper truck"] if heavy else ["Delivery van", "Utility"])
        fleet.append((f"VH-{400 + n}", "heavy" if heavy else "light", model, pick.choice(CUSTOMERS)[0],
                      pick.randrange(60000, 450000, 100) if heavy else pick.randrange(5000, 160000, 100)))
    for vid, vclass, model, customer, odometer in fleet:
        lease = pick.randrange(2600, 5200, 50) if vclass == "heavy" else pick.randrange(850, 1500, 25)
        rows["vehicles"].append((vid, "DEMO-" + vid[3:], vclass, model, customer,
                                 start - timedelta(days=pick.randrange(30, 1500)), odometer, lease))

    for n in range(2400):
        vid, vclass, _, customer, odometer = pick.choice(fleet)
        names = [w for w, spec in WORK.items() if spec[0] in (vclass, "any")]
        weights = [1 if "gearbox" in w else 2 if "clutch" in w else 5 for w in names]
        work = pick.choices(names, weights)[0]
        _, days, cost, part, price, supplier = WORK[work]
        workshop = pick.choice(["W2", "W1"] if vclass == "heavy" else ["W1", "W3"])
        reported = start + timedelta(days=n * 540 // 2400)
        in_stock = pick.random() < 0.75
        quoted = round(cost * pick.uniform(0.9, 1.15) * (1.3 if workshop == "W3" else 1), 2)
        auto = quoted <= 600
        approved = reported + timedelta(days=0 if auto else pick.choice([0, 1, 1, 2]))
        planned = approved + timedelta(days=days)
        extra = (0 if in_stock else pick.randint(1, 4)) + pick.choices([0, 1, 2], [80, 15, 5])[0]
        extra += 1 if odometer > 250000 and pick.random() < 0.4 else 0
        done = planned + timedelta(days=extra)
        finished = done <= today
        invoiced = round(quoted * pick.choices([1, 1.05, 1.18], [80, 15, 5])[0], 2) if finished else None
        parts = round(min(price, quoted * 0.7), 2)
        rid = f"R-{n + 1:05}"
        rows["repairs"].append((rid, vid, workshop, work, reported, min(approved, today), planned,
                                done if finished else None, "completed" if finished else "in progress",
                                "policy (automatic)" if auto else "approver", quoted, invoiced,
                                round(quoted - parts, 2), parts, in_stock))
        ordered = min(approved, today)
        promised = ordered + timedelta(days=1 if in_stock else 3)
        received = promised + timedelta(days=pick.choices([0, 1, 3], [82, 13, 5])[0])
        qty = 1
        rows["spare_part_purchases"].append((f"PO-{n + 1:05}", rid, part, supplier, qty, price, price * qty,
                                             ordered, promised, received if received <= today else None))
        if finished and pick.random() < 0.45:
            late = (done - planned).days
            rating = max(1, min(5, pick.choices([5, 4, 3], [50, 35, 15])[0] - min(late, 3)))
            rows["customer_ratings"].append((f"RT-{n + 1:05}", customer, rid, min(today, done + timedelta(days=1)),
                                             rating, "repair turnaround", COMMENTS[rating]))

    number = 0
    for offset in range(540):
        day = start + timedelta(days=offset)
        busy = 0.3 if day.weekday() >= 5 else 1.0
        for _ in range(int(pick.randint(26, 40) * busy)):
            number += 1
            vid, _, _, customer, _ = pick.choice(fleet)
            planned = datetime.combine(day, time(7)) + timedelta(minutes=pick.randrange(0, 600, 15))
            late = pick.random() < (0.22 if day.month in (6, 7) else 0.13)
            delay = pick.randint(20, 180) if late else pick.randint(-10, 14)
            rows["deliveries"].append((f"D-{number:06}", vid, customer, planned, planned + timedelta(minutes=delay),
                                       delay, "late" if late else "on time",
                                       pick.choice(REASONS) if late else None, round(pick.uniform(8, 340), 1)))
        for wid, _, _, bays in WORKSHOPS:
            used = min(bays * 9, round(bays * 9 * busy * pick.uniform(0.45, 1.05), 1))
            rows["yard_bay_usage"].append((day, wid, bays, bays * 9, used))

    for n in range(260):
        vid, vclass, *_ = pick.choice(fleet)
        reported = datetime.combine(start + timedelta(days=n * 539 // 260), time(5)) \
            + timedelta(minutes=pick.randrange(0, 900))
        hired = pick.random() < (0.55 if vclass == "heavy" else 0.25)
        cost = (1450 if vclass == "heavy" else 340) if hired else 0
        rows["breakdowns"].append((f"B-{n + 1:04}", vid, reported, pick.choice(FAULTS), pick.randint(25, 140),
                                   hired, cost, reported + timedelta(hours=pick.randint(3, 72))))
    return rows


def main() -> None:
    import psycopg
    from psycopg import sql

    url = os.environ.get("REPORTING_ADMIN_URL")
    if not url:
        sys.exit("Set REPORTING_ADMIN_URL.")
    with psycopg.connect(url) as db, db.cursor() as cur:
        cur.execute("select to_regclass('public.repairs') is not null")
        exists = cur.fetchone()[0]
        if exists and "--reset" in sys.argv:
            cur.execute("drop table if exists " + ", ".join(reversed(TABLES)) + " cascade")
            exists = False
        if exists:
            print("Reporting data is already there; left as it is.")
        else:
            cur.execute(SCHEMA)
            for table, data in build(date.today()).items():
                with cur.copy(sql.SQL("copy {} from stdin").format(sql.Identifier(table))) as copy:
                    for row in data:
                        copy.write_row(row)
                print(f"{table}: {len(data)} rows")
        password = os.environ.get("REPORTING_READER_PASSWORD")
        if password:
            cur.execute("select 1 from pg_roles where rolname = 'reporting_reader'")
            verb = "alter" if cur.fetchone() else "create"
            cur.execute(sql.SQL(verb + " role reporting_reader login password {}").format(sql.Literal(password)))
            cur.execute("grant usage on schema public to reporting_reader")
            cur.execute("grant select on all tables in schema public to reporting_reader")
            print("Read-only login reporting_reader is ready.")


if __name__ == "__main__":
    main()
