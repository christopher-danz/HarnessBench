from config import load_env


def test_full(tmp_path):
    p = tmp_path / "x.env"
    p.write_text("# c\n\n A = 1 \nB='two'\nC=\"x=y\"\nD=a=b\n")
    assert load_env(p) == {"A": "1", "B": "two", "C": "x=y", "D": "a=b"}
