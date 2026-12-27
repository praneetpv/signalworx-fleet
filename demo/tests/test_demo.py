"""The four demo journeys end to end: FleetDesk and SignalWorx as two real servers on this machine.

The language model is scripted, so this checks the wiring (connections, rules, approvals, events,
the second application) and not what a real model decides.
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
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from signalworx.api.app import create_app as create_platform
from signalworx.config import Settings

sys.path.insert(0, str(Path(__file__).parents[1]))
from fleetdesk.app import create_app as create_fleetdesk  # noqa: E402

PASSWORD = "a-long-demo-password"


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


def _found(pattern, said, otherwise=""):
    match = re.search(pattern, said)
    return match.group(0) if match else otherwise


def _quote_checker(said, results):
    quote_id = _found(r"Q-\d+", said)
    if not quote_id:
        return _done(recommendation="query", authorised="no", reason="no quote")
    if not results:
        return "fleetdesk.get_quote", {"quote_id": quote_id}
    quote = results[0]["data"]
    if len(results) == 1:
        return "fleetdesk.get_vehicle", {"vehicle_id": quote["vehicle_id"]}
    if len(results) == 2:
        return "knowledge.search", {"query": quote["work"]}
    if len(results) == 3:
        if results[1]["data"]["recent_work"]:
            return "fleetdesk.query_quote", {"quote_id": quote_id, "reason": "battery under warranty"}
        return "fleetdesk.authorise_repair", {"quote_id": quote_id, "amount": quote["amount"],
                                              "vehicle_class": quote["vehicle_class"]}
    if results[-1].get("status") == "success" and results[1]["data"]["recent_work"] == []:
        if len(results) == 4:
            return "finance.create_purchase_order", {"quote_id": quote_id, "amount": quote["amount"]}
        return _done(recommendation="approve", authorised="yes", reason="covered")
    return _done(recommendation="query", authorised="no", reason="sent back")


def _lead(said, results):
    vehicle = _found(r"VH-\d+", said, "unknown")
    asks = [("triage", {"vehicle_id": vehicle, "report": "stopped", "location": "M1 exit 12"}),
            ("replacement", {"vehicle_id": vehicle, "needed_from": "today", "location": "M1 exit 12"}),
            ("communications", {"vehicle_id": vehicle, "audience": "customer", "facts": "help is coming"})]
    if len(results) < len(asks):
        agent, request = asks[len(results)]
        return "agent.ask", {"agent": agent, "request": request}
    return _done(summary="handled")


def _one(tool, args, outputs=None):
    def decide(said, results):
        vehicle = _found(r"VH-\d+", said)
        if vehicle and not results:
            return tool, args(vehicle)
        return _done(**(outputs or {"summary": "done"}))

    return Script(decide)


def _replacement(said, results):
    vehicle = _found(r"VH-\d+", said)
    if not vehicle:
        return _done(summary="ready")
    if "End the replacement hire" in said:
        return ("fleetdesk.end_hire", {"vehicle_id": vehicle}) if not results else _done(summary="ended")
    if not results:
        return "fleetdesk.find_hire", {"vehicle_id": vehicle}
    if len(results) == 1:
        option = results[0]["data"]
        return "fleetdesk.book_hire", {"vehicle_id": vehicle, "option_id": option["option_id"],
                                       "total": option["total"]}
    return _done(summary="booked")


STUBS = {
    "quote-checker": Script(_quote_checker),
    "breakdown-lead": Script(_lead),
    "triage": _one("fleetdesk.book_roadside", lambda v: {"vehicle_id": v, "location": "M1 exit 12"},
                   {"danger": "no", "can_move": "no", "action": "help sent"}),
    "replacement": Script(_replacement),
    "communications": _one("fleetdesk.send_message",
                           lambda v: {"vehicle_id": v, "audience": "customer", "text": "An update."}),
    "billing": _one("finance.raise_invoice", lambda v: {"vehicle_id": v}),
}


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


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    platform_port, desk_port = _port(), _port()
    platform_url, desk_url = f"http://127.0.0.1:{platform_port}", f"http://127.0.0.1:{desk_port}"
    platform = create_platform(Settings(
        _env_file=None, model_route="stub", db_path=str(folder / "demo.db"), connector_allow_private=True,
        data_keys=Fernet.generate_key().decode(), public_url=platform_url, installed_packs=False))
    service = platform.state.service
    service.gateway.stubs.update(STUBS)
    service.customers.add("demo-fleet", "Demo Fleet", by="test")
    for name, roles in {
        "demo-admin": ["tenant-admin", "connector-admin", "author", "rule-owner", "customer-admin", "user"],
        "demo-publisher": ["publisher", "connector-publisher", "rule-publisher"],
        "demo-approver": ["fleet-approver", "user"],
    }.items():
        service.auth.add_user("demo-fleet", name, PASSWORD, roles)
    desk = create_fleetdesk({"DEMO_PASSWORD": PASSWORD, "SIGNALWORX_URL": platform_url,
                             "PUBLIC_URL": desk_url, "SETUP_ON_START": "0"})
    servers = [_serve(platform, platform_port), _serve(desk, desk_port)]
    desk.state.connect()
    assert desk.state.link["status"] == "ready", desk.state.link["log"]
    screen = httpx.Client(base_url=desk_url, auth=("demo", PASSWORD), timeout=60)
    approver = httpx.Client(base_url=platform_url, timeout=60)
    token = approver.post("/v1/login", json={"tenant": "demo-fleet", "username": "demo-approver",
                                              "password": PASSWORD}).json()["token"]
    approver.headers["Authorization"] = f"Bearer {token}"
    yield screen, approver, desk, platform
    for server in servers:
        server.should_exit = True


def until(check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if found := check():
            return found
        time.sleep(0.2)
    raise AssertionError("did not happen in time")


def approvals(approver):
    return approver.get("/v1/inbox").json()["approvals"]


def approve(approver, agent):
    run = until(lambda: next((r for r in approvals(approver) if r["agent"] == agent), None))
    reply = approver.post(f"/v1/runs/{run['id']}/approval", json={"approved": True})
    assert reply.status_code == 200, reply.text


def state(screen):
    return screen.get("/ui/state").json()


def test_a_routine_repair_needs_no_person(demo):
    screen, approver, *_ = demo
    assert screen.post("/ui/quotes/Q-1001").status_code == 200
    order = until(lambda: state(screen)["purchase_orders"])[0]
    assert (order["quote_id"], state(screen)["quotes"]["Q-1001"]["status"]) == ("Q-1001", "authorised")
    assert approvals(approver) == []


def test_repeat_work_is_sent_back(demo):
    screen, *_ = demo
    screen.post("/ui/quotes/Q-1002")
    until(lambda: state(screen)["quotes"]["Q-1002"]["status"] == "sent back")


def test_a_large_repair_waits_for_a_person(demo):
    screen, approver, *_ = demo
    screen.post("/ui/quotes/Q-1003")
    until(lambda: approvals(approver))
    assert state(screen)["quotes"]["Q-1003"]["status"] == "with SignalWorx"
    approve(approver, "quote-checker")
    until(lambda: any(o["quote_id"] == "Q-1003" for o in state(screen)["purchase_orders"]))


def test_a_breakdown_runs_to_an_invoice(demo):
    screen, approver, *_ = demo
    screen.post("/ui/breakdown/VH-301")
    approve(approver, "replacement")  # a truck hire is above the limit
    until(lambda: state(screen)["messages"])
    now = state(screen)
    assert now["roadside"]["VH-301"] and now["hires"]["VH-301"]["status"] == "booked"
    screen.post("/ui/repaired/VH-301")
    approve(approver, "billing")
    until(lambda: state(screen)["invoices"])
    until(lambda: len(state(screen)["messages"]) == 2)
    assert state(screen)["hires"]["VH-301"]["status"] == "ended"


def test_reset_and_set_up_again(demo):
    screen, approver, desk, _ = demo
    assert screen.post("/ui/reset").status_code == 200
    desk.state.connect()
    assert desk.state.link["status"] == "ready", desk.state.link["log"]
    assert desk.state.link["log"] == ["ready"]  # nothing needed changing


def test_the_rehearsal_plays_all_journeys_and_puts_things_back(demo):
    screen, _, desk, _ = demo
    desk.state.rehearsal()
    said = state(screen)["rehearsal"]
    assert said[-1] == "all journeys passed", said
    assert state(screen)["purchase_orders"] == []


def test_the_screen_and_the_apis_need_their_own_keys(demo):
    screen, *_ = demo
    base = str(screen.base_url)
    assert httpx.get(f"{base}/ui/state").status_code == 401
    assert httpx.get(f"{base}/api/quotes/Q-1001", auth=("demo", PASSWORD)).status_code == 401
