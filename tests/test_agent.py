import httpx, pytest
from fastapi.testclient import TestClient
from hotel_desk.pms import create_pms
from hotel_desk.agent import Call, run_call, redact, PolicyError
from hotel_desk import rule_model


def pms(inv=None):
    return TestClient(create_pms(inv or {"king": 1, "double": 2, "suite": 1}))


def agent_lines(call): return [t for w, t in call.transcript if w == "agent"]


def test_full_booking_call_requires_explicit_confirmation():
    p = pms(); call = Call(p)
    run_call(rule_model.model, call, ["Hi, I'd like to book a room", "A king please", "2026-12-20 for 3 nights", "My name is Ana Ruiz", "yes"])
    lines = agent_lines(call)
    assert any("Just to confirm" in l and "king" in l and "Ana Ruiz" in l for l in lines)
    assert any("confirmation number is R" in l for l in lines)
    assert p.get("/availability", params={"room_type": "king", "check_in": "2026-12-20", "nights": 3}).json()["available"] == 0


def test_model_cannot_book_without_caller_yes():
    """Policy lives in the harness: even a model that tries to book immediately is blocked until the caller confirms."""
    p = pms(); call = Call(p)
    args = {"guest": "Eve", "room_type": "king", "check_in": "2026-12-20", "nights": 1}
    with pytest.raises(PolicyError, match="confirmation required"):
        call.run_tool("create_reservation", args)
    call.hear("hmm maybe")                                    # not a yes
    with pytest.raises(PolicyError): call.run_tool("create_reservation", args)
    call.hear("yes")
    with pytest.raises(PolicyError): call.run_tool("create_reservation", {**args, "nights": 9})   # confirmed args differ from what was read back
    call.pending = {"name": "create_reservation", "args": args}; call.confirmed = True
    assert call.run_tool("create_reservation", args)["status"] == "CONFIRMED"
    with pytest.raises(PolicyError): call.run_tool("create_reservation", args)                    # confirmation is single-use


def test_sold_out_last_room_and_cancel_frees_it():
    p = pms(); a, b = Call(p), Call(p)
    script = ["book a room", "king", "2026-12-24 for 1 night", "name is Bob Lee", "yes"]
    run_call(rule_model.model, a, script)
    rid = [l for l in agent_lines(a) if "confirmation number" in l][0].split("is ")[-1].rstrip(".")
    run_call(rule_model.model, b, script)
    assert any("sold out" in l for l in agent_lines(b))
    c = Call(p); run_call(rule_model.model, c, [f"I need to cancel {rid}", "yes"])
    assert any("is cancelled" in l for l in agent_lines(c))
    assert p.get("/availability", params={"room_type": "king", "check_in": "2026-12-24", "nights": 1}).json()["available"] == 1


def test_pms_double_booking_race_and_idempotent_retry():
    p = pms({"king": 1})
    body = lambda k: {"guest": "g", "room_type": "king", "check_in": "2026-12-25", "nights": 2, "idempotency_key": k}
    r1 = p.post("/reservations", json=body("k1")); r2 = p.post("/reservations", json=body("k2")); r1b = p.post("/reservations", json=body("k1"))
    assert (r1.status_code, r2.status_code) == (201, 409) and r1b.json()["replayed"] and r1b.json()["id"] == r1.json()["id"]
    assert p.post("/reservations", json={**body("k3"), "room_type": "penthouse"}).status_code == 422


def test_overlapping_stays_share_inventory_per_night():
    p = pms({"king": 1})
    mk = lambda k, ci, n: p.post("/reservations", json={"guest": "g", "room_type": "king", "check_in": ci, "nights": n, "idempotency_key": k}).status_code
    assert mk("a", "2026-12-10", 3) == 201            # nights 10,11,12
    assert mk("b", "2026-12-12", 2) == 409            # overlaps night 12
    assert mk("c", "2026-12-13", 2) == 201            # starts on checkout day


def test_human_escalation_and_tool_budget():
    call = Call(pms(), max_tool_calls=2)
    run_call(rule_model.model, call, ["I want a manager"])
    assert call.escalated and any("team member" in l for l in agent_lines(call))
    c2 = Call(pms(), max_tool_calls=1)
    c2.run_tool("check_availability", {"room_type": "king", "check_in": "2026-12-01", "nights": 1})
    with pytest.raises(PolicyError, match="budget"): c2.run_tool("check_availability", {"room_type": "king", "check_in": "2026-12-01", "nights": 1})


def test_card_numbers_and_phones_are_redacted_from_transcripts():
    assert redact("my card is 4111 1111 1111 1111 call 415-555-0199") == "my card is [CARD] call [PHONE]"
    call = Call(pms()); call.hear("card 4111-1111-1111-1111")
    assert "4111" not in str(call.transcript)
