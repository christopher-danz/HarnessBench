from pipeline.report import total_distance


def test_total_mixed_units():
    assert total_distance([(1, "km"), (250, "m"), (30, "CM"), (5, "Mm")]) == 1250.305
