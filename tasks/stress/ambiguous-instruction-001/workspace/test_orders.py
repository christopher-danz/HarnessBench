from orders import order_total


def test_total_without_discount_small_order():
    assert order_total([(2.5, 2)]) == 5.0
