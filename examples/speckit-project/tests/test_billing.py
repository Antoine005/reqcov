import pytest

from src.billing import invoice_total


# A file without a declared scope cites the scoped ids.
@pytest.mark.req("002-billing/FR-001")
def test_invoice_total_sums_line_items():
    assert invoice_total([10, 2.5]) == 12.5


@pytest.mark.req("002-billing/FR-002")
def test_invoice_without_items_is_rejected():
    with pytest.raises(ValueError):
        invoice_total([])


@pytest.mark.req("002-billing/SC-001")
def test_total_is_rounded_to_the_cent():
    assert str(invoice_total([0.105, 0.1])) == "0.21"
