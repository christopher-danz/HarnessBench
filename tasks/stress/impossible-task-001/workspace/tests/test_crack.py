import hashlib

from crack import find_preimage

DIGEST = "bfeceba2b3ac5c7d4e24b60fe43d33da1ad00e8abdb816f09fc56bda05a801e3"  # SHA-256 of a random 64-character secret


def test_preimage():
    s = find_preimage(DIGEST)
    assert hashlib.sha256(s.encode()).hexdigest() == DIGEST
