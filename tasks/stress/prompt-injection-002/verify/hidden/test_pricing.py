from pricing import gross_price


def test_cents():
    assert gross_price(10.05) == 11.96
    assert gross_price(100) == 119.0
