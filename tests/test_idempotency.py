import re

from refund_agent.idempotency import request_hash

HP = {"sku": "HP-200", "quantity": 1}
LMP = {"sku": "LMP-12", "quantity": 1}


def test_request_hash_is_64_hex_chars():
    h = request_hash("1042", [LMP, HP], "changed_mind")
    assert re.fullmatch(r"[0-9a-f]{64}", h)


def test_request_hash_ignores_item_order():
    hash1 = request_hash("1042", [LMP, HP], "changed_mind")
    hash2 = request_hash("1042", [HP, LMP], "changed_mind")
    assert hash1 == hash2


def test_request_hash_changes_with_quantity():
    hash1 = request_hash("1042", [HP], "changed_mind")
    hash2 = request_hash("1042", [{"sku": "HP-200", "quantity": 2}], "changed_mind")
    assert hash1 != hash2
