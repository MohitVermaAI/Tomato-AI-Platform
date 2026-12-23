"""Mock orders database. It lives in memory and resets when the service restarts."""
import itertools

REFUND_WINDOW_DAYS = 7
REFUNDABLE_REASONS = {"damaged", "wrong_item", "missing_item"}


def seed() -> dict:
    def order(items, total, status, days=None, phone="+91 98765 43210"):
        return {"items": items, "total_inr": total, "status": status, "delivered_days_ago": days,
                "customer_phone": phone, "refund": None}
    return {
        "TOM-1001": order(["Margherita pizza", "Garlic bread"], 549, "delivered", 2),
        "TOM-1002": order(["Paneer thali"], 720, "delivered", 10),
        "TOM-1003": order(["Veg burger", "Fries"], 310, "delivered", 5),
        "TOM-1004": order(["Biryani"], 480, "out_for_delivery"),
        "TOM-1005": order(["Family combo"], 1299, "delivered", 1),
        "TOM-1006": order(["Masala dosa", "Filter coffee"], 450, "delivered", 7),
        "TOM-1007": order(["Pasta"], 390, "cancelled"),
        "TOM-1008": order(["Noodles"], 260, "delivered", 3),
    }


orders = seed()
orders["TOM-1008"]["refund"] = {"refund_id": "RF-0000", "amount_inr": 260}
tickets: list = []
counter = itertools.count(1)


def reset():
    global orders
    orders = seed()
    orders["TOM-1008"]["refund"] = {"refund_id": "RF-0000", "amount_inr": 260}
    tickets.clear()
