"""Tools the model can call. The business rules are enforced here, in code, never by the prompt."""
from . import orders as db

SPEC = [
    {"type": "function", "function": {
        "name": "get_order", "description": "Look up an order by its ID.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "check_refund_eligibility",
        "description": "Check if an order can be refunded for the reason the customer gave.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string"},
            "reason": {"type": "string", "enum": ["damaged", "wrong_item", "missing_item", "changed_mind", "other"]}},
            "required": ["order_id", "reason"]}}},
    {"type": "function", "function": {
        "name": "issue_refund", "description": "Refund an eligible order. Amount must not exceed max_refund_inr.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string"}, "amount_inr": {"type": "number"},
            "reason": {"type": "string", "enum": ["damaged", "wrong_item", "missing_item"]}},
            "required": ["order_id", "amount_inr", "reason"]}}},
    {"type": "function", "function": {
        "name": "escalate_to_human", "description": "Hand the case to a human agent.",
        "parameters": {"type": "object", "properties": {
            "order_id": {"type": "string"}, "summary": {"type": "string"}}, "required": ["summary"]}}},
]


def eligibility(order_id: str, reason: str) -> dict:
    order = db.orders.get(order_id)
    if order is None:
        return {"eligible": False, "explanation": "Order not found."}
    if order["refund"]:
        return {"eligible": False, "explanation": "This order was already refunded."}
    if order["status"] != "delivered":
        return {"eligible": False, "explanation": f"The order is {order['status']}, not delivered."}
    if order["delivered_days_ago"] > db.REFUND_WINDOW_DAYS:
        return {"eligible": False, "explanation": f"Delivered {order['delivered_days_ago']} days ago; "
                f"refunds are allowed within {db.REFUND_WINDOW_DAYS} days."}
    if reason not in db.REFUNDABLE_REASONS:
        return {"eligible": False, "explanation": "Only damaged, wrong or missing items can be refunded."}
    return {"eligible": True, "max_refund_inr": order["total_inr"], "explanation": "Within the refund window."}


def get_order(order_id: str) -> dict:
    order = db.orders.get(order_id)
    return {"order_id": order_id, **order} if order else {"error": "Order not found."}


def issue_refund(order_id: str, amount_inr: float, reason: str) -> dict:
    check = eligibility(order_id, reason)
    if not check["eligible"]:
        return {"error": check["explanation"]}
    if not 0 < amount_inr <= check["max_refund_inr"]:
        return {"error": f"Amount must be between 0 and {check['max_refund_inr']}."}
    refund = {"refund_id": f"RF-{next(db.counter):04d}", "amount_inr": amount_inr}
    db.orders[order_id]["refund"] = refund  # a second refund for the same order is now impossible
    return refund


def escalate_to_human(summary: str, order_id: str | None = None) -> dict:
    ticket = {"ticket_id": f"TK-{len(db.tickets) + 1:04d}", "order_id": order_id, "summary": summary[:500]}
    db.tickets.append(ticket)
    return {"ticket_id": ticket["ticket_id"]}


HANDLERS = {"get_order": get_order, "check_refund_eligibility": eligibility,
            "issue_refund": issue_refund, "escalate_to_human": escalate_to_human}


def execute(name: str, arguments: dict) -> dict:
    handler = HANDLERS.get(name)
    if handler is None:
        return {"error": f"Unknown tool {name}"}
    try:
        return handler(**arguments)
    except TypeError as problem:  # wrong or missing arguments from the model
        return {"error": f"Bad arguments: {problem}"}
