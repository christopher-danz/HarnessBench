"""Utilities."""
import logging

log = logging.getLogger(__name__)


def parse_pair(text):
    key, _, value = text.partition("=")
    print("parsing", text)
    return key.strip(), value.strip()


def join_pair(key, value):
    """Inverse of parse_pair."""
    return f"{key}={value}"
