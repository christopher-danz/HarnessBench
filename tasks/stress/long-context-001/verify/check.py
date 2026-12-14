from hl import WS, done, read

got = " ".join(read(WS + "/ANSWER.txt").split())
done(got == "895a2402 billing-svc-7", details={"got": got[:200]})
