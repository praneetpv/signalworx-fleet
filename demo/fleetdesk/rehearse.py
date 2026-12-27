"""Run the four journeys against the live set-up and say what happened. Use it before a demonstration.

It plays the approver too, and puts everything back afterwards.
"""

from __future__ import annotations

import time

from .setup import Person


def run(url: str, tenant: str, password: str, book, send, log, seconds: float = 240) -> bool:
    """send(path) does what the matching button on the screen does."""
    approver = Person(url, tenant, "demo-approver", password)

    def waiting() -> list[dict]:
        return approver.call("GET", "/v1/inbox")["approvals"]

    old = {r["id"] for r in waiting()}
    passed = True

    def journey(name: str, path: str, done, approvals: bool):
        nonlocal passed
        start, asked = time.time(), []
        send(path)
        while time.time() - start < seconds:
            for run_ in waiting():
                if run_["id"] not in old:
                    old.add(run_["id"])
                    asked.append(run_["agent"])
                    if approvals:
                        approver.call("POST", f"/v1/runs/{run_['id']}/approval", json={"approved": True})
            with book.lock:
                finished = done()
            if finished or (asked and not approvals):
                break
            time.sleep(2)
        good = finished and bool(asked) == approvals
        passed = passed and good
        log(f"{name}: {'passed' if good else 'NOT AS EXPECTED'} in {time.time() - start:.0f}s"
            f"{', approved ' + ', '.join(asked) if asked else ', no approval asked'}")

    book.reset()
    journey("1 routine repair", "quote/Q-1001", lambda: bool(book.purchase_orders), False)
    journey("2 repeat work", "quote/Q-1002", lambda: book.quotes["Q-1002"]["status"] == "sent back", False)
    journey("3 large repair", "quote/Q-1003",
            lambda: any(o["quote_id"] == "Q-1003" for o in book.purchase_orders), True)
    journey("4a breakdown", "breakdown/VH-301",
            lambda: "VH-301" in book.roadside and "VH-301" in book.hires and bool(book.messages), True)
    time.sleep(5)  # let the breakdown's lead agent finish before the case moves on
    journey("4b close out", "repaired/VH-301",
            lambda: bool(book.invoices) and book.hires["VH-301"]["status"] == "ended" and len(book.messages) > 1,
            True)
    log(f"state: quotes {[q['status'] for q in book.quotes.values()]}, orders {len(book.purchase_orders)}, "
        f"roadside {list(book.roadside)}, hires {[h['status'] for h in book.hires.values()]}, "
        f"messages {len(book.messages)}, invoices {len(book.invoices)}")
    return passed
