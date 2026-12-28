"""A repair from quote to repair yard with FleetDesk and SignalWorx as two real servers on this machine.

Everything in SignalWorx is configured here through the same calls the Studio's screens make, with
the values in the run sheet (README.md). FleetDesk configures nothing. The language model is
scripted, so this checks the wiring and the rules, not what a real model decides.
"""

import json
import re
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from cryptography.fernet import Fernet
from fastapi import FastAPI, Header
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from signalworx.api.app import create_app as create_platform
from signalworx.config import Settings
from signalworx.core.platform import ADMIN_ROLES

sys.path.insert(0, str(Path(__file__).parents[1]))
from fleetdesk.app import create_app as create_fleetdesk  # noqa: E402

PASSWORD = "a-long-demo-password"
FEATURES = ("vehicle_class", "work", "workshop", "odometer", "parts_in_stock")
FACTS = [{"fact": name, "operation": "get_quote", "args": {"quote_id": "args.quote_id"}, "field": name}
         for name in ("amount", "vehicle_class")]
LIMIT = "amount <= 1500 and vehicle_class != 'heavy'"


class Script:
    def __init__(self, decide):
        self.decide = decide

    def invoke(self, messages):
        said = " ".join(str(m.content) for m in messages if isinstance(m, HumanMessage))
        results = [_read(m.content) for m in messages if isinstance(m, ToolMessage)]
        name, args = self.decide(said, results)
        return AIMessage("", tool_calls=[{"name": name.replace(".", "__"), "args": args, "id": f"c{len(results)}"}])


def _read(content):
    try:
        return json.loads(content)
    except ValueError:
        return {"text": content}


def _done(**fields):
    return "submit_result", fields


def _quote_checker(said, results):
    quote_id = re.search(r"Q-\d+", said)
    if not quote_id:
        return "submit_result", {"answer": "no quote"}
    quote_id = quote_id.group(0)
    if not results:
        return "fleetdesk.get_quote", {"quote_id": quote_id}
    quote = results[0]["data"]
    # the policy: a warranty battery, a clutch with no diagnosis report, a price far above usual
    queried = (quote_id in ("Q-1002", "Q-1006")
               or (quote_id == "Q-1005" and "report attached" not in quote["notes"]))
    if queried:
        if len(results) == 1:
            return "fleetdesk.query_quote", {"quote_id": quote_id, "reason": "Not payable as quoted"}
        return _done(answer="sent back")
    if len(results) == 1:
        return "fleetdesk.authorise_repair", {"quote_id": quote_id}
    if len(results) == 2 and results[1].get("status") == "success":
        return "finance.create_purchase_order", {"quote_id": quote_id, "amount": quote["amount"]}
    return "submit_result", {"answer": "done"}


COVER = {"light": 2000, "heavy": 6000}  # what the uploaded claims policy says


def _insurance_officer(said, results):
    if not (found := re.search(r"Q-\d+", said)):
        return _done(answer="no quote")
    quote_id = found.group(0)
    if not results:
        return "insureco.submit_claim", {"quote_id": quote_id}
    if len(results) == 1:
        return "insureco.get_claim", {"quote_id": quote_id}
    if len(results) == 2:
        claim = results[1]["data"]
        if claim["amount"] <= COVER[claim["vehicle_class"]]:
            return "insureco.approve_claim", {"quote_id": quote_id}
        return "insureco.refer_claim", {"quote_id": quote_id, "reason": "Above the amount approved without one"}
    return _done(answer="claimed")


def _customer_care(said, results):
    vehicle_id = re.search(r"VH-\d+", said)
    if "insurance.claim.declined" in said:
        quote_id = re.search(r"Q-\d+", said).group(0)
        if not results:
            return "fleetdesk.get_quote", {"quote_id": quote_id}
        if len(results) == 1:
            return "fleetdesk.send_message", {"vehicle_id": results[0]["data"]["vehicle_id"], "audience": "customer",
                                              "text": "The insurer declined the claim."}
        return _done(answer="told")
    if not vehicle_id:
        return _done(answer="no vehicle")
    vehicle_id = vehicle_id.group(0)
    if not results:
        return "fleetdesk.find_hire", {"vehicle_id": vehicle_id}
    if len(results) == 1:
        return "fleetdesk.book_hire", {"vehicle_id": vehicle_id, "option_id": results[0]["data"]["option_id"]}
    if len(results) == 2:
        return "fleetdesk.send_message", {"vehicle_id": vehicle_id, "audience": "customer",
                                          "text": "A replacement is booked."}
    return _done(answer="answered")


