"""FleetDesk: a stand-in for a fleet company's own system, with a second application (FinanceHub),
connected to SignalWorx both ways. It sends events in, and SignalWorx's agents call its APIs back.

    DEMO_PASSWORD=... SIGNALWORX_URL=https://... PUBLIC_URL=https://... uvicorn --factory fleetdesk.app:create_app
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import rehearse, setup
from .data import HIRE, Book

log = logging.getLogger("fleetdesk")
PAGE = Path(__file__).with_name("index.html")


class Amount(BaseModel):
    amount: float
    vehicle_class: str


class Reason(BaseModel):
    reason: str = Field(max_length=2000)


class Roadside(BaseModel):
    vehicle_id: str
    location: str = Field(max_length=200)


class Booking(BaseModel):
    vehicle_id: str
    option_id: str
    total: float


class Vehicle(BaseModel):
    vehicle_id: str


class Message(BaseModel):
    vehicle_id: str
    audience: str = Field(max_length=40)
    text: str = Field(max_length=2000)


class Order(BaseModel):
    quote_id: str
    amount: float


def create_app(settings: dict | None = None) -> FastAPI:
    env = settings or os.environ
    password = env["DEMO_PASSWORD"]
    if len(password) < 12 or "{" in password:  # an unfilled template is public knowledge, not a secret
        raise RuntimeError("DEMO_PASSWORD must be a real secret of at least 12 characters")
    platform = env["SIGNALWORX_URL"].rstrip("/")
    public = (env.get("PUBLIC_URL") or f"https://{env['RAILWAY_PUBLIC_DOMAIN']}").rstrip("/")
    tenant = env.get("DEMO_TENANT") or "demo-fleet"
    # One variable to keep: the key SignalWorx signs in to these APIs with is derived from it.
    api_key = hmac.new(password.encode(), b"fleetdesk-connector", hashlib.sha256).hexdigest()
    book = Book()
    link = {"status": "not set up", "source_key": "", "log": []}
    setting_up = threading.Lock()
    app = FastAPI(title="FleetDesk", docs_url=None, redoc_url=None)
    app.state.book, app.state.link = book, link

    def connect(attempts: int = 1):
        if not setting_up.acquire(blocking=False):
            return
        try:
            for number in range(attempts):
                link.update(status="setting up", log=[])
                try:
                    link["source_key"] = setup.run(platform, tenant, password, public, api_key, note)
                    link["status"] = "ready"
                    break
                except (setup.SetupFailed, httpx.HTTPError) as error:
                    log.warning("setup did not finish: %s", error)
                    link.update(status="failed")
                    link["log"].append(str(error))
                if number + 1 < attempts:
                    time.sleep(30)
        finally:
            setting_up.release()

    def note(text: str):
        log.warning("setup: %s", text)  # warnings, so it shows in the host's log without extra configuration
        link["log"].append(text)

    app.state.connect = connect

    def start(attempts: int):
        threading.Thread(target=connect, args=(attempts,), daemon=True).start()

    if env.get("SETUP_ON_START", "1") == "1":
        @app.on_event("startup")
        def on_start():
            start(10)
            if env.get("REHEARSE_ON_START") == "1":
                threading.Thread(target=rehearsal, args=(True,), daemon=True).start()

    practising = threading.Lock()
    link["rehearsal"] = []

    def rehearsal(wait: bool = False):
        for _ in range(120 if wait else 0):
            if link["status"] == "ready":
                break
            time.sleep(5)
        if link["status"] != "ready" or not practising.acquire(blocking=False):
            return

        def say(text: str):
            log.warning("rehearsal: %s", text)
            link["rehearsal"].append(text)

        def send(path: str):
            kind, subject = path.split("/")
            {"quote": submit_quote, "breakdown": breakdown, "repaired": repaired}[kind](subject)

        try:
            link["rehearsal"].clear()
            good = rehearse.run(platform, tenant, password, book, send, say)
            say("all journeys passed" if good else "some journeys did not go as expected")
            reset()
        except Exception as error:  # a rehearsal must say why it stopped
            log.exception("rehearsal stopped")
            link["rehearsal"].append(f"stopped: {error}")
        finally:
            practising.release()

    app.state.rehearsal = rehearsal

    # ---- the applications' APIs, which SignalWorx calls ----

    def system(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization.encode(), f"Bearer {api_key}".encode()):
            raise HTTPException(401, "invalid key")

    def once(key: str, act):
        """A change asked for again with the same key is answered as before and not made twice."""
        with book.lock:
            if key and key in book.seen:
                return book.seen[key]
            reply = act()
            if key:
                book.seen[key] = reply
            return reply

    def quote_of(quote_id: str) -> dict:
        if quote_id not in book.quotes:
            raise HTTPException(404, "no such quote")
        return book.quotes[quote_id]

    def vehicle_of(vehicle_id: str) -> dict:
        if vehicle_id not in book.vehicles:
            raise HTTPException(404, "no such vehicle")
        return book.vehicles[vehicle_id]

    guarded = [Depends(system)]

    @app.get("/api/quotes/{quote_id}", dependencies=guarded)
    def get_quote(quote_id: str):
        quote = quote_of(quote_id)
        return {"quote_id": quote_id, "vehicle_class": vehicle_of(quote["vehicle_id"])["class"], **quote}

    @app.get("/api/vehicles/{vehicle_id}", dependencies=guarded)
    def get_vehicle(vehicle_id: str):
        return {"vehicle_id": vehicle_id, **vehicle_of(vehicle_id)}

    @app.post("/api/quotes/{quote_id}/authorise", dependencies=guarded)
    def authorise(quote_id: str, body: Amount, idempotency_key: str = Header(default="")):
        def act():
            quote = quote_of(quote_id)
            # SignalWorx's rules looked at these two values, so they are checked against our own record.
            if body.amount != quote["amount"] or body.vehicle_class != vehicle_of(quote["vehicle_id"])["class"]:
                raise HTTPException(409, "the amount or vehicle class does not match the quote")
            quote.update(status="authorised", authorisation=f"AUTH-{quote_id}")
            book.note("SignalWorx", f"Authorised {quote_id}: {quote['work']}, {quote['amount']:,.0f}")
            return {"quote_id": quote_id, "status": "authorised", "reference": quote["authorisation"]}

        return once(idempotency_key, act)

    @app.post("/api/quotes/{quote_id}/query", dependencies=guarded)
    def query(quote_id: str, body: Reason, idempotency_key: str = Header(default="")):
        def act():
            quote_of(quote_id).update(status="sent back", reason=body.reason)
            book.note("SignalWorx", f"Sent {quote_id} back to the workshop: {body.reason}")
            return {"quote_id": quote_id, "status": "sent back"}

        return once(idempotency_key, act)

    @app.post("/api/roadside", dependencies=guarded)
    def roadside(body: Roadside, idempotency_key: str = Header(default="")):
        def act():
            vehicle_of(body.vehicle_id)
            book.roadside[body.vehicle_id] = {"booking": f"RS-{body.vehicle_id}", "location": body.location}
            book.note("SignalWorx", f"Roadside help sent to {body.vehicle_id} at {body.location}")
            return book.roadside[body.vehicle_id]

        return once(idempotency_key, act)

    @app.get("/api/hire/options", dependencies=guarded)
    def hire_options(vehicle_id: str = Query()):
        return HIRE[vehicle_of(vehicle_id)["class"]]

    @app.post("/api/hire", dependencies=guarded)
    def book_hire(body: Booking, idempotency_key: str = Header(default="")):
        def act():
            option = HIRE[vehicle_of(body.vehicle_id)["class"]]
            if (body.option_id, body.total) != (option["option_id"], option["total"]):
                raise HTTPException(409, "the option or total does not match what was offered")
            book.hires[body.vehicle_id] = {**option, "status": "booked"}
            book.note("SignalWorx", f"Booked {option['vehicle']} for {body.vehicle_id}, {option['total']:,.0f}")
            return book.hires[body.vehicle_id]

        return once(idempotency_key, act)

    @app.post("/api/hire/end", dependencies=guarded)
    def end_hire(body: Vehicle, idempotency_key: str = Header(default="")):
        def act():
            vehicle_of(body.vehicle_id)
            if body.vehicle_id not in book.hires:
                return {"status": "there was no hire to end"}
            book.hires[body.vehicle_id]["status"] = "ended"
            book.note("SignalWorx", f"Ended the replacement hire for {body.vehicle_id}")
            return {"status": "ended"}

        return once(idempotency_key, act)

    @app.post("/api/messages", dependencies=guarded)
    def message(body: Message, idempotency_key: str = Header(default="")):
        def act():
            vehicle = vehicle_of(body.vehicle_id)
            sent = {"id": f"MSG-{len(book.messages) + 1}", **body.model_dump(), "customer": vehicle["customer"]}
            book.messages.insert(0, sent)
            book.note("SignalWorx", f"Message to the {body.audience} about {body.vehicle_id}")
            return {"message_id": sent["id"]}

        return once(idempotency_key, act)

    @app.post("/finance/purchase-orders", dependencies=guarded)
    def purchase_order(body: Order, idempotency_key: str = Header(default="")):
        def act():
            quote = quote_of(body.quote_id)
            if quote["status"] != "authorised" or body.amount != quote["amount"]:
                raise HTTPException(409, "only authorised work, at its quoted amount, gets a purchase order")
            order = next((o for o in book.purchase_orders if o["quote_id"] == body.quote_id), None)
            if not order:
                order = {"number": f"PO-{5001 + len(book.purchase_orders)}", "quote_id": body.quote_id,
                         "workshop": quote["workshop"], "amount": quote["amount"]}
                book.purchase_orders.insert(0, order)
                book.note("FinanceHub", f"{order['number']} raised for {body.quote_id}")
            return order

        return once(idempotency_key, act)

    @app.post("/finance/invoices", dependencies=guarded)
    def invoice(body: Vehicle, idempotency_key: str = Header(default="")):
        def act():
            vehicle = vehicle_of(body.vehicle_id)
            hire = book.hires.get(body.vehicle_id, {})
            entry = {"number": f"INV-{9001 + len(book.invoices)}", "vehicle_id": body.vehicle_id,
                     "customer": vehicle["customer"], "amount": hire.get("total", 0.0)}
            book.invoices.insert(0, entry)
            book.note("FinanceHub", f"{entry['number']} raised to {entry['customer']}")
            return entry

        return once(idempotency_key, act)

    # ---- the screen the presenter uses ----

    def presenter(authorization: str = Header(default="")):
        scheme, _, value = authorization.partition(" ")
        try:
            given = base64.b64decode(value).decode() if scheme.lower() == "basic" else ""
        except ValueError:
            given = ""
        if not hmac.compare_digest(given.encode(), f"demo:{password}".encode()):
            raise HTTPException(401, "sign in as demo", headers={"WWW-Authenticate": 'Basic realm="FleetDesk"'})

    shown = [Depends(presenter)]

    def publish(type_: str, subject: str, data: dict) -> dict:
        """What a business application does when something happens: tell SignalWorx."""
        if link["status"] != "ready":
            raise HTTPException(409, "FleetDesk is not connected to SignalWorx yet")
        body = {"id": uuid.uuid4().hex, "type": type_, "subject": subject, "data": data}
        try:
            reply = httpx.post(f"{platform}/v1/events", json=body, headers={"x-api-key": link["source_key"]},
                               timeout=30)
        except httpx.HTTPError as error:
            raise HTTPException(502, "SignalWorx could not be reached") from error
        if reply.status_code != 202:
            raise HTTPException(502, f"SignalWorx answered {reply.status_code}: {reply.text[:300]}")
        book.note("FleetDesk", f"Sent {type_} for {subject}")
        return {"sent": body, "accepted": reply.json()}

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse, dependencies=shown)
    def page():
        return PAGE.read_text()

    @app.get("/ui/state", dependencies=shown)
    def state():
        return {**book.state(), "link": {"status": link["status"], "log": link["log"][-6:]},
                "rehearsal": link["rehearsal"],
                "studio": f"{platform}/studio/", "tenant": tenant}

    @app.post("/ui/quotes/{quote_id}", dependencies=shown)
    def submit_quote(quote_id: str):
        quote = quote_of(quote_id)
        out = publish("workshop.quote.submitted", quote_id, {"quote_id": quote_id})
        quote["status"] = "with SignalWorx"
        return out

    @app.post("/ui/breakdown/{vehicle_id}", dependencies=shown)
    def breakdown(vehicle_id: str):
        vehicle_of(vehicle_id)
        return publish("vehicle.fault.reported", vehicle_id, {
            "vehicle_id": vehicle_id, "report": "Engine warning light and loss of power; the vehicle has stopped.",
            "location": "M1 motorway, exit 12"})

    @app.post("/ui/repaired/{vehicle_id}", dependencies=shown)
    def repaired(vehicle_id: str):
        vehicle_of(vehicle_id)
        return publish("workshop.repair.completed", vehicle_id, {"vehicle_id": vehicle_id})

    @app.post("/ui/reset", dependencies=shown)
    def reset():
        book.reset()
        try:
            setup.close_cases(platform, tenant, password)
        except (setup.SetupFailed, httpx.HTTPError) as error:
            log.warning("cases were not closed: %s", error)
        return {"status": "reset"}

    @app.post("/ui/rehearse", dependencies=shown, status_code=202)
    def practise():
        threading.Thread(target=rehearsal, daemon=True).start()
        return {"status": "rehearsing"}

    @app.post("/ui/setup", dependencies=shown, status_code=202)
    def again():
        start(1)
        return {"status": "setting up"}

    return app
