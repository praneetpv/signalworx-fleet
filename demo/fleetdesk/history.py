"""Made-up past repairs, the same every time, for training the yard's repair-time model in the Studio."""

import csv
import io
import random
from datetime import date, timedelta

# work: (vehicle class, usual days a repair holds a bay)
WORK = {"brake pad replacement": ("light", 1), "battery replacement": ("light", 1),
        "clutch replacement": ("heavy", 3), "gearbox replacement": ("heavy", 4)}
WORKSHOPS = {"City Auto": 0, "Freight Diesel": 0, "Quick Stop Motors": 1}


def rows(count: int = 1500) -> list[dict]:
    pick = random.Random(20)  # fixed, so every download is the same file
    found = []
    for number in range(count):
        work = pick.choice(list(WORK))
        vehicle_class, days = WORK[work]
        workshop = pick.choice(list(WORKSHOPS))
        odometer = pick.randrange(10_000, 480_000, 100)
        in_stock = "yes" if pick.random() < 0.7 else "no"
        days += WORKSHOPS[workshop] + (odometer > 250_000) + pick.choice([0, 0, 0, 0, 0.5])
        if in_stock == "no":
            days += 3 if vehicle_class == "heavy" else 1
        found.append({"job_id": f"JOB-{number + 1:05}",
                      "completed_date": (date(2025, 1, 1) + timedelta(days=number * 700 // count)).isoformat(),
                      "vehicle_class": vehicle_class, "work": work, "workshop": workshop, "odometer": odometer,
                      "parts_in_stock": in_stock, "repair_days": round(days + pick.uniform(-0.4, 0.4), 2)})
    return found


def as_csv() -> str:
    out = io.StringIO()
    found = rows()
    writer = csv.DictWriter(out, fieldnames=list(found[0]))
    writer.writeheader()
    writer.writerows(found)
    return out.getvalue()