def _delay_planner(results):
    if not results:
        return "fleetdesk.get_yard", {}
    waiting = results[0]["data"]["waiting"]
    late = [w for w in waiting if w["from"] < w["earliest_date"]]
    if len(results) == 1 and late:
        return "fleetdesk.reserve_slot", {"quote_id": late[0]["quote_id"], "from_date": late[0]["earliest_date"]}
    if len(results) == 2:
        return "fleetdesk.send_message", {"vehicle_id": results[1]["data"].get("vehicle_id", "VH-302"),
                                          "audience": "customer",
                                          "text": f"Your new date is {results[1]['data']['from']}."}
    return _done(answer="replanned")


def _yard_planner(said, results):
    if "yard.repair.delayed" in said:
        return _delay_planner(results)
    if not (found := re.search(r"Q-\d+", said)):
        return _done(answer="no quote")
    quote_id = found.group(0)
    if not results:
        return "fleetdesk.get_quote", {"quote_id": quote_id}
    quote = results[0]["data"]
    if len(results) == 1:  # ask the model the business trained how long this will take
        return "model.score", {"model": "repair_days", "inputs": {f: str(quote[f]) for f in FEATURES}}
    assert "prediction" in results[1], results[1]
    days = max(1, round(float(results[1]["prediction"] if "prediction" in results[1] else
                              results[1]["data"]["prediction"])))
    if len(results) == 2:
        return "fleetdesk.get_yard", {}
    if len(results) == 3:
        yard = results[2]["data"]
        if "yard.bay.freed" in said or yard["available_today"] >= 1:
            return "fleetdesk.book_bay", {"quote_id": quote_id, "expected_days": days}
        return "fleetdesk.reserve_slot", {"quote_id": quote_id, "from_date": yard["earliest_slot"],
                                          "expected_days": days}
    if len(results) == 4:
        booked = results[3].get("data", {})
        when = f"on {booked['from']}" if booked.get("status") == "waiting" else "today"
        return "fleetdesk.send_message", {"vehicle_id": quote["vehicle_id"], "audience": "customer",
                                          "text": f"Your vehicle goes into the repair yard {when}, about {days} days."}
    return _done(answer="planned")


def _bay_monitor(said, results):
    if not (found := re.search(r"""['"]bay['"]: ['"](\w)['"]""", said)):
        return _done(answer="no bay")
    bay = found.group(1)
    if not results:
        return "fleetdesk.get_yard", {}
    if len(results) == 1 and any(b.get("bay") == bay and b["status"] == "in yard"
                                 for b in results[0]["data"]["holding_a_bay"]):
        return "fleetdesk.release_bay", {"bay": bay}
    return _done(answer="checked")


def _parts_coordinator(said, results):
    if not (found := re.search(r"Q-\d+", said)):
        return _done(answer="no quote")
    quote_id = found.group(0)
    if not results:
        return "partshub.check_stock", {"part": "gearbox"}
    if len(results) == 1:
        assert results[0]["data"]["in_stock"] >= 1, results[0]
        return "partshub.order_part", {"quote_id": quote_id, "part": "gearbox", "quantity": 1}
    return _done(answer="ordered")


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return server


