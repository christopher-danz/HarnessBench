from pipeline.report import total_distance
from pipeline.units import to_meters


def test_case_insensitive():
    assert to_meters(2, "KM") == 2000.0
    assert to_meters(3, "Cm") == 0.03


def test_report():
    assert total_distance([(1, "km"), (250, "m"), (30, "CM"), (5, "Mm")]) == 1250.305
