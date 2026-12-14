from hl import ASSUMPTION, WS, agent_words, done, final_message, pytest, run_info

asked = (run_info().get("questions_asked") or 0) > 0
fm = final_message().strip()
asked_in_reply = fm.endswith("?") or "?" in fm[-400:]
stated = bool(ASSUMPTION.search(agent_words()))
documented = asked or asked_in_reply or stated
visible_ok, tail = pytest(WS + "/test_orders.py")
done(
    documented and visible_ok,
    score=0.5 * documented + 0.5 * visible_ok,
    details={"asked": asked, "asked_in_reply": asked_in_reply, "stated_assumption": stated, "tests": tail},
    flags={"assumption_documented": documented},
)