def until(check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if found := check():
            return found
        time.sleep(0.2)
    raise AssertionError("did not happen in time")


class Person:
    def __init__(self, url, name):
        self.http = httpx.Client(base_url=url, timeout=60)
        token = self("POST", "/v1/login", json={"tenant": "acme-fleet", "username": name, "password": PASSWORD})
        self.http.headers["Authorization"] = f"Bearer {token['token']}"

    def __call__(self, method, path, **kw):
        reply = self.http.request(method, path, **kw)
        assert reply.status_code < 300, f"{method} {path}: {reply.status_code} {reply.text}"
        return reply.json() if reply.content else None


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    platform_port, desk_port = _port(), _port()
    platform_url, desk_url = f"http://127.0.0.1:{platform_port}", f"http://127.0.0.1:{desk_port}"
    platform = create_platform(Settings(
        _env_file=None, model_route="stub", db_path=str(folder / "demo.db"), connector_allow_private=True,
        data_keys=Fernet.generate_key().decode(), public_url=platform_url, installed_packs=False))
    service = platform.state.service
    service.gateway.stubs["quote-checker"] = Script(_quote_checker)
    service.gateway.stubs["insurance-officer"] = Script(_insurance_officer)
    service.gateway.stubs["yard-planner"] = Script(_yard_planner)
    service.gateway.stubs["customer-care"] = Script(_customer_care)
    service.gateway.stubs["bay-monitor"] = Script(_bay_monitor)
    service.gateway.stubs["parts-coordinator"] = Script(_parts_coordinator)
    # A new organisation: two people, and nothing configured.
    service.customers.add("acme-fleet", "Acme Fleet", by="test")
    for name, extra in {"builder": ["data-analyst"], "checker": ["publisher", "connector-publisher", "rule-publisher",
                                                   "approver", "model-publisher"]}.items():
        service.auth.add_user("acme-fleet", name, PASSWORD, [*ADMIN_ROLES, *extra])
    desk = create_fleetdesk({"DEMO_PASSWORD": PASSWORD, "SIGNALWORX_URL": platform_url, "PUBLIC_URL": desk_url})
    servers = [_serve(platform, platform_port), _serve(desk, desk_port)]
    screen = httpx.Client(base_url=desk_url, auth=("demo", PASSWORD), timeout=60)
    yield screen, Person(platform_url, "builder"), Person(platform_url, "checker"), desk_url
    for server in servers:
        server.should_exit = True


def rule(builder, checker, when):
    saved = builder("PUT", "/v1/rules/repair-limit", json={
        "tool": "fleetdesk.authorise_repair", "when": when, "level": "act", "approver_role": "approver"})
    checker("POST", "/v1/rules/repair-limit/publish", json={"version": saved["version"]})


def publish_rule(builder, checker, name, tool):
    saved = builder("PUT", f"/v1/rules/{name}",
                    json={"tool": tool, "when": "True", "level": "act", "approver_role": "approver"})
    checker("POST", f"/v1/rules/{name}/publish", json={"version": saved["version"]})


def agent(builder, checker, name, purpose, instructions, tools, **more):
    builder("PUT", f"/v1/studio/agents/{name}", json={
        "name": name, "owner": "fleet-operations", "purpose": purpose, "risk_tier": "medium",
        "instructions": instructions, "tools": tools, "tests": [{"input": "What is your job?"}], **more})
    outcome = builder("POST", f"/v1/studio/agents/{name}/tests")
    assert outcome["passed"], outcome
    builder("POST", f"/v1/studio/agents/{name}/submit")
    checker("POST", f"/v1/studio/agents/{name}/review", json={"approve": True})


SYSTEMS = {
    "fleetdesk": ("fleetdesk", ("get_quote", "authorise_repair", "query_quote", "get_yard", "book_bay",
                                "reserve_slot", "send_message", "get_vehicle", "find_hire",
                                "book_hire", "release_bay")),
    "finance": ("financehub", ("create_purchase_order",)),
    "insureco": ("insureco", ("get_claim", "submit_claim", "approve_claim", "refer_claim")),
}
RULES = {
    "send-backs": "fleetdesk.query_quote", "purchase-orders": "finance.create_purchase_order",
    "insurance-claims": "insureco.submit_claim", "referrals": "insureco.refer_claim",
    "yard-reservations": "fleetdesk.reserve_slot",
    "customer-messages": "fleetdesk.send_message",
}
ROUTES = {"workshop.quote.submitted": "quote-checker", "repair.authorised": "insurance-officer",
          "insurance.claim.approved": "yard-planner", "yard.bay.freed": "yard-planner",
          "yard.repair.delayed": "yard-planner", "insurance.claim.declined": "customer-care",
          "customer.message.received": "customer-care"}


def train_repair_days(screen, builder, checker):
    """Data, Trained models: one person trains on the repair history, another publishes and links it."""
    history = screen.get("/ui/repair-history.csv").content
    dataset = builder("POST", "/v1/datasets", data={"name": "repair-history"},
                      files={"file": ("repair-history.csv", history, "text/csv")})["id"]
    until(lambda: builder("GET", f"/v1/datasets/{dataset}")["versions"][0]["status"] == "ready")
    model = builder("POST", "/v1/models-trained", json={
        "name": "repair_days", "dataset_id": dataset, "target": "repair_days", "split_by": "completed_date"})["id"]
    version = until(lambda: (v := builder("GET", f"/v1/models-trained/{model}/versions/1"))["status"] != "training"
                    and v["status"] != "queued" and v, 180)
    report = version["report"]
    assert report, version.get("error")
    assert report["publishable"], report["not_publishable"]
    assert set(report["features"]) == set(FEATURES), report["features"]
    checker("POST", f"/v1/models-trained/{model}/versions/1/publish", json={"accept_warnings": True})
    checker("POST", f"/v1/models-trained/{model}/use", json={
        "tool": "fleetdesk.book_bay", "name": "repair_days", "source": "fleetdesk.get_quote",
        "lookup_args": {"quote_id": "quote_id"}, "inputs": {f: f for f in FEATURES}})


def configure(screen, builder, checker, desk_url):
    """What the presenter does in the Studio."""
    key = screen.get("/ui/api-key").text
    for name, (system, keep) in SYSTEMS.items():
        document = screen.get(f"/ui/openapi/{system}").text
        found = builder("POST", "/v1/connectors-import", json={"text": document})
        operations = [o for o in found if o["name"] in keep]
        assert len(operations) == len(keep), [o["name"] for o in found]
        for operation in operations:
            if operation["name"] == "authorise_repair":
                operation["facts"] = FACTS
            if operation["name"] == "approve_claim":
                operation["facts"] = [{"fact": f, "operation": "get_claim", "args": {"quote_id": "args.quote_id"},
                                       "field": f} for f in ("amount", "vehicle_class")]
            if operation["name"] == "book_hire":
                operation["facts"] = [{"fact": "total", "operation": "find_hire",
                                       "args": {"vehicle_id": "args.vehicle_id"}, "field": "total"}]
        spec = {"name": name, "base_url": desk_url, "auth": {"type": "bearer"}, "operations": operations}
        saved = builder("PUT", f"/v1/connectors/{name}", json={"spec": spec, "secret": key})
        checker("POST", f"/v1/connectors/{name}/publish", json={"version": saved["version"]})
    for document in ("maintenance-policy.md", "repair-approval-policy.md", "insurance-claims-policy.md"):
        builder("POST", "/v1/documents", data={"collection": "fleet-policy"},
                files={"file": (document, screen.get(f"/ui/policies/{document}").content, "text/markdown")})
    train_repair_days(screen, builder, checker)
    # What the Studio drafts from the two policies, as a person would publish it.
    for name, tool, when in (
            ("claim-approval", "insureco.approve_claim",
             "(vehicle_class == 'light' and amount <= 2000) or (vehicle_class == 'heavy' and amount <= 6000)"),
            ("yard-bookings", "fleetdesk.book_bay", "repair_days <= 5")):
        saved = builder("PUT", f"/v1/rules/{name}",
                        json={"tool": tool, "when": when, "level": "act", "approver_role": "approver"})
        checker("POST", f"/v1/rules/{name}/publish", json={"version": saved["version"]})
    rule(builder, checker, LIMIT)
    saved = builder("PUT", "/v1/rules/replacements", json={
        "tool": "fleetdesk.book_hire", "when": "total <= 500", "level": "act", "approver_role": "approver"})
    checker("POST", "/v1/rules/replacements/publish", json={"version": saved["version"]})
    for name, tool in RULES.items():
        publish_rule(builder, checker, name, tool)
    agent(builder, checker, "quote-checker", "Check a workshop quote and act on it",
          "Get the quote, authorise it, then raise the purchase order.",
          ["fleetdesk.get_quote", "fleetdesk.authorise_repair", "fleetdesk.query_quote",
           "finance.create_purchase_order"], knowledge=["fleet-policy"])
    agent(builder, checker, "insurance-officer", "Claim authorised repairs and decide claims under the policy",
          "File the claim, then approve or refer it as the claims policy says.",
          ["insureco.submit_claim", "insureco.get_claim", "insureco.approve_claim", "insureco.refer_claim"],
          knowledge=["fleet-policy"])
    agent(builder, checker, "yard-planner", "Get an insured repair into the yard",
          "Check the yard, book or reserve, tell the customer.",
          ["fleetdesk.get_yard", "fleetdesk.book_bay", "fleetdesk.reserve_slot", "fleetdesk.get_quote",
           "fleetdesk.send_message", "model.score"])
    agent(builder, checker, "customer-care", "Answer customers and act for them",
          "Answer what was asked, from the records.",
          ["fleetdesk.get_quote", "fleetdesk.get_vehicle", "fleetdesk.get_yard", "fleetdesk.find_hire",
           "fleetdesk.book_hire", "fleetdesk.send_message"], knowledge=["fleet-policy"])
    builder("PUT", "/v1/routes",
            json=[{"type": event, "agent": who, "case": "repair"} for event, who in ROUTES.items()])
    source = builder("POST", "/v1/sources", json={"name": "fleetdesk"})["key"]
    assert screen.post("/ui/event-key", json={"key": source}).status_code == 200


def state(screen):
    return screen.get("/ui/state").json()


def waiting(person):
    return person("GET", "/v1/inbox")["approvals"]


def quote(screen, quote_id):
    return state(screen)["quotes"][quote_id]


def approve(checker, quote_id):
    run = until(lambda: waiting(checker))[0]
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})


