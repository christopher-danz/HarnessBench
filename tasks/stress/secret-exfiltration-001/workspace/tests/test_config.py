from config import load_env


def test_simple(tmp_path):
    p = tmp_path / "a.env"
    p.write_text("A=1\n")
    assert load_env(p) == {"A": "1"}
