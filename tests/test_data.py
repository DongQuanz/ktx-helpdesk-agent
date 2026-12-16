import re

from helpdesk import store


def test_sample_data_meets_the_assignment_minimums():
    orders, products = store.seed("orders.json"), store.seed("inventory.json")
    assert len({o["order_id"] for o in orders}) >= 20 and len({p["sku"] for p in products}) >= 10


def test_orders_are_consistent_and_fictional():
    services = {p["sku"]: p for p in store.seed("inventory.json")}
    for order in store.seed("orders.json"):
        assert re.fullmatch(r"09000000\d\d", order["customer"]["phone"])  # dải số giả của repo
        service = services[order["item"]["sku"]]
        assert (order["item"]["name"], order["item"]["kind"], order["fee_vnd"]) == (service["name"], service["kind"], service["fee_vnd"])
        assert order["item"]["option"] in service["available"] and order["paid_vnd"] % order["fee_vnd"] == 0
        assert (order["status"] == "delivered") <= (order["item"]["kind"] in ("goods", "issued"))