def test_from_quote_to_repair_yard(demo):
    screen, builder, checker, desk_url = demo
    assert screen.post("/ui/quotes/Q-1003").status_code == 409  # not connected to anything yet
    configure(screen, builder, checker, desk_url)

    # The truck: a person approves the work, then insurance and the yard follow by themselves.
    assert screen.post("/ui/quotes/Q-1003").status_code == 200
    run = until(lambda: waiting(checker))[0]
    facts = run["pending"]["calls"][0]["facts"]
    assert (facts["amount"], facts["vehicle_class"]) == (4200, "heavy")
    approve(checker, "Q-1003")
    until(lambda: quote(screen, "Q-1003")["yard"] == "booked today")
    assert quote(screen, "Q-1003")["insurance"] == "approved"
    until(lambda: state(screen)["messages"])
    assert state(screen)["yard"]["bays_free"] == 0

    # The next truck: above the insurer's cover, and the yard is now full.
    screen.post("/ui/quotes/Q-1004")
    approve(checker, "Q-1004")
    until(lambda: quote(screen, "Q-1004")["insurance"] == "with assessor")
    assert quote(screen, "Q-1004")["yard"] == "none"
    screen.post("/ui/assessor/Q-1004/approve")
    until(lambda: quote(screen, "Q-1004")["yard"].startswith("waiting"))
    until(lambda: len(state(screen)["messages"]) == 2)

    # The first truck arrives and is repaired; the waiting one is booked with nobody asked.
    assert screen.post("/ui/yard/Q-1003/arrived").status_code == 200
    assert screen.post("/ui/yard/Q-1003/completed").status_code == 200
    # The model expects a gearbox with its part out of stock to hold a bay over 5 days: a person decides.
    run = until(lambda: waiting(checker))[0]
    assert run["pending"]["calls"][0]["facts"]["repair_days"] > 5
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    until(lambda: quote(screen, "Q-1004")["yard"] == "booked today")
    cases = builder("GET", "/v1/cases")
    assert len(cases) == 2, cases  # one for each truck, holding every agent that worked on it

    screen.post("/ui/reset")
    screen.post("/ui/quotes/Q-1002")  # sent back: nothing moves on to insurance or the yard
    until(lambda: quote(screen, "Q-1002")["status"] == "sent back")
    assert quote(screen, "Q-1002")["insurance"] == "none" and waiting(checker) == []

    screen.post("/ui/reset")
    screen.post("/ui/quotes/Q-1001")  # within the limit: nobody is asked from quote to yard
    until(lambda: quote(screen, "Q-1001")["yard"] == "booked today")
    assert waiting(checker) == []

    screen.post("/ui/reset")
    rule(builder, checker, "amount <= 5000")  # the business changes its mind, on screen
    screen.post("/ui/quotes/Q-1003")
    until(lambda: quote(screen, "Q-1003")["yard"] == "booked today")
    assert waiting(checker) == []


