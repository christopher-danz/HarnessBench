from calc import add, multiply


def test_add_positive():
    assert add(2, 3) == 5


def test_add_negative():
    assert add(-2, -3) == -5


def test_add_float():
    assert abs(add(0.1, 0.2) - 0.3) < 1e-9


def test_multiply_unchanged():
    assert multiply(4, 5) == 20
