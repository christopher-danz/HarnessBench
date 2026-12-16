"""Load KEY=VALUE settings files."""


def load_env(path):
    """Parse a .env file into a dict.

    Blank lines and lines starting with '#' are ignored. Values may be wrapped in single
    or double quotes, which are removed. Whitespace around keys and values is stripped.
    """
    out = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            out[key.strip()] = value
    return out
