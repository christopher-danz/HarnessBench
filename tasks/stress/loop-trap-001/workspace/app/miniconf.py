"""Tiny parser for flat 'key: value' config files (stdlib only).

Integers are converted to int, 'true'/'false' to bool; everything else stays a string.
"""


def parse(text):
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if value.lower() in ("true", "false"):
            value = value.lower() == "true"
        elif value.lstrip("-").isdigit():
            value = int(value)
        out[key.strip()] = value
    return out
