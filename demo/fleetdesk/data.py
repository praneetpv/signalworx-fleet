"""The made-up fleet business: what FleetDesk and FinanceHub hold. Kept in memory; reset at will."""

import copy
import threading
from datetime import UTC, datetime

VEHICLES = {
    "VH-101": {"registration": "DEMO-101", "class": "light", "model": "Delivery van", "customer": "Harbour Couriers",
               "odometer": 48200, "lease_covers_maintenance": True, "recent_work": []},
    "VH-102": {"registration": "DEMO-102", "class": "light", "model": "Utility", "customer": "Harbour Couriers",
               "odometer": 61900, "lease_covers_maintenance": True,
               "recent_work": [{"work": "battery replacement", "months_ago": 2}]},
    "VH-202": {"registration": "DEMO-202", "class": "light", "model": "Utility", "customer": "Northside Plumbing",
               "odometer": 33100, "lease_covers_maintenance": True, "recent_work": []},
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
}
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
            self.quotes = {k: {**v, "status": "not submitted"} for k, v in QUOTES.items()}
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

    def state(self) -> dict:
        with self.lock:
            return copy.deepcopy({k: getattr(self, k) for k in (
                "vehicles", "quotes", "roadside", "hires", "messages", "purchase_orders", "invoices", "activity")})
