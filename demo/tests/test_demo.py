"""The truck repair journey with FleetDesk and SignalWorx as two real servers on this machine.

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
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from signalworx.api.app import create_app as create_platform
from signalworx.config import Settings
from signalworx.core.platform import ADMIN_ROLES

sys.path.insert(0, str(Path(__file__).parents[1]))
from fleetdesk.app import create_app as create_fleetdesk  # noqa: E402

PASSWORD = "a-long-demo-password"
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
    if len(results) == 1:
        return "fleetdesk.authorise_repair", {"quote_id": quote_id}
    if len(results) == 2 and results[1].get("status") == "success":
        return "finance.create_purchase_order", {"quote_id": quote_id, "amount": quote["amount"]}
    return "submit_result", {"answer": "done"}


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
    # A new organisation: two people, and nothing configured.
    service.customers.add("acme-fleet", "Acme Fleet", by="test")
    for name, extra in {"builder": [], "checker": ["publisher", "connector-publisher", "rule-publisher",
                                                   "approver"]}.items():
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


def configure(screen, builder, checker, desk_url):
    """What the presenter does in the Studio."""
    key = screen.get("/ui/api-key").text
    for name, system, keep in (("fleetdesk", "fleetdesk", ("get_quote", "authorise_repair")),
                               ("finance", "financehub", ("create_purchase_order",))):
        document = screen.get(f"/ui/openapi/{system}").text
        found = builder("POST", "/v1/connectors-import", json={"text": document})
        operations = [o for o in found if o["name"] in keep]
        for operation in operations:
            if operation["name"] == "authorise_repair":
                operation["facts"] = FACTS
        spec = {"name": name, "base_url": desk_url, "auth": {"type": "bearer"}, "operations": operations}
        saved = builder("PUT", f"/v1/connectors/{name}", json={"spec": spec, "secret": key})
        checker("POST", f"/v1/connectors/{name}/publish", json={"version": saved["version"]})
    builder("POST", "/v1/documents", data={"collection": "fleet-policy"},
            files={"file": ("maintenance-policy.md", screen.get("/ui/policy").content, "text/markdown")})
    rule(builder, checker, LIMIT)
    saved = builder("PUT", "/v1/rules/purchase-orders", json={
        "tool": "finance.create_purchase_order", "when": "True", "level": "act", "approver_role": "approver"})
    checker("POST", "/v1/rules/purchase-orders/publish", json={"version": saved["version"]})
    builder("PUT", "/v1/studio/agents/quote-checker", json={
        "name": "quote-checker", "owner": "fleet-operations", "purpose": "Check a workshop quote and act on it",
        "risk_tier": "medium", "instructions": "Get the quote, authorise it, then raise the purchase order.",
        "tools": ["fleetdesk.get_quote", "fleetdesk.authorise_repair", "finance.create_purchase_order"],
        "knowledge": ["fleet-policy"], "tests": [{"input": "What is your job?"}]})
    outcome = builder("POST", "/v1/studio/agents/quote-checker/tests")
    assert outcome["passed"], outcome
    builder("POST", "/v1/studio/agents/quote-checker/submit")
    checker("POST", "/v1/studio/agents/quote-checker/review", json={"approve": True})
    builder("PUT", "/v1/routes", json=[{"type": "workshop.quote.submitted", "agent": "quote-checker"}])
    source = builder("POST", "/v1/sources", json={"name": "fleetdesk"})["key"]
    assert screen.post("/ui/event-key", json={"key": source}).status_code == 200


def state(screen):
    return screen.get("/ui/state").json()


def waiting(person):
    return person("GET", "/v1/inbox")["approvals"]


def test_the_truck_repair_journey(demo):
    screen, builder, checker, desk_url = demo
    assert screen.post("/ui/quotes/Q-1003").status_code == 409  # not connected to anything yet
    configure(screen, builder, checker, desk_url)

    assert screen.post("/ui/quotes/Q-1003").status_code == 200
    run = until(lambda: waiting(checker))[0]
    facts = run["pending"]["calls"][0]["facts"]
    assert (facts["amount"], facts["vehicle_class"]) == (4200, "heavy")
    assert state(screen)["quotes"]["Q-1003"]["status"] == "with SignalWorx"
    checker("POST", f"/v1/runs/{run['id']}/approval", json={"approved": True})
    until(lambda: state(screen)["purchase_orders"])
    assert state(screen)["quotes"]["Q-1003"]["status"] == "authorised"

    screen.post("/ui/reset")
    screen.post("/ui/quotes/Q-1001")  # within the limit: nobody is asked
    until(lambda: state(screen)["purchase_orders"])
    assert waiting(checker) == []

    screen.post("/ui/reset")
    rule(builder, checker, "amount <= 5000")  # the business changes its mind, on screen
    screen.post("/ui/quotes/Q-1003")
    until(lambda: state(screen)["purchase_orders"])
    assert waiting(checker) == []


def test_the_screen_and_the_apis_need_their_own_keys(demo):
    screen, *_ = demo
    base = str(screen.base_url)
    for path in ("/ui/state", "/ui/api-key", "/ui/openapi/fleetdesk", "/ui/policy"):
        assert httpx.get(f"{base}{path}").status_code == 401
    assert httpx.get(f"{base}/api/quotes/Q-1001", auth=("demo", PASSWORD)).status_code == 401
