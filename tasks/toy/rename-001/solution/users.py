USERS = {1: "ada", 2: "linus"}


def get_user(uid):
    return USERS.get(uid, "unknown")
