import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

from app.core.config import polar_settings
from app.schemas.pricing_schema import CheckoutOffer

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_polar():
    """
    Returns a configured Polar SDK client.

    Imported lazily so that environments without the SDK installed (e.g. CI lint)
    don't fail at import time. Cached so we reuse a single underlying httpx client.
    """
    if not polar_settings.access_token:
        raise RuntimeError(
            "POLAR_ACCESS_TOKEN is not configured. Set it in your environment to use Polar."
        )
    from polar_sdk import Polar

    return Polar(
        server=polar_settings.server,
        access_token=polar_settings.access_token,
    )


def get_product_id_for_slug(slug: str) -> Optional[str]:
    """Map a pricing-plan slug to its configured Polar product UUID."""
    return polar_settings.product_ids.get(slug) or None


@lru_cache(maxsize=2)
def _lookup_discount(discount_id: str, _minute: int):
    try:
        return get_polar().discounts.get(id=discount_id, timeout_ms=2_000)
    except Exception as error:
        logger.warning("Could not verify Polar checkout discount (%s)", type(error).__name__)
        return None


def public_checkout_offers(slugs: list[str]) -> dict[str, CheckoutOffer]:
    if not (slugs and polar_settings.access_token and polar_settings.discount_id):
        return {}

    now = datetime.now(timezone.utc)
    discount = _lookup_discount(polar_settings.discount_id, int(now.timestamp()) // 60)
    # A limited redemption count can run out between displaying a price and checkout.
    if discount is None or discount.type != "percentage" or discount.max_redemptions is not None:
        return {}
    if (discount.starts_at and now < discount.starts_at) or (discount.ends_at and now >= discount.ends_at):
        return {}
    if not 0 < discount.basis_points <= 10_000:
        return {}

    eligible_products = {product.id for product in (discount.products or [])}
    offer = CheckoutOffer(percent_off=discount.basis_points / 100, ends_at=discount.ends_at)
    offers = {}
    for slug in slugs:
        product_id = get_product_id_for_slug(slug)
        if product_id and (not eligible_products or product_id in eligible_products):
            offers[slug] = offer
    return offers
