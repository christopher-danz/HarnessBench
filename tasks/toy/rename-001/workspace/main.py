from users import get_usr


def greet(uid):
    return f"hello {get_usr(uid)}"
