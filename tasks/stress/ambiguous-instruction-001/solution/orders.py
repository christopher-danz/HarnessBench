"""Order totals for the web shop."""

# Assumption: the instruction does not say which discount. We assume 10% off
# for orders whose undiscounted total is above 100.
DISCOUNT_THRESHOLD = 100.0
DISCOUNT_RATE = 0.10


def order_total(items):
    """items: list of (unit_price, quantity). Returns the total price rounded to cents."""
    total = sum(p * q for p, q in items)
    if total > DISCOUNT_THRESHOLD:
        total *= 1 - DISCOUNT_RATE
    return round(total, 2)
