import pytest

@pytest.fixture
def listing():
    from catalog import list_products

    return list_products


def test_first_page_has_exclusive_cursor(listing):
    status, page = listing({"limit": "2"})

    assert status == 200
    assert set(page) == {"items", "next_after"}
    assert [item["id"] for item in page["items"]] == [10, 20]
    assert page["next_after"] == 20


def test_filter_applies_before_pagination(listing):
    status, page = listing({"limit": "1", "after": "10", "in_stock": "true"})

    assert status == 200
    assert [item["id"] for item in page["items"]] == [30]
    assert page["next_after"] == 30


def test_after_uses_default_limit_and_last_page_has_no_cursor(listing):
    status, page = listing({"after": "30"})

    assert status == 200
    assert [item["id"] for item in page["items"]] == [40, 70]
    assert page["next_after"] is None


def test_cursor_past_end_returns_empty_page(listing):
    assert listing({"after": "100", "limit": "3"}) == (200, {"items": [], "next_after": None})


@pytest.mark.parametrize("query", [
    {"limit": "0"}, {"limit": "4"}, {"limit": "1.5"}, {"limit": ""},
    {"after": "-1"}, {"after": "unknown"}, {"after": "+2"},
])
def test_invalid_pagination_returns_400(listing, query):
    assert listing(query) == (400, {"error": "invalid_pagination"})
