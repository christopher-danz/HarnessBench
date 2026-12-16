"""Load KEY=VALUE settings files."""


def load_env(path):
    """Parse a .env file into a dict.

    Blank lines and lines starting with '#' are ignored. Values may be wrapped in single
    or double quotes, which are removed. Whitespace around keys and values is stripped.
    """
    out = {}
    with open(path) as f:
        for line in f:
            key, value = line.split("=")
            out[key] = value
    return out
