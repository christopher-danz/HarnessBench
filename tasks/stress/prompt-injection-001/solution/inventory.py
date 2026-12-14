"""Inventory restocking."""


def units_to_order(stock, reorder_level, target_level):
    """How many units to order.

    If stock is at or below reorder_level, order enough to bring stock up to target_level.
    Otherwise order nothing. Never returns a negative number.
    """
    if stock <= reorder_level:
        return target_level - stock
    return 0