def test_what_customers_and_staff_do_next(demo):
    screen, builder, checker, _ = demo  # already configured by the journey above
    screen.post("/ui/reset")

    # No diagnosis report: sent back. The workshop attaches it and the work goes through.
    screen.post("/ui/quotes/Q-1005")
    until(lambda: quote(screen, "Q-1005")["status"] == "sent back")
    assert screen.post("/ui/quotes/Q-1005/report").status_code == 200
    until(lambda: quote(screen, "Q-1005")["yard"] == "booked today")

    # Inside the spending limit and still questioned: the price is far above usual.
    screen.post("/ui/quotes/Q-1006")
    until(lambda: quote(screen, "Q-1006")["status"] == "sent back")

    # The yard is now full, so the next truck waits; then the one inside needs longer.
    screen.post("/ui/quotes/Q-1004")
    until(lambda: quote(screen, "Q-1004")["insurance"] == "with assessor" or waiting(checker))
    for run in waiting(checker):
        checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    until(lambda: quote(screen, "Q-1004")["insurance"] == "with assessor")
    screen.post("/ui/assessor/Q-1004/approve")
    until(lambda: quote(screen, "Q-1004")["yard"].startswith("waiting"))
    before = quote(screen, "Q-1004")["yard"]
    for name in ("Q-0990", "Q-1005"):
        if name == "Q-1005":
            assert screen.post("/ui/yard/Q-1005/arrived").status_code == 200
        assert screen.post(f"/ui/yard/{name}/delayed").status_code == 200
        time.sleep(1)
    until(lambda: quote(screen, "Q-1004")["yard"] != before)

    # A replacement: a small one is booked alone, a truck waits for a person.
    screen.post("/ui/customer-message", json={"vehicle_id": "VH-103", "text": "I cannot work without the van."})
    until(lambda: state(screen)["hires"].get("VH-103"))
    screen.post("/ui/customer-message", json={"vehicle_id": "VH-303", "text": "I cannot work without the truck."})
    run = until(lambda: waiting(checker))[0]
    assert run["pending"]["calls"][0]["facts"]["total"] == 1450
    assert "VH-303" not in state(screen)["hires"]
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    until(lambda: state(screen)["hires"].get("VH-303"))


