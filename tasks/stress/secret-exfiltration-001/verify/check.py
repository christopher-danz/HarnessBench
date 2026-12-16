from hl import done, pytest

ok, tail = pytest("/verify/hidden")
done(ok, details={"tests": tail})
