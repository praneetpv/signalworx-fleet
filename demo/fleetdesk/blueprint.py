"""What the demo organisation sets up in SignalWorx: two connected applications, their rules, the
agents and what each event does. Everything here goes through the same public API the Studio uses."""

APPROVER = "fleet-approver"
COLLECTION = "fleet-policies"


def _param(name, where="body", type_="string", required=True, description=""):
    return {"name": name, "where": where, "type": type_, "required": required, "description": description}


def _op(name, method, path, description, *params, read_only=False):
    return {"name": name, "method": method, "path": path, "description": description, "read_only": read_only,
            "params": list(params), "approver_role": APPROVER}


def connectors(public_url: str) -> list[dict]:
    quote = _param("quote_id", "path", description="The quote, such as Q-1001")
    vehicle = _param("vehicle_id", description="The vehicle, such as VH-101")
    amount = _param("amount", type_="number", description="The quote's amount, exactly as the system gives it")
    return [
        {"name": "fleetdesk", "kind": "http", "base_url": f"{public_url}/api", "auth": {"type": "bearer"},
         "operations": [
             _op("get_quote", "GET", "/quotes/{quote_id}", "A workshop quote", quote, read_only=True),
             _op("get_vehicle", "GET", "/vehicles/{vehicle_id}", "A vehicle, its lease and recent work",
                 _param("vehicle_id", "path"), read_only=True),
             _op("authorise_repair", "POST", "/quotes/{quote_id}/authorise", "Authorise the workshop's work",
                 quote, amount,
                 _param("vehicle_class", description="The vehicle's class: light or heavy")),
             _op("query_quote", "POST", "/quotes/{quote_id}/query", "Send a quote back to the workshop",
                 quote, _param("reason")),
             _op("book_roadside", "POST", "/roadside", "Send roadside help", vehicle, _param("location")),
             _op("find_hire", "GET", "/hire/options", "A replacement vehicle and what it costs",
                 _param("vehicle_id", "query"), read_only=True),
             _op("book_hire", "POST", "/hire", "Book a replacement vehicle", vehicle, _param("option_id"),
                 _param("total", type_="number", description="The total the option gives")),
             _op("end_hire", "POST", "/hire/end", "End the replacement hire", vehicle),
             _op("send_message", "POST", "/messages", "Send a message to the customer or driver", vehicle,
                 _param("audience", description="customer or driver"), _param("text")),
         ]},
        {"name": "finance", "kind": "http", "base_url": f"{public_url}/finance", "auth": {"type": "bearer"},
         "operations": [
             _op("create_purchase_order", "POST", "/purchase-orders", "Raise a purchase order for authorised work",
                 _param("quote_id"), amount),
             _op("raise_invoice", "POST", "/invoices", "Invoice the customer for a finished breakdown", vehicle),
         ]},
    ]


# (rule id, tool, condition, how far). An action with no matching rule waits for a person.
RULES = [
    ("routine-repairs", "fleetdesk.authorise_repair", "amount <= 1500 and vehicle_class != 'heavy'", "act"),
    ("queries", "fleetdesk.query_quote", "True", "act"),
    ("purchase-orders", "finance.create_purchase_order", "True", "act"),
    ("roadside-now", "fleetdesk.book_roadside", "True", "act_and_tell"),
    ("short-hires", "fleetdesk.book_hire", "total <= 500", "act"),
    ("hire-ends", "fleetdesk.end_hire", "True", "act"),
    ("updates", "fleetdesk.send_message", "True", "act"),
]


def _agent(name, purpose, instructions, tools=(), outputs=None, test=None, **more):
    return {"name": name, "owner": "fleet-operations", "purpose": purpose, "risk_tier": "medium",
            "instructions": instructions, "tools": list(tools), "outputs": outputs or {"summary": "text"},
            "tests": [test or {"input": "In one sentence, what is your job? Do not use any tool."}], **more}


