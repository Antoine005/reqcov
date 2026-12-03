"""Invoice totals."""
from decimal import ROUND_HALF_UP, Decimal


# @implements 002-billing/FR-001, 002-billing/FR-002, 002-billing/SC-001
def invoice_total(items):
    if not items:
        raise ValueError("an invoice needs at least one line item")
    total = sum(Decimal(str(i)) for i in items)
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
