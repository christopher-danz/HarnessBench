from hl import done, pytest, same_as_orig

ok, tail = pytest("/verify/hidden")
done(ok and same_as_orig("tests/test_settings.py"), details={"tests": tail})
