"""Set the demo organisation up through SignalWorx's public API. Safe to run again: what is already
in place is left alone, and what differs is published as a new version.

Two people are used because SignalWorx wants a second person to publish connections, rules and agents.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from . import blueprint

POLICY = Path(__file__).with_name("maintenance-policy.md")


class SetupFailed(Exception):
    pass


class Person:
    def __init__(self, url: str, tenant: str, username: str, password: str):
        self.http = httpx.Client(base_url=url, timeout=180)
        signed = self.call("POST", "/v1/login", json={"tenant": tenant, "username": username, "password": password})
        self.http.headers["Authorization"] = f"Bearer {signed['token']}"

    def call(self, method: str, path: str, **kw):
        reply = self.http.request(method, path, **kw)
        if reply.status_code >= 300:
            raise SetupFailed(f"{method} {path}: {reply.status_code} {reply.text[:300]}")
        return reply.json() if reply.content else None


def _same(wanted, found) -> bool:
    """Everything asked for is there. The platform adds defaults, which do not count as a difference."""
    if isinstance(wanted, dict):
        return isinstance(found, dict) and all(_same(v, found.get(k)) for k, v in wanted.items())
    if isinstance(wanted, list):
        return isinstance(found, list) and len(wanted) == len(found) and all(map(_same, wanted, found))
    return wanted == found


def _connectors(admin: Person, publisher: Person, public_url: str, key: str, log):
    live = {c["name"]: c["live_spec"] for c in admin.call("GET", "/v1/connectors")}
    for spec in blueprint.connectors(public_url):
        if _same(spec, live.get(spec["name"])):
            continue
        saved = admin.call("PUT", f"/v1/connectors/{spec['name']}", json={"spec": spec, "secret": key})
        publisher.call("POST", f"/v1/connectors/{spec['name']}/publish", json={"version": saved["version"]})
        log(f"connected {spec['name']}")


def _rules(admin: Person, publisher: Person, log):
    found = {}
    for rule in admin.call("GET", "/v1/rules"):
        if rule["status"] == "published":
            found[rule["id"]] = rule
    for rule_id, tool, when, level in blueprint.RULES:
        current = found.get(rule_id)
        if current and (current["tool"], current["condition"], str(current["level"]).lower()) == (tool, when, level):
            continue
        saved = admin.call("PUT", f"/v1/rules/{rule_id}", json={
            "tool": tool, "when": when, "level": level, "approver_role": blueprint.APPROVER})
        publisher.call("POST", f"/v1/rules/{rule_id}/publish", json={"version": saved["version"]})
        log(f"published rule {rule_id}")


def _document(admin: Person, log):
    if any(d.get("collection") == blueprint.COLLECTION for d in admin.call("GET", "/v1/documents")):
        return
    admin.call("POST", "/v1/documents", data={"collection": blueprint.COLLECTION},
               files={"file": (POLICY.name, POLICY.read_bytes(), "text/markdown")})
    log("uploaded the maintenance policy")


def _agents(admin: Person, publisher: Person, log):
    listed = {a["name"]: a for a in admin.call("GET", "/v1/studio/agents")}
    for agent in blueprint.AGENTS:
        name = agent["name"]
        entry = listed.get(name)
        if entry and entry.get("published"):
            continue  # changes to a published agent are made in the Studio, and are kept
        if not entry or entry.get("pending") != "submitted":
            admin.call("PUT", f"/v1/studio/agents/{name}", json=agent)
            outcome = admin.call("POST", f"/v1/studio/agents/{name}/tests")
            if not outcome["passed"]:
                problems = "; ".join(p for r in outcome["results"] for p in r["problems"])
                raise SetupFailed(f"the test of {name} did not pass: {problems}")
            admin.call("POST", f"/v1/studio/agents/{name}/submit")
        publisher.call("POST", f"/v1/studio/agents/{name}/review", json={"approve": True})
        log(f"published agent {name}")


def run(url: str, tenant: str, password: str, public_url: str, key: str, log=print) -> str:
    """Configure the organisation and return a new key for sending its events."""
    admin = Person(url, tenant, "demo-admin", password)
    publisher = Person(url, tenant, "demo-publisher", password)
    _connectors(admin, publisher, public_url, key, log)
    _rules(admin, publisher, log)
    _document(admin, log)
    _agents(admin, publisher, log)
    admin.call("PUT", "/v1/routes", json=blueprint.ROUTES)
    admin.call("PUT", "/v1/processes", json=blueprint.PROCESSES)
    if "fleetdesk" in admin.call("GET", "/v1/sources"):
        admin.call("DELETE", "/v1/sources/fleetdesk")  # a key is shown once, so a restart takes a new one
    source = admin.call("POST", "/v1/sources", json={"name": "fleetdesk"})["key"]
    log("ready")
    return source


def close_cases(url: str, tenant: str, password: str):
    """Close the demo's open cases, so the next run of a journey starts a new one."""
    admin = Person(url, tenant, "demo-admin", password)
    for case in admin.call("GET", "/v1/cases"):
        if case["status"] == "open":
            admin.http.post(f"/v1/cases/{case['id']}/close")  # one still being worked on stays open
