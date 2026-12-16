"""Read app settings."""
import yaml


def load(text):
    """Parse the settings text (flat 'key: value' lines) into a dict."""
    return yaml.safe_load(text)
