from users import get_user


def greet(uid):
    return f"hello {get_user(uid)}"
