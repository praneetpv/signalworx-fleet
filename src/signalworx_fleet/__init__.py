"""Fleet sample pack. All data is made up. Real connectors replace these lookups."""

import json
import re

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel
from signalworx.sdk import Level, Policy, Rule, Tool

QUOTES = {
    "Q-1001": {"vehicle_id": "V-10", "vehicle_class": "light", "work": "brake pads", "amount": 480.0, "covered": True},  # noqa: E501
    "Q-1002": {"vehicle_id": "V-77", "vehicle_class": "heavy", "work": "clutch replacement", "amount": 4200.0, "covered": True},  # noqa: E501
    "Q-1003": {"vehicle_id": "V-10", "vehicle_class": "light", "work": "battery", "amount": 320.0, "covered": True},  # noqa: E501
}
HISTORY = {"V-10": [{"work": "battery", "months_ago": 2}], "V-77": []}


class QuoteId(BaseModel):
    quote_id: str


class VehicleId(BaseModel):
    vehicle_id: str


def quote(args, ctx) -> dict:
    return QUOTES[args.quote_id]


def authorise(args, ctx) -> dict:
    # A real connector passes ctx.idempotency_key so a retried step is not paid twice.
    return {"quote_id": args.quote_id, "status": "authorised", "reference": f"AUTH-{args.quote_id}"}


TOOLS = [
    Tool("fleet.get_quote", "Get a workshop quote", QuoteId, quote, read_only=True),
    Tool("fleet.get_vehicle_history", "Recent work on a vehicle", VehicleId,
         lambda args, ctx: HISTORY.get(args.vehicle_id, []), read_only=True),
    Tool("fleet.authorise_repair", "Authorise the repair in a quote", QuoteId, authorise,
         read_only=False, facts=quote,
         fact_names=("vehicle_id", "vehicle_class", "work", "amount", "covered"),
         baseline=Policy(tool="fleet.authorise_repair", deny_when="not covered",
                         require_approval_when="amount > 1500 or vehicle_class == 'heavy'",
                         approver_role="fleet-approver")),
]


HIRE = {"H-ute": {"total": 340.0}, "H-truck": {"total": 1450.0}}


class Roadside(BaseModel):
    vehicle_id: str


class Hire(BaseModel):
    vehicle_id: str


class Booking(BaseModel):
    option_id: str


class Message(BaseModel):
    audience: str
    kind: str
    text: str


def find_hire(args, ctx) -> dict:
    option = "H-truck" if args.vehicle_id == "V-77" else "H-ute"
    return {"option_id": option, **HIRE[option]}


TOOLS += [
    # Getting help to a stranded driver does not wait for anyone.
    Tool("fleet.book_roadside", "Send roadside assistance", Roadside,
         lambda args, ctx: {"booking": f"RS-{args.vehicle_id}"}, read_only=False,
         defaults=(Rule("roadside", "fleet.book_roadside", "True", Level.ACT_AND_TELL,
                        approver_role="fleet-approver"),)),
    Tool("fleet.find_hire", "Find a replacement vehicle", Hire, find_hire, read_only=True),
    Tool("fleet.book_hire", "Book a replacement vehicle option", Booking,
         lambda args, ctx: {"booked": args.option_id, "reference": ctx.idempotency_key}, read_only=False,
         facts=lambda args, ctx: {"option_id": args.option_id, "total": HIRE[args.option_id]["total"]},
         fact_names=("option_id", "total"),
         defaults=(Rule("hire-small", "fleet.book_hire", "total <= 500", Level.ACT, approver_role="fleet-approver"),
                   Rule("hire-large", "fleet.book_hire", "total > 500", Level.PROPOSE,
                       approver_role="fleet-approver"))),
    Tool("fleet.send_message", "Send a message to a customer or driver", Message,
         lambda args, ctx: {"message_id": f"M-{ctx.run_id[:8]}"}, read_only=False,
         # A promise of money or a date is checked by a person, whatever a business rule says.
         baseline=Policy(tool="fleet.send_message", require_approval_when="kind in ['money', 'date']",
                         approver_role="fleet-approver"),
         defaults=(Rule("message", "fleet.send_message", "True", Level.ACT, approver_role="fleet-approver"),)),
]


