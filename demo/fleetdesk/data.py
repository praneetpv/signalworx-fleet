"""The made-up fleet business: what FleetDesk and FinanceHub hold. Kept in memory; reset at will."""

import copy
import threading
from datetime import UTC, date, datetime, timedelta

VEHICLES = {
    "VH-101": {"registration": "DEMO-101", "class": "light", "model": "Delivery van", "customer": "Harbour Couriers",
               "odometer": 48200, "lease_covers_maintenance": True, "recent_work": []},
    "VH-102": {"registration": "DEMO-102", "class": "light", "model": "Utility", "customer": "Harbour Couriers",
               "odometer": 61900, "lease_covers_maintenance": True,
               "recent_work": [{"work": "battery replacement", "months_ago": 2}]},
    "VH-202": {"registration": "DEMO-202", "class": "light", "model": "Utility", "customer": "Northside Plumbing",
               "odometer": 33100, "lease_covers_maintenance": True, "recent_work": []},
    "VH-103": {"registration": "DEMO-103", "class": "light", "model": "Delivery van", "customer": "Harbour Couriers",
               "odometer": 72400, "lease_covers_maintenance": True, "recent_work": []},
    "VH-303": {"registration": "DEMO-303", "class": "heavy", "model": "Tipper truck", "customer": "Metro Concrete",
               "odometer": 188000, "lease_covers_maintenance": True, "recent_work": []},
    "VH-302": {"registration": "DEMO-302", "class": "heavy", "model": "Prime mover", "customer": "Southern Freight",
               "odometer": 431000, "lease_covers_maintenance": True, "recent_work": []},
    "VH-301": {"registration": "DEMO-301", "class": "heavy", "model": "Rigid truck", "customer": "Southern Freight",
               "odometer": 212500, "lease_covers_maintenance": True, "recent_work": []},
}
QUOTES = {
    "Q-1001": {"vehicle_id": "VH-101", "workshop": "City Auto", "work": "brake pad replacement", "amount": 480.0,
               "notes": "Pads worn to 2 mm."},
    "Q-1002": {"vehicle_id": "VH-102", "workshop": "City Auto", "work": "battery replacement", "amount": 320.0,
               "notes": "Battery will not hold charge."},
    "Q-1003": {"vehicle_id": "VH-301", "workshop": "Freight Diesel", "work": "clutch replacement", "amount": 4200.0,
               "notes": "Fault diagnosis report attached: clutch plate worn through."},
    "Q-1004": {"vehicle_id": "VH-302", "workshop": "Freight Diesel", "work": "gearbox replacement", "amount": 9800.0,
               "notes": "Fault diagnosis report attached: gearbox bearing failure."},
    "Q-1005": {"vehicle_id": "VH-303", "workshop": "Freight Diesel", "work": "clutch replacement", "amount": 4600.0,
               "notes": "Driver reports the clutch slipping under load."},
    "Q-1006": {"vehicle_id": "VH-103", "workshop": "Quick Stop Motors", "work": "brake pad replacement",
               "amount": 1450.0, "notes": "Pads worn."},
}
BAY_NAMES = ("A", "B")
BAYS = len(BAY_NAMES)
# What the made-up parts supplier sells: how many it holds, the price of one and the days to deliver.
PARTS = {
    "gearbox": {"in_stock": 2, "price": 6400.0, "lead_days": 2},
    "clutch": {"in_stock": 5, "price": 1900.0, "lead_days": 1},
    "brake pad": {"in_stock": 40, "price": 180.0, "lead_days": 1},
    "battery": {"in_stock": 12, "price": 210.0, "lead_days": 1},
}
REPAIR_DAYS = 2
HIRE = {
    "light": {"option_id": "HIRE-UTE", "vehicle": "Utility, 3 days", "total": 340.0},
    "heavy": {"option_id": "HIRE-TRUCK", "vehicle": "Rigid truck, 3 days", "total": 1450.0},
}


class Book:
    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self):
        with self.lock:
            self.vehicles = copy.deepcopy(VEHICLES)
            self.quotes = {k: {**v, "odometer": VEHICLES[v["vehicle_id"]]["odometer"],
                               "parts_in_stock": "no" if k == "Q-1004" else "yes",
                               "status": "not submitted", "insurance": "none", "yard": "none"}
                           for k, v in QUOTES.items()}
            # The repair yard. One bay is already taken, so only one more vehicle fits today.
            today = date.today()
            self.bookings: dict[str, dict] = {"Q-0990": {
                "vehicle_id": "VH-202", "status": "in yard", "bay": "A",
                "until": (today + timedelta(days=2)).isoformat()}}
            # The last thing each bay's sensor was made to report. The yard's records are kept apart.
            self.sensors: dict[str, str] = {name: "" for name in BAY_NAMES}
            self.reported: dict[str, str] = {name: "" for name in BAY_NAMES}  # what the gateway told us
            self.stock = {name: item["in_stock"] for name, item in PARTS.items()}
            self.part_orders: list[dict] = []
            self.roadside: dict[str, dict] = {}
            self.hires: dict[str, dict] = {}
            self.messages: list[dict] = []
            self.purchase_orders: list[dict] = []
            self.invoices: list[dict] = []
            self.activity: list[dict] = []
            self.seen: dict[str, dict] = {}  # idempotency key -> the reply already given

    def note(self, who: str, text: str):
        with self.lock:
            self.activity.insert(0, {"at": datetime.now(UTC).isoformat(timespec="seconds"), "who": who, "text": text})
            del self.activity[100:]

    def free_bay(self) -> str:
        with self.lock:
            taken = {v.get("bay") for v in self.bookings.values() if v["status"] in ("booked", "in yard")}
            return next(name for name in BAY_NAMES if name not in taken)

    def yard(self) -> dict:
        with self.lock:
            today = date.today()
            held = {k: v for k, v in self.bookings.items() if v["status"] in ("booked", "in yard")}
            waiting = [{"quote_id": k, **v} for k, v in self.bookings.items() if v["status"] == "waiting"]
            free = BAYS - len(held)
            leaving = sorted(v["until"] for v in held.values())
            if free > len(waiting):
                earliest = today.isoformat()
            elif len(waiting) - free < len(leaving):
                earliest = max(leaving[len(waiting) - free], today.isoformat())
            else:  # every bay that empties is already promised
                last = date.fromisoformat(max([*leaving, today.isoformat()]))
                earliest = (last + timedelta(days=REPAIR_DAYS)).isoformat()
            for place, entry in enumerate(waiting):  # the first day each could now really be taken in
                if place < free:
                    entry["earliest_date"] = today.isoformat()
                elif place - free < len(leaving):
                    entry["earliest_date"] = max(leaving[place - free], today.isoformat())
                else:
                    last = date.fromisoformat(max([*leaving, today.isoformat()]))
                    entry["earliest_date"] = (last + timedelta(days=REPAIR_DAYS)).isoformat()
            # A free bay is not on offer to a newcomer while somebody is waiting for it.
            return {"bays_total": BAYS, "bays_free": free, "available_today": max(free - len(waiting), 0),
                    "earliest_slot": earliest,
                    "wait_days": (date.fromisoformat(earliest) - today).days,
                    "holding_a_bay": [{"quote_id": k, **v} for k, v in held.items()], "waiting": waiting}

    def state(self) -> dict:
        with self.lock:
            return copy.deepcopy({k: getattr(self, k) for k in (
                "vehicles", "quotes", "bookings", "roadside", "hires", "messages",
                "purchase_orders", "invoices", "activity", "sensors",
                "reported", "part_orders")})
