"""FleetDesk: a stand-in for a fleet company's own system, with a second application (FinanceHub).

It is an ordinary business application. It offers APIs, and it reports events to SignalWorx once
somebody gives it a sender's key. It configures nothing in SignalWorx: that is done in the Studio.

    DEMO_PASSWORD=... SIGNALWORX_URL=https://... PUBLIC_URL=https://... uvicorn --factory fleetdesk.app:create_app
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import threading
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import partshub
from .data import BAY_NAMES, HIRE, REPAIR_DAYS, Book
from .history import as_csv

log = logging.getLogger("fleetdesk")
PAGE = Path(__file__).with_name("index.html")
POLICIES = ("maintenance-policy.md", "repair-approval-policy.md", "insurance-claims-policy.md")


class Reason(BaseModel):
    reason: str = Field(max_length=2000)


class Roadside(BaseModel):
    vehicle_id: str
    location: str = Field(max_length=200)


class Booking(BaseModel):
    vehicle_id: str
    option_id: str


class Claim(BaseModel):
    quote_id: str


class BayBooking(BaseModel):
    quote_id: str
    expected_days: int = Field(REPAIR_DAYS, ge=1, le=30, description="How long the repair should hold the bay")


class Referral(BaseModel):
    quote_id: str
    reason: str = Field(max_length=2000)


class Reservation(BaseModel):
    quote_id: str
    from_date: str = Field(description="The first day the bay is wanted, as YYYY-MM-DD")
    expected_days: int = Field(REPAIR_DAYS, ge=1, le=30, description="How long the repair should hold the bay")


class CustomerMessage(BaseModel):
    vehicle_id: str
    text: str = Field(min_length=1, max_length=2000)


class EventKey(BaseModel):
    key: str = Field(max_length=200)


class Gateway(BaseModel):
    url: str = Field(max_length=500)
    key: str = Field(max_length=200)


class BayReading(BaseModel):
    bay: str
    occupied: bool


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
    # One variable to keep: the key these APIs ask for is derived from it.
    api_key = hmac.new(password.encode(), b"fleetdesk-connector", hashlib.sha256).hexdigest()
    book = Book()
    # The sender's key SignalWorx gave this application. Typed in on screen, or set on the server.
    link = {"key": env.get("SIGNALWORX_EVENT_KEY") or ""}
    # Where the yard's bay sensors send their readings: an IoT gateway's ingest address and key.
    gateway = {"url": env.get("SENSOR_GATEWAY_URL") or "", "key": env.get("SENSOR_GATEWAY_KEY") or ""}
    app = FastAPI(title="FleetDesk", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.book = book
    # The IoT gateway's own key: it can report what the sensors see and nothing else.
    gateway_api_key = hmac.new(password.encode(), b"fleetdesk-gateway", hashlib.sha256).hexdigest()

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

    def emit(type_: str, subject: str, data: dict):
        """Report that something happened. Sent aside, so the call that caused it is answered first."""
        if not link["key"]:
            return
        key = link["key"]
        body = {"id": uuid.uuid4().hex, "type": type_, "subject": subject, "data": data}

        def send():
            try:
                reply = httpx.post(f"{platform}/v1/events", json=body, headers={"x-api-key": key}, timeout=30)
                said = "Sent" if reply.status_code == 202 else f"Could not send ({reply.status_code})"
            except httpx.HTTPError:
                said = "Could not send"
            book.note("FleetDesk", f"{said} {type_} for {subject}")

        threading.Thread(target=send, daemon=True).start()

    def ready_for_the_yard(quote_id: str) -> dict:
        quote = quote_of(quote_id)
        if quote["status"] != "authorised" or quote["insurance"] != "approved":
            raise HTTPException(409, "only authorised work with an approved insurance claim can be booked in")
        return quote

    def insurance_approved(quote_id: str):
        quote = quote_of(quote_id)
        quote.update(insurance="approved", claim_ref=f"CLM-{quote_id}")
        book.note("InsureCo", f"Approved the claim for {quote_id}")
        emit("insurance.claim.approved", quote_id, {"quote_id": quote_id, "claim_ref": quote["claim_ref"]})

    guarded = [Depends(system)]

    @app.get("/api/quotes/{quote_id}", dependencies=guarded, operation_id="get_quote",
             summary="A workshop quote, with the class of the vehicle")
    def get_quote(quote_id: str):
        quote = quote_of(quote_id)
        return {"quote_id": quote_id, "vehicle_class": vehicle_of(quote["vehicle_id"])["class"], **quote}

    @app.get("/api/vehicles/{vehicle_id}", dependencies=guarded, operation_id="get_vehicle",
             summary="A vehicle, its lease and its recent work")
    def get_vehicle(vehicle_id: str):
        return {"vehicle_id": vehicle_id, **vehicle_of(vehicle_id)}

    @app.post("/api/quotes/{quote_id}/authorise", dependencies=guarded, operation_id="authorise_repair",
              summary="Authorise the workshop to do the work")
    def authorise(quote_id: str, idempotency_key: str = Header(default="")):
        def act():
            quote = quote_of(quote_id)
            quote.update(status="authorised", authorisation=f"AUTH-{quote_id}")
            book.note("SignalWorx", f"Authorised {quote_id}: {quote['work']}, {quote['amount']:,.0f}")
            emit("repair.authorised", quote_id, {"quote_id": quote_id})
            if quote["parts_in_stock"] == "no":
                emit("parts.required", quote_id,
                     {"quote_id": quote_id, "vehicle_id": quote["vehicle_id"], "needed_for": quote["work"]})
            return {"quote_id": quote_id, "status": "authorised", "reference": quote["authorisation"]}

        return once(idempotency_key, act)

    @app.post("/api/quotes/{quote_id}/query", dependencies=guarded, operation_id="query_quote",
              summary="Send a quote back to the workshop with a reason")
    def query(quote_id: str, body: Reason, idempotency_key: str = Header(default="")):
        def act():
            quote_of(quote_id).update(status="sent back", reason=body.reason)
            book.note("SignalWorx", f"Sent {quote_id} back to the workshop: {body.reason}")
            return {"quote_id": quote_id, "status": "sent back"}

        return once(idempotency_key, act)

    @app.post("/api/roadside", dependencies=guarded, operation_id="book_roadside", summary="Send roadside help")
    def roadside(body: Roadside, idempotency_key: str = Header(default="")):
        def act():
            vehicle_of(body.vehicle_id)
            book.roadside[body.vehicle_id] = {"booking": f"RS-{body.vehicle_id}", "location": body.location}
            book.note("SignalWorx", f"Roadside help sent to {body.vehicle_id} at {body.location}")
            return book.roadside[body.vehicle_id]

        return once(idempotency_key, act)

    @app.get("/api/hire/options", dependencies=guarded, operation_id="find_hire",
             summary="The replacement vehicle on offer and what it costs")
    def hire_options(vehicle_id: str = Query()):
        return HIRE[vehicle_of(vehicle_id)["class"]]

    @app.post("/api/hire", dependencies=guarded, operation_id="book_hire", summary="Book a replacement vehicle")
    def book_hire(body: Booking, idempotency_key: str = Header(default="")):
        def act():
            option = HIRE[vehicle_of(body.vehicle_id)["class"]]
            if body.option_id != option["option_id"]:
                raise HTTPException(409, "that option is not on offer for this vehicle")
            book.hires[body.vehicle_id] = {**option, "status": "booked"}
            book.note("SignalWorx", f"Booked {option['vehicle']} for {body.vehicle_id}, {option['total']:,.0f}")
            return book.hires[body.vehicle_id]

        return once(idempotency_key, act)

    @app.post("/api/hire/end", dependencies=guarded, operation_id="end_hire",
              summary="End the replacement hire")
    def end_hire(body: Vehicle, idempotency_key: str = Header(default="")):
        def act():
            vehicle_of(body.vehicle_id)
            if body.vehicle_id not in book.hires:
                return {"status": "there was no hire to end"}
            book.hires[body.vehicle_id]["status"] = "ended"
            book.note("SignalWorx", f"Ended the replacement hire for {body.vehicle_id}")
            return {"status": "ended"}

        return once(idempotency_key, act)

    @app.post("/api/messages", dependencies=guarded, operation_id="send_message",
              summary="Send a message to the customer or driver")
    def message(body: Message, idempotency_key: str = Header(default="")):
        def act():
            vehicle = vehicle_of(body.vehicle_id)
            sent = {"id": f"MSG-{len(book.messages) + 1}", **body.model_dump(), "customer": vehicle["customer"]}
            book.messages.insert(0, sent)
            book.note("SignalWorx", f"Message to the {body.audience} about {body.vehicle_id}")
            return {"message_id": sent["id"]}

        return once(idempotency_key, act)

    @app.post("/finance/purchase-orders", dependencies=guarded, operation_id="create_purchase_order",
              summary="Raise a purchase order for authorised work")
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

    @app.post("/finance/invoices", dependencies=guarded, operation_id="raise_invoice",
              summary="Invoice the customer for a finished breakdown")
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

    @app.get("/api/yard", dependencies=guarded, operation_id="get_yard",
             summary="The repair yard: free bays, who holds them, who is waiting and the earliest slot")
    def get_yard():
        return book.yard()

    @app.post("/api/yard/bookings", dependencies=guarded, operation_id="book_bay",
              summary="Book a free bay for a vehicle today")
    def book_bay(body: BayBooking, idempotency_key: str = Header(default="")):
        def act():
            quote = ready_for_the_yard(body.quote_id)
            yard = book.yard()
            held = book.bookings.get(body.quote_id, {}).get("status")
            if held in ("booked", "in yard"):
                return {"quote_id": body.quote_id, "status": held}
            next_in_line = yard["waiting"] and yard["waiting"][0]["quote_id"] == body.quote_id
            if not (yard["bays_free"] >= 1 if next_in_line else yard["available_today"] >= 1):
                raise HTTPException(409, f"no bay is free; the earliest slot is {yard['earliest_slot']}")
            until = (date.today() + timedelta(days=body.expected_days)).isoformat()
            book.bookings[body.quote_id] = {"vehicle_id": quote["vehicle_id"], "status": "booked", "until": until,
                                            "bay": book.free_bay()}
            quote["yard"] = "booked today"
            book.note("Yard", f"Bay booked for {quote['vehicle_id']} ({body.quote_id}), {body.expected_days} days")
            return {"quote_id": body.quote_id, "status": "booked", "vehicle_id": quote["vehicle_id"], "until": until}

        return once(idempotency_key, act)

    @app.post("/api/yard/reservations", dependencies=guarded, operation_id="reserve_slot",
              summary="Reserve a slot when no bay is free, or move a waiting vehicle to a new date")
    def reserve_slot(body: Reservation, idempotency_key: str = Header(default="")):
        def act():
            quote = ready_for_the_yard(body.quote_id)
            yard = book.yard()
            booking = book.bookings.get(body.quote_id)
            if booking and booking["status"] != "waiting":
                return {"quote_id": body.quote_id, **booking}
            if not booking and yard["earliest_slot"] == date.today().isoformat():
                raise HTTPException(409, "a bay is free today: book it instead")
            if not booking and body.from_date < yard["earliest_slot"]:
                raise HTTPException(409, f"the earliest slot is {yard['earliest_slot']}")
            book.bookings[body.quote_id] = {"vehicle_id": quote["vehicle_id"], "status": "waiting",
                                            "from": body.from_date, "expected_days": body.expected_days}
            quote["yard"] = f"waiting, from {body.from_date}"
            book.note("Yard", f"Reserved {body.from_date} for {quote['vehicle_id']} ({body.quote_id})")
            return {"quote_id": body.quote_id, "status": "waiting", "from": body.from_date}

        return once(idempotency_key, act)

    def leave_bay(quote_id: str, booking: dict, said: str):
        """A vehicle's time in its bay is over: record it, and say so if somebody is waiting."""
        booking["status"] = "done"
        if quote_id in book.quotes:
            book.quotes[quote_id]["yard"] = "repaired"
        book.note("Yard", said)
        following = next((k for k, v in book.bookings.items() if v["status"] == "waiting"), None)
        if following:
            emit("yard.bay.freed", following, {"quote_id": following, "freed_by": booking["vehicle_id"]})

    @app.post("/api/yard/bays/{bay}/release", dependencies=guarded, operation_id="release_bay",
              summary="Record that the vehicle in a bay has left it, when the records have not caught up")
    def release_bay(bay: str, idempotency_key: str = Header(default="")):
        def act():
            found = next(((k, v) for k, v in book.bookings.items()
                          if v.get("bay") == bay and v["status"] == "in yard"), None)
            if not found:
                raise HTTPException(409, "the records show no vehicle in that bay")
            quote_id, booking = found
            leave_bay(quote_id, booking, f"{booking['vehicle_id']} has left bay {bay}")
            return {"bay": bay, "status": "released", "vehicle_id": booking["vehicle_id"]}

        return once(idempotency_key, act)

    def from_the_gateway(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization.encode(), f"Bearer {gateway_api_key}".encode()):
            raise HTTPException(401, "invalid key")

    @app.post("/iot/bay-readings", dependencies=[Depends(from_the_gateway)], include_in_schema=False)
    def bay_reading(body: BayReading):
        """The gateway passes on what a bay's sensor saw. A vehicle that was expected has arrived.

        An empty bay changes no record here: a vehicle is only released by the yard staff, or by
        SignalWorx with a person's approval.
        """
        if body.bay not in BAY_NAMES:
            raise HTTPException(404, "no such bay")
        with book.lock:
            book.reported[body.bay] = "vehicle present" if body.occupied else "bay empty"
            expected = next(((k, v) for k, v in book.bookings.items()
                             if v.get("bay") == body.bay and v["status"] == "booked"), None)
            if body.occupied and expected:
                quote_id, booking = expected
                booking["status"] = "in yard"
                book.quotes[quote_id]["yard"] = "in yard"
                book.note("Yard", f"{booking['vehicle_id']} has arrived in bay {body.bay}, seen by its sensor")
        return {"bay": body.bay, "reported": book.reported[body.bay]}

    @app.post("/mcp/partshub", dependencies=guarded, include_in_schema=False)
    def parts_supplier(message: dict):
        reply = partshub.answer(book, message)
        return Response(status_code=202) if reply is None else reply

    def claim_of(quote_id: str) -> dict:
        quote = quote_of(quote_id)
        if quote["insurance"] == "none":
            raise HTTPException(404, "no claim has been filed for that")
        return quote

    @app.get("/insurer/claims/{quote_id}", dependencies=guarded, operation_id="get_claim",
             summary="A claim: its amount, the class of vehicle and where it stands")
    def get_claim(quote_id: str):
        quote = claim_of(quote_id)
        return {"quote_id": quote_id, "amount": quote["amount"], "work": quote["work"], "claim": quote["insurance"],
                "vehicle_class": vehicle_of(quote["vehicle_id"])["class"]}

    @app.post("/insurer/claims", dependencies=guarded, operation_id="submit_claim",
              summary="File a claim for an authorised repair on the vehicle's insurance")
    def submit_claim(body: Claim, idempotency_key: str = Header(default="")):
        def act():
            quote = quote_of(body.quote_id)
            if quote["status"] != "authorised":
                raise HTTPException(409, "only authorised work can be claimed")
            if quote["insurance"] == "none":
                quote["insurance"] = "filed"
                book.note("InsureCo", f"Claim filed for {body.quote_id}")
            return {"quote_id": body.quote_id, "claim": quote["insurance"]}

        return once(idempotency_key, act)

    @app.post("/insurer/claims/{quote_id}/approve", dependencies=guarded, operation_id="approve_claim",
              summary="Approve a filed claim under the claims policy")
    def approve_claim(quote_id: str, idempotency_key: str = Header(default="")):
        def act():
            if claim_of(quote_id)["insurance"] == "filed":
                insurance_approved(quote_id)
            return {"quote_id": quote_id, "claim": quote_of(quote_id)["insurance"]}

        return once(idempotency_key, act)

    @app.post("/insurer/claims/refer", dependencies=guarded, operation_id="refer_claim",
              summary="Refer a filed claim to the insurer's assessor")
    def refer_claim(body: Referral, idempotency_key: str = Header(default="")):
        def act():
            quote = claim_of(body.quote_id)
            if quote["insurance"] == "filed":
                quote["insurance"] = "with assessor"
                book.note("InsureCo", f"{body.quote_id} referred to an assessor: {body.reason}")
            return {"quote_id": body.quote_id, "claim": quote["insurance"]}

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
        if not link["key"]:
            raise HTTPException(409, "give FleetDesk a SignalWorx sender's key first, under Connection")
        body = {"id": uuid.uuid4().hex, "type": type_, "subject": subject, "data": data}
        try:
            reply = httpx.post(f"{platform}/v1/events", json=body, headers={"x-api-key": link["key"]},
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
        return {**book.state(), "yard": book.yard(), "connected": bool(link["key"]),
                "gateway": bool(gateway["url"] and gateway["key"]),
                "studio": f"{platform}/studio/", "address": public}

    # What an administrator needs to connect these applications in the Studio.

    @app.get("/ui/api-key", dependencies=shown, response_class=PlainTextResponse)
    def show_api_key():
        return api_key

    @app.get("/ui/gateway-api-key", dependencies=shown, response_class=PlainTextResponse)
    def show_gateway_api_key():
        return gateway_api_key

    @app.get("/ui/openapi/{system_name}", dependencies=shown)
    def description(system_name: str):
        prefix = {"fleetdesk": "/api/", "financehub": "/finance/", "insureco": "/insurer/"}.get(system_name)
        if not prefix:
            raise HTTPException(404, "no such system")
        return get_openapi(title=system_name, version="1",
                           routes=[r for r in app.routes if getattr(r, "path", "").startswith(prefix)])

    @app.get("/ui/policies/{name}", dependencies=shown, response_class=PlainTextResponse)
    def policy(name: str):
        if name not in POLICIES:
            raise HTTPException(404, "no such document")
        return Path(__file__).with_name(name).read_text(encoding="utf-8")

    @app.get("/ui/repair-history.csv", dependencies=shown, response_class=PlainTextResponse)
    def history():
        return PlainTextResponse(as_csv(), media_type="text/csv")

    @app.post("/ui/event-key", dependencies=shown)
    def event_key(body: EventKey):
        link["key"] = body.key.strip()
        return {"connected": bool(link["key"])}

    @app.post("/ui/sensor-gateway", dependencies=shown)
    def sensor_gateway(body: Gateway):
        url = body.url.strip()
        if url and not url.startswith("https://") and not (platform.startswith("http://") and url.startswith("http://")):
            raise HTTPException(422, "the gateway address must start with https://")
        gateway.update(url=url, key=body.key.strip())
        return {"connected": bool(gateway["url"] and gateway["key"])}

    @app.post("/ui/sensor/{bay}/{reading}", dependencies=shown)
    def sensor(bay: str, reading: str):
        """Stand in for the sensor in a bay: send its reading to the gateway, and nothing else."""
        if bay not in BAY_NAMES or reading not in ("occupied", "empty"):
            raise HTTPException(404, "no such sensor or reading")
        if not (gateway["url"] and gateway["key"]):
            raise HTTPException(409, "give FleetDesk the sensor gateway's address and key first, under Connection")
        body = {"id": uuid.uuid4().hex, "device_id": f"bay-{bay}-sensor", "bay": bay,
                "occupied": reading == "occupied", "taken_at": datetime.now(UTC).isoformat(timespec="seconds")}
        try:
            reply = httpx.post(gateway["url"], json=body, headers={"x-api-key": gateway["key"]}, timeout=30)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise HTTPException(502, "the sensor gateway could not be reached") from error
        if reply.status_code >= 300:
            raise HTTPException(502, f"the sensor gateway answered {reply.status_code}")
        book.sensors[bay] = reading
        book.note(f"Bay {bay} sensor", f"Reported the bay {reading}")
        return {"sent": body}

    @app.post("/ui/quotes/{quote_id}", dependencies=shown)
    def submit_quote(quote_id: str):
        quote = quote_of(quote_id)
        out = publish("workshop.quote.submitted", quote_id, {"quote_id": quote_id})
        quote["status"] = "with SignalWorx"
        return out

    @app.post("/ui/assessor/{quote_id}/{decision}", dependencies=shown)
    def assessor(quote_id: str, decision: str):
        """What a person at the insurer does with a claim above cover."""
        quote = quote_of(quote_id)
        if quote["insurance"] != "with assessor" or decision not in ("approve", "decline"):
            raise HTTPException(409, "there is no claim waiting for that")
        if decision == "approve":
            insurance_approved(quote_id)
        else:
            quote["insurance"] = "declined"
            book.note("InsureCo", f"Declined the claim for {quote_id}")
            emit("insurance.claim.declined", quote_id,
                 {"quote_id": quote_id, "reason": "The assessor found the damage is wear and tear, not covered."})
        return {"claim": quote["insurance"]}

    @app.post("/ui/yard/{quote_id}/arrived", dependencies=shown)
    def arrived(quote_id: str):
        with book.lock:
            booking = book.bookings.get(quote_id)
            if not booking or booking["status"] != "booked":
                raise HTTPException(409, "no vehicle is expected for that")
            booking["status"] = "in yard"
            book.quotes[quote_id]["yard"] = "in yard"
            book.note("Yard", f"{booking['vehicle_id']} has arrived")
        return booking

    @app.post("/ui/yard/{quote_id}/completed", dependencies=shown)
    def completed(quote_id: str):
        with book.lock:
            booking = book.bookings.get(quote_id)
            if not booking or booking["status"] != "in yard":
                raise HTTPException(409, "that vehicle is not in the yard")
            leave_bay(quote_id, booking, f"{booking['vehicle_id']} is repaired; its bay is free")
        return booking

    @app.post("/ui/yard/{quote_id}/delayed", dependencies=shown)
    def delayed(quote_id: str):
        with book.lock:
            booking = book.bookings.get(quote_id)
            if not booking or booking["status"] != "in yard":
                raise HTTPException(409, "that vehicle is not in the yard")
            booking["until"] = (date.fromisoformat(booking["until"]) + timedelta(days=REPAIR_DAYS)).isoformat()
            book.note("Yard", f"{booking['vehicle_id']} needs longer: parts are late, now until {booking['until']}")
        emit("yard.repair.delayed", quote_id, {"quote_id": quote_id, "vehicle_id": booking["vehicle_id"],
                                               "reason": "Parts are late.", "now_until": booking["until"]})
        return booking

    @app.post("/ui/quotes/{quote_id}/report", dependencies=shown)
    def report_attached(quote_id: str):
        """The workshop answers a query by attaching the diagnosis report and quoting again."""
        quote = quote_of(quote_id)
        if quote["status"] != "sent back":
            raise HTTPException(409, "that quote has not been sent back")
        notes = quote["notes"]
        quote["notes"] = f"{notes} Fault diagnosis report attached: clutch plate worn through."
        try:
            out = publish("workshop.quote.submitted", quote_id, {"quote_id": quote_id})
        except HTTPException:
            quote["notes"] = notes
            raise
        quote.update(status="with SignalWorx", reason="")
        return out

    @app.post("/ui/customer-message", dependencies=shown)
    def customer_writes(body: CustomerMessage):
        """A customer or driver writes in, in their own words."""
        vehicle = vehicle_of(body.vehicle_id)
        current = next((k for k, q in book.quotes.items()
                        if q["vehicle_id"] == body.vehicle_id and q["status"] != "not submitted"), "")
        out = publish("customer.message.received", current or body.vehicle_id, {
            "vehicle_id": body.vehicle_id, "quote_id": current, "from": vehicle["customer"], "text": body.text})
        book.note(vehicle["customer"], f"Wrote about {body.vehicle_id}: {body.text}")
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
        return {"status": "reset"}

    return app