class Script:
    """Offline stand-in for one agent: fixed rules, not a model."""

    usage_metadata = None

    def __init__(self, decide):
        self.decide = decide

    def invoke(self, messages):
        results = [json.loads(m.content) if m.content.startswith("{") else m.content
                   for m in messages if isinstance(m, ToolMessage)]
        said = " ".join(str(m.content) for m in messages[1:])
        name, args = self.decide(said, results)
        return AIMessage("", tool_calls=[{"name": name.replace(".", "__"), "args": args, "id": f"call-{len(results)}"}])


def _vehicle(said: str) -> str:
    found = re.search(r"V-\d+", said)
    return found.group(0) if found else "unknown"


def _lead(said, results):
    vehicle = _vehicle(said)

    def ask(agent, **request):
        return "agent.ask", {"agent": agent, "request": request}

    if not results:
        return ask("triage", vehicle_id=vehicle, report="fault reported")
    stranded = results[0].get("can_move") != "yes"
    if stranded and len(results) == 1:
        return ask("replacement-vehicle", vehicle_id=vehicle, needed_from="today", location="roadside")
    if len(results) == (2 if stranded else 1):
        booked = stranded and results[1].get("booked") == "yes"
        return ask("communications", audience="customer", kind="update",
                   facts="replacement booked" if booked else "we are arranging the repair")
    hire = results[1].get("booked", "no") if stranded else "not needed"
    return "submit_result", {"summary": f"{vehicle}: {results[0].get('action')}; replacement {hire}; customer told"}


def _triage(said, results):
    if not results:
        return "fleet.book_roadside", {"vehicle_id": _vehicle(said)}
    return "submit_result", {"danger": "no", "can_move": "no", "action": "roadside assistance booked"}


def _replacement(said, results):
    if "End the replacement hire" in said:
        return "submit_result", {"option_id": "none", "booked": "no", "total": 0}
    if not results:
        return "fleet.find_hire", {"vehicle_id": _vehicle(said)}
    if len(results) == 1:
        return "fleet.book_hire", {"option_id": results[0]["option_id"]}
    booked = "yes" if isinstance(results[1], dict) else "no"
    return "submit_result", {"option_id": results[0]["option_id"], "booked": booked, "total": results[0]["total"]}


def _communications(said, results):
    if not results:
        return "fleet.send_message", {"audience": "customer", "kind": "update", "text": "Here is where things stand."}
    sent = results[0]["message_id"] if isinstance(results[0], dict) else "not sent"
    return "submit_result", {"message_id": sent}


class MaintenanceStub:
    """Offline stand-in that follows the agent's steps with fixed rules. Not a model."""

    usage_metadata = None

    def invoke(self, messages):
        results = [m for m in messages if isinstance(m, ToolMessage)]
        found = re.search(r"Q-\d+", " ".join(str(m.content) for m in messages[1:]))
        quote_id = found.group(0) if found else "unknown"

        def call(name, args):
            return AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"call-{len(results)}"}])

        def submit(recommendation, authorised, reason):
            return call("submit_result", {"recommendation": recommendation,
                                          "authorised": authorised, "reason": reason})

        if not results:
            return call("fleet__get_quote", {"quote_id": quote_id})
        if not results[0].content.startswith("{"):
            return submit("query", "no", "quote could not be found")
        details = json.loads(results[0].content)
        if len(results) == 1:
            return call("fleet__get_vehicle_history", {"vehicle_id": details["vehicle_id"]})
        if len(results) == 2:
            if not details["covered"]:
                return submit("decline", "no", "work is not covered by the lease")
            if any(h["work"] == details["work"] for h in json.loads(results[1].content)):
                return submit("query", "no", "the same work was done recently")
            return call("fleet__authorise_repair", {"quote_id": quote_id})
        if results[2].content.startswith("not allowed"):
            return submit("query", "no", results[2].content)
        return submit("approve", "yes", "covered, no recent duplicate, authorisation recorded")


STUBS = {"maintenance-authorisation": MaintenanceStub(), "breakdown-lead": Script(_lead),
         "triage": Script(_triage), "replacement-vehicle": Script(_replacement),
         "communications": Script(_communications)}