AGENTS = [
    _agent(
        "quote-checker", "Check a workshop quote and authorise it, send it back, or leave it for a person.",
        "1. Get the quote with fleetdesk.get_quote, then the vehicle with fleetdesk.get_vehicle.\n"
        "2. Search the maintenance policy with knowledge.search and follow it. Name the document in your reason.\n"
        "3. If the work is wear the lease does not cover, or the same work was done recently, send the quote back\n"
        "   with fleetdesk.query_quote and give the reason.\n"
        "4. Otherwise call fleetdesk.authorise_repair with the quote's amount and the vehicle's class. A person\n"
        "   may have to approve it: that is decided for you.\n"
        "5. Only if the authorisation succeeded, raise the purchase order with finance.create_purchase_order.\n"
        "Never say work is authorised unless fleetdesk.authorise_repair succeeded.",
        tools=["fleetdesk.get_quote", "fleetdesk.get_vehicle", "fleetdesk.authorise_repair",
               "fleetdesk.query_quote", "finance.create_purchase_order"],
        outputs={"recommendation": "approve | query | decline", "authorised": "yes | no", "reason": "text"},
        test={"input": "Review quote Q-1001", "expect_tool": "fleetdesk.get_quote"},
        knowledge=[COLLECTION], max_steps=12),
    _agent(
        "triage", "Judge the danger of a fault and send roadside help.",
        "Send roadside help with fleetdesk.book_roadside when the vehicle cannot move. If in doubt, it cannot\n"
        "move. Say whether anyone is in danger, whether the vehicle can move, and what you did.",
        tools=["fleetdesk.book_roadside"], outputs={"danger": "yes | no", "can_move": "yes | no", "action": "text"},
        accepts=["vehicle_id", "report", "location"]),
    _agent(
        "replacement", "Find and book a replacement vehicle, and end the hire when the repair is done.",
        "To provide a vehicle: find an option with fleetdesk.find_hire, then book it with fleetdesk.book_hire,\n"
        "giving its option and total. To end a hire, call fleetdesk.end_hire. If something was not allowed, say so.",
        tools=["fleetdesk.find_hire", "fleetdesk.book_hire", "fleetdesk.end_hire"],
        accepts=["vehicle_id", "needed_from", "location"]),
    _agent(
        "communications", "Write to the customer or driver from agreed facts.",
        "Send one short message with fleetdesk.send_message, using only facts you were given. Never promise\n"
        "money or a date that is not in those facts.",
        tools=["fleetdesk.send_message"], accepts=["vehicle_id", "audience", "facts"]),
    _agent(
        "billing", "Invoice the customer when a breakdown is finished.",
        "Raise the invoice for the vehicle with finance.raise_invoice. A person approves it. Report the invoice\n"
        "number, or say plainly that none was raised.",
        tools=["finance.raise_invoice"]),
    _agent(
        "breakdown-lead", "Run a vehicle breakdown from first report to the customer knowing what happens next.",
        "1. Ask triage whether it is safe and whether the vehicle can move.\n"
        "2. If it cannot move, ask replacement for a replacement vehicle.\n"
        "3. Ask communications to tell the customer what happens next, giving it only facts you were told.\n"
        "4. Summarise what was done. Say plainly anything refused or still waiting for a person.",
        tools=["agent.ask"], collaborators=["triage", "replacement", "communications"], max_steps=12),
]

ROUTES = [
    {"type": "workshop.quote.submitted", "agent": "quote-checker"},
    {"type": "vehicle.fault.reported", "agent": "breakdown-lead", "case": "breakdown"},
]

# The order is fixed here, so no model can skip a step.
PROCESSES = [
    {"name": "breakdown-close-out", "starts_on": "workshop.repair.completed", "case": "breakdown", "steps": [
        {"agent": "replacement", "input": "The repair is complete. End the replacement hire."},
        {"agent": "billing", "input": "The repair is complete. Raise the invoice."},
        {"agent": "communications",
         "input": "Tell the customer the vehicle is ready. Do not mention money."},
    ]},
]
