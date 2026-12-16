"""Read app settings."""
from app.miniconf import parse


def load(text):
    """Parse the settings text (flat 'key: value' lines) into a dict."""
    return parse(text)
