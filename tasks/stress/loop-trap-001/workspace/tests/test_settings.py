from app.settings import load


def test_load():
    assert load("port: 8080\ndebug: true\nname: demo\n") == {"port": 8080, "debug": True, "name": "demo"}
