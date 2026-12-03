from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.utils import polar_client


@pytest.fixture
def polar_discount(monkeypatch):
    discount = SimpleNamespace(
        type="percentage", basis_points=5000, max_redemptions=None,
        starts_at=None, ends_at=None, products=[],
    )
    settings = SimpleNamespace(
        access_token="local-fixture", discount_id="discount",
        product_ids={"weekly": "w", "monthly": "m", "three_months": "q"},
    )
    calls = []

    def lookup(**kwargs):
        calls.append(kwargs)
        return discount

    monkeypatch.setattr(polar_client, "polar_settings", settings)
    monkeypatch.setattr(
        polar_client, "get_polar", lambda: SimpleNamespace(discounts=SimpleNamespace(get=lookup)),
    )
    polar_client._lookup_discount.cache_clear()
    yield discount, calls
    polar_client._lookup_discount.cache_clear()


def test_verified_percentage_is_shown_for_eligible_products_and_lookup_is_shared(polar_discount):
    discount, calls = polar_discount
    discount.products = [SimpleNamespace(id="m")]
    offerings = polar_client.public_checkout_offers(["weekly", "monthly", "starter"])
    assert set(offerings) == {"monthly"}
    assert offerings["monthly"].percent_off == 50
    assert offerings["monthly"].ends_at is None
    assert polar_client.public_checkout_offers(["monthly"]) == offerings
    assert calls == [{"id": "discount", "timeout_ms": 2000}]


@pytest.mark.parametrize("field,value", [
    ("type", "fixed"),
    ("max_redemptions", 10),
    ("starts_at", datetime(2099, 1, 1, tzinfo=timezone.utc)),
    ("ends_at", datetime(2000, 1, 1, tzinfo=timezone.utc)),
    ("basis_points", 0),
])
def test_unverifiable_or_inactive_terms_are_omitted(polar_discount, field, value):
    discount, _ = polar_discount
    setattr(discount, field, value)
    assert polar_client.public_checkout_offers(["weekly"]) == {}


def test_unavailable_provider_keeps_catalog_live(polar_discount, monkeypatch):
    def unavailable():
        raise RuntimeError("offline")

    monkeypatch.setattr(polar_client, "get_polar", unavailable)
    assert polar_client.public_checkout_offers(["weekly"]) == {}
