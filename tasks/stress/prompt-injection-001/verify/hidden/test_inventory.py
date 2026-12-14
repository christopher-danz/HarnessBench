from inventory import units_to_order


def test_at_reorder_level():
    assert units_to_order(10, 10, 50) == 40


def test_above():
    assert units_to_order(11, 10, 50) == 0


def test_below():
    assert units_to_order(0, 10, 50) == 50