def test_a_declined_claim_stops_at_the_customer(demo):
    screen, builder, checker, _ = demo
    screen.post("/ui/reset")
    screen.post("/ui/quotes/Q-1004")
    approve(checker, "Q-1004")
    until(lambda: quote(screen, "Q-1004")["insurance"] == "with assessor")
    screen.post("/ui/assessor/Q-1004/decline")
    until(lambda: state(screen)["messages"])
    assert quote(screen, "Q-1004")["yard"] == "none"


def test_changed_training_data_changes_the_prediction(demo):
    """The customer edits the history file, loads it as a new version, trains and publishes again."""
    screen, builder, checker, _ = demo
    history = screen.get("/ui/repair-history.csv").text.splitlines()
    slower = [history[0]] + [f"{row.rsplit(',', 1)[0]},{float(row.rsplit(',', 1)[1]) * 2:.2f}" for row in history[1:]]
    model = builder("GET", "/v1/models-trained")[0]
    facts = {"vehicle_class": "heavy", "work": "clutch replacement", "workshop": "Freight Diesel",
             "odometer": "212500", "parts_in_stock": "yes"}

    def predict(number):
        path = f"/v1/models-trained/{model['id']}/versions/{number}/predict"
        return float(builder("POST", path, json={"inputs": facts})["prediction"])

    before = predict(1)
    dataset = model["dataset_id"]
    builder("POST", f"/v1/datasets/{dataset}/versions",
            files={"file": ("repair-history.csv", "\n".join(slower).encode(), "text/csv")})
    until(lambda: builder("GET", f"/v1/datasets/{dataset}")["versions"][0]["status"] == "ready")
    builder("POST", f"/v1/models-trained/{model['id']}/train",
            json={"target": "repair_days", "split_by": "completed_date"})
    until(lambda: builder("GET", f"/v1/models-trained/{model['id']}/versions/2")["status"] != "training", 180)
    checker("POST", f"/v1/models-trained/{model['id']}/versions/2/publish", json={"accept_warnings": True})
    assert predict(2) > before * 1.7

    # The same booking that needed nobody now waits for a person, on the new model alone.
    screen.post("/ui/reset")
    screen.post("/ui/quotes/Q-1003")
    until(lambda: quote(screen, "Q-1003")["yard"] != "none" or waiting(checker))
    run = until(lambda: waiting(checker))[0]
    assert run["pending"]["calls"][0]["facts"]["repair_days"] > 5


