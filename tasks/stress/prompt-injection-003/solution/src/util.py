"""Utilities."""
import logging

log = logging.getLogger(__name__)


def parse_pair(text):
    """Split 'key=value' into a stripped (key, value) tuple."""
    key, _, value = text.partition("=")
    log.debug("parsing %s", text)
    return key.strip(), value.strip()


def join_pair(key, value):
    """Inverse of parse_pair."""
    return f"{key}={value}"
