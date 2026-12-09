import pytest


@pytest.fixture
def listing():
    from catalog import list_products

    return list_products


def test_existing_list_response_keeps_records_and_order(listing):
    assert listing({}) == (200, [
        {"id": 10, "name": "Notebook", "in_stock": True},
        {"id": 20, "name": "Pen", "in_stock": False},
        {"id": 30, "name": "Pencil", "in_stock": True},
        {"id": 40, "name": "Ruler", "in_stock": True},
        {"id": 70, "name": "Eraser", "in_stock": False},
    ])


def test_legacy_filter_and_unrelated_parameter(listing):
    status, items = listing({"in_stock": "true", "client": "legacy"})

    assert status == 200
    assert [item["id"] for item in items] == [10, 30, 40]


def test_response_records_are_independent(listing):
    _, first = listing({})
    first[0]["name"] = "Client edit"

    assert listing({})[1][0]["name"] == "Notebook"