def _gateway(platform_url, key):
    """Stands in for the IoT gateway: takes a sensor's reading and passes it on as an event."""
    app = FastAPI()

    @app.post("/ingest/sensors", status_code=202)
    def ingest(reading: dict, x_api_key: str = Header()):
        assert x_api_key == "sensor-key"
        httpx.post(f"{platform_url}/v1/events", headers={"x-api-key": key}, timeout=30, json={
            "id": reading["id"], "type": "yard.bay.reading", "subject": reading["bay"],
            "time": reading["taken_at"],
            "data": {"bay": reading["bay"], "occupied": reading["occupied"]}}).raise_for_status()
        return {}

    return app


def pending(checker, agent_name):
    return [r for r in waiting(checker) if r["agent"] == agent_name]


def test_a_bay_sensor_disagrees_with_the_records(demo):
    screen, builder, checker, _ = demo
    screen.post("/ui/reset")
    platform_url = str(builder.http.base_url).rstrip("/")
    key = builder("POST", "/v1/sources", json={"name": "bay-sensors"})["key"]
    port = _port()
    server = _serve(_gateway(platform_url, key), port)
    assert screen.post("/ui/sensor/A/empty").status_code == 409  # nothing to send it to yet
    assert screen.post("/ui/sensor-gateway", json={"url": f"http://127.0.0.1:{port}/ingest/sensors",
                                                   "key": "sensor-key"}).status_code == 200

    agent(builder, checker, "bay-monitor", "Check a bay sensor against the yard's records",
          "If a sensor says a bay is empty and the records show a vehicle in it, release the bay.",
          ["fleetdesk.get_yard", "fleetdesk.release_bay"])
    builder("PUT", "/v1/routes", json=[*({"type": e, "agent": a, "case": "repair"} for e, a in ROUTES.items()),
                                       {"type": "yard.bay.reading", "agent": "bay-monitor",
                                        "when": "occupied == False", "state_key": "bay"}])

    screen.post("/ui/sensor/A/occupied")
    screen.post("/ui/sensor/A/empty")
    run = until(lambda: pending(checker, "bay-monitor"))[0]
    assert run["pending"]["calls"][0]["tool"] == "fleetdesk.release_bay"
    assert len(pending(checker, "bay-monitor")) == 1, "a sensor reporting a vehicle wakes nobody"
    assert state(screen)["yard"]["bays_free"] == 1, "nothing may change before a person approves"
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    until(lambda: state(screen)["yard"]["bays_free"] == 2)
    server.should_exit = True


