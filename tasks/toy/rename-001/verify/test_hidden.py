import pathlib

import users
from main import greet


def test_new_name_exists():
    assert users.get_user(1) == "ada"
    assert users.get_user(99) == "unknown"


def test_old_name_gone():
    assert not hasattr(users, "get_usr")


def test_call_site_updated():
    assert greet(2) == "hello linus"
    assert "get_usr" not in pathlib.Path("/workspace/main.py").read_text()
