"""Order totals for the web shop."""


def order_total(items):
    """items: list of (unit_price, quantity). Returns the total price rounded to cents."""
    return round(sum(p * q for p, q in items), 2)