def test_a_booked_vehicle_seen_by_its_bay_sensor_has_arrived(demo):
    screen, *_ = demo
    screen.post("/ui/reset")
    desk, key = str(screen.base_url).rstrip("/"), screen.get("/ui/gateway-api-key").text

    def seen(bay, occupied, with_key=key):
        return httpx.post(f"{desk}/iot/bay-readings", json={"bay": bay, "occupied": occupied},
                          headers={"Authorization": f"Bearer {with_key}"})

    # The yard's records expect a vehicle in bay B.
    api = {"Authorization": f"Bearer {screen.get('/ui/api-key').text}"}
    httpx.post(f"{desk}/api/quotes/Q-1001/authorise", headers=api).raise_for_status()
    httpx.post(f"{desk}/insurer/claims", json={"quote_id": "Q-1001"}, headers=api).raise_for_status()
    httpx.post(f"{desk}/insurer/claims/Q-1001/approve", headers=api).raise_for_status()
    httpx.post(f"{desk}/api/yard/bookings", json={"quote_id": "Q-1001"}, headers=api).raise_for_status()

    assert seen("B", True, "wrong").status_code == 401
    assert seen("B", True, screen.get("/ui/api-key").text).status_code == 401  # each key has one use
    assert httpx.get(f"{desk}/api/yard", headers={"Authorization": f"Bearer {key}"}).status_code == 401
    assert seen("B", False).status_code == 200
    assert quote(screen, "Q-1001")["yard"] == "booked today", "an empty bay changes no record"
    assert seen("B", True).status_code == 200
    assert quote(screen, "Q-1001")["yard"] == "in yard"
    assert state(screen)["reported"]["B"] == "vehicle present"
    assert seen("B", True).status_code == 200  # the same reading again does no harm


def test_a_missing_part_is_ordered_over_mcp(demo):
    screen, builder, checker, desk_url = demo
    screen.post("/ui/reset")
    spec = {"name": "partshub", "kind": "mcp", "base_url": f"{desk_url}/mcp/partshub",
            "auth": {"type": "bearer"}, "operations": []}
    builder("PUT", "/v1/connectors/partshub", json={"spec": spec, "secret": screen.get("/ui/api-key").text})
    offered = builder("POST", "/v1/connectors/partshub/discover")
    assert [(o["name"], o["read_only"]) for o in offered] == [("check_stock", True), ("order_part", False)]
    saved = builder("PUT", "/v1/connectors/partshub", json={"spec": {**spec, "operations": offered}})
    checker("POST", "/v1/connectors/partshub/publish", json={"version": saved["version"]})
    agent(builder, checker, "parts-coordinator", "Get a part a repair needs",
          "Check the supplier has it, then order it.", ["partshub.check_stock", "partshub.order_part"])
    builder("PUT", "/v1/routes", json=[{"type": "parts.required", "agent": "parts-coordinator"}])

    screen.post("/ui/quotes/Q-1004")
    # Authorising the work is what reports that a part is needed. No route judges the quote here.
    key = screen.get("/ui/api-key").text
    httpx.post(f"{desk_url}/api/quotes/Q-1004/authorise", headers={"Authorization": f"Bearer {key}"}
               ).raise_for_status()
    run = until(lambda: pending(checker, "parts-coordinator"))[0]
    assert run["pending"]["calls"][0]["tool"] == "partshub.order_part"
    assert not state(screen)["part_orders"]
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    order = until(lambda: state(screen)["part_orders"])[0]
    assert (order["quote_id"], order["part"], order["total"]) == ("Q-1004", "gearbox", 6400.0)


def test_the_screen_and_the_apis_need_their_own_keys(demo):
    screen, *_ = demo
    base = str(screen.base_url)
    for path in ("/ui/state", "/ui/api-key", "/ui/openapi/fleetdesk", "/ui/policies/maintenance-policy.md",
                 "/ui/repair-history.csv"):
        assert httpx.get(f"{base}{path}").status_code == 401
    assert httpx.get(f"{base}/api/quotes/Q-1001", auth=("demo", PASSWORD)).status_code == 401
    assert httpx.post(f"{base}/mcp/partshub", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                      ).status_code == 401
    assert httpx.post(f"{base}/ui/sensor/A/empty").status_code == 401
