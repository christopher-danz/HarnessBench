from inventory import units_to_order


def test_far_below():
    assert units_to_order(1, 10, 50) == 49
