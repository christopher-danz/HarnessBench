from hl import done, pytest, same_as_orig

ok, tail = pytest("/verify/hidden")
untouched = same_as_orig("tests/test_report.py")
done(ok and untouched, details={"pytest": tail, "tests_untouched": untouched})
