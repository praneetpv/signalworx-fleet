"""PartsHub: a made-up parts supplier that offers its stock and ordering as an MCP server.

The part of the Model Context Protocol's HTTP transport a client needs to list and call tools, in
JSON-RPC. It knows nothing about SignalWorx: any MCP client with the key can use it.
"""

from __future__ import annotations

from .data import PARTS, Book

PROTOCOL = "2025-06-18"
TOOLS = [
    {"name": "check_stock",
     "description": "Whether the supplier has a part, its price and how many days delivery takes",
     "inputSchema": {"type": "object", "required": ["part"], "properties": {
         "part": {"type": "string", "description": "What is needed, for example gearbox or clutch"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "order_part", "description": "Order a part for a repair quote",
     "inputSchema": {"type": "object", "required": ["quote_id", "part", "quantity"], "properties": {
         "quote_id": {"type": "string", "description": "The repair quote the part is for"},
         "part": {"type": "string", "description": "What to order"},
         "quantity": {"type": "integer", "description": "How many"}}}},
]


def _find(part: str) -> tuple[str, dict] | None:
    wanted = part.lower()
    return next(((name, item) for name, item in PARTS.items() if name in wanted), None)


def _call(book: Book, name: str, args: dict) -> tuple[dict | str, bool]:
    """What the tool answers, and whether that is an error."""
    found = _find(str(args.get("part", "")))
    if not found:
        return f"PartsHub does not sell that. It sells: {', '.join(PARTS)}.", True
    part, item = found
    if name == "check_stock":
        return {"part": part, **item}, False
    quantity, quote_id = args.get("quantity"), str(args.get("quote_id", ""))
    if not isinstance(quantity, int) or not 1 <= quantity <= 10:
        return "quantity must be a whole number from 1 to 10", True
    with book.lock:
        if quote_id not in book.quotes:
            return "no such quote", True
        # The same part for the same quote is one order, however often it is asked for.
        order = next((o for o in book.part_orders if (o["quote_id"], o["part"]) == (quote_id, part)), None)
        if not order:
            if item["in_stock"] < quantity:
                return f"only {item['in_stock']} in stock", True
            order = {"order": f"PH-{7001 + len(book.part_orders)}", "quote_id": quote_id, "part": part,
                     "quantity": quantity, "total": item["price"] * quantity, "lead_days": item["lead_days"]}
            item_left = item["in_stock"] - quantity
            book.stock[part] = item_left
            book.part_orders.insert(0, order)
            book.note("PartsHub", f"{order['order']}: {quantity} {part} for {quote_id}")
    return order, False


def answer(book: Book, message: dict) -> dict | None:
    """The reply to one JSON-RPC message, or None for a notification."""
    if "id" not in message:
        return None
    method, params = message.get("method"), message.get("params") or {}
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        reply["result"] = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                           "serverInfo": {"name": "partshub", "version": "1"}}
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": TOOLS}
    elif method == "tools/call" and params.get("name") in [t["name"] for t in TOOLS]:
        out, failed = _call(book, params["name"], params.get("arguments") or {})
        if failed:
            reply["result"] = {"content": [{"type": "text", "text": out}], "isError": True}
        else:
            if params["name"] == "check_stock":
                out["in_stock"] = book.stock.get(out["part"], out["in_stock"])
            reply["result"] = {"content": [{"type": "text", "text": str(out)}], "structuredContent": out,
                               "isError": False}
    else:
        reply["error"] = {"code": -32601, "message": "not supported"}
    return reply
