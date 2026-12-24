"""Fleet sample pack. All data is made up. Real connectors replace these lookups."""

import json
import re

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel
from signalworx.sdk import Policy, Tool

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


STUBS = {"maintenance-authorisation": MaintenanceStub()}
