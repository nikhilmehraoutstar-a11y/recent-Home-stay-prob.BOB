from dataclasses import dataclass

from app.config import settings


@dataclass
class PriceBreakdown:
    nights: int
    nightly_rate_cents: int
    subtotal_cents: int
    cleaning_fee_cents: int
    service_fee_cents: int
    tax_cents: int
    total_cents: int
    host_payout_cents: int
    currency: str
    currency_symbol: str
    tax_label: str


def calculate_booking_price(
    price_per_night_cents: int,
    cleaning_fee_cents: int,
    nights: int,
    payment_flow: str = "legacy_checkout",
) -> PriceBreakdown:
    if nights <= 0:
        raise ValueError("Nights must be at least 1.")

    tax_rules = settings.tax_rules
    service_rate = float(tax_rules.get("platform_service_fee_rate", 0.10))
    occupancy_tax_rate = float(tax_rules.get("transient_occupancy_tax_rate", 0.0))
    vat_rate = float(tax_rules.get("sales_or_vat_rate", 0.0))
    host_commission_rate = float(tax_rules.get("host_commission_rate", 0.03))
    tax_cleaning = bool(tax_rules.get("apply_tax_to_cleaning_fee", True))

    subtotal_cents = price_per_night_cents * nights
    # Direct host payment has no platform collection, so do not add a platform
    # service fee to the amount guests pay at the property.
    service_fee_cents = 0 if payment_flow == "host_direct" else round(subtotal_cents * service_rate)

    taxable_base = subtotal_cents + (cleaning_fee_cents if tax_cleaning else 0)
    combined_tax_rate = occupancy_tax_rate + vat_rate
    tax_cents = round(taxable_base * combined_tax_rate)

    total_cents = subtotal_cents + cleaning_fee_cents + service_fee_cents + tax_cents
    host_gross = subtotal_cents + cleaning_fee_cents
    host_payout_cents = (
        total_cents
        if payment_flow == "host_direct"
        else max(0, host_gross - round(host_gross * host_commission_rate))
    )

    return PriceBreakdown(
        nights=nights,
        nightly_rate_cents=price_per_night_cents,
        subtotal_cents=subtotal_cents,
        cleaning_fee_cents=cleaning_fee_cents,
        service_fee_cents=service_fee_cents,
        tax_cents=tax_cents,
        total_cents=total_cents,
        host_payout_cents=host_payout_cents,
        currency=settings.currency,
        currency_symbol=settings.currency_symbol,
        tax_label=tax_rules.get("tax_label", "Local Tax"),
    )


def format_money(cents: int) -> str:
    return f"{settings.currency_symbol}{cents / 100:,.2f}"
