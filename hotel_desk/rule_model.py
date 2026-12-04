"""A small rule-based dialog policy (no LLM): booking and cancellation with slot filling and read-back confirmation.
Any chat model can be swapped in behind the same `model(call, utterance, feedback)` interface."""
import re
from datetime import date

ROOMS = ("king", "double", "suite")


def _slots(call, utt):
    s = call.__dict__.setdefault("slots", {})
    if m := re.search(r"\b(king|double|suite)\b", utt, re.I): s["room_type"] = m.group(1).lower()
    if m := re.search(r"(\d{4}-\d{2}-\d{2})", utt): s["check_in"] = m.group(1)
    if m := re.search(r"(\d+)\s*nights?", utt, re.I): s["nights"] = int(m.group(1))
    if m := re.search(r"(?:name is|i'?m|under)\s+([A-Z][a-z]+(?: [A-Z][a-z]+)?)", utt): s["guest"] = m.group(1)
    if m := re.search(r"\b(R[0-9A-F]{8})\b", utt): s["reservation_id"] = m.group(1)
    return s


def model(call, utt, feedback):
    s = _slots(call, utt)
    if re.search(r"\b(human|manager|agent|complain)", utt, re.I):
        return [("tool", "transfer_to_human", {}), ("say", "Let me connect you to a team member.")]
    if feedback and "policy_error" in feedback and feedback["policy_error"] == "confirmation required":
        a = call.pending["args"]
        what = f"book a {a['room_type']} for {a['guest']} from {a['check_in']} for {a['nights']} nights" if call.pending["name"] == "create_reservation" \
            else f"cancel reservation {a['reservation_id']}"
        return [("say", f"Just to confirm, I'll {what}. Is that right?")]
    if feedback and feedback["tool"] == "create_reservation":
        r = feedback["result"]
        return [("say", f"Sorry, {r['error']}.")] if "error" in r else [("say", f"Booked. Your confirmation number is {r['id']}.")]
    if feedback and feedback["tool"] == "cancel_reservation":
        return [("say", f"Reservation {feedback['result']['id']} is cancelled.")]
    if call.confirmed and call.pending:
        return [("tool", call.pending["name"], call.pending["args"])]
    if re.search(r"cancel", utt, re.I) or "reservation_id" in s and not call.pending and re.search(r"cancel", " ".join(t for w, t in call.transcript if w == "caller"), re.I):
        return [("tool", "cancel_reservation", {"reservation_id": s["reservation_id"]})] if "reservation_id" in s else [("say", "What is your confirmation number?")]
    if re.search(r"book|reserv|room", " ".join(t for w, t in call.transcript if w == "caller"), re.I):
        missing = [k for k in ("room_type", "check_in", "nights", "guest") if k not in s]
        if missing:
            return [("say", {"room_type": "Which room type: king, double or suite?", "check_in": "What check-in date (YYYY-MM-DD)?",
                             "nights": "How many nights?", "guest": "What name should the booking be under?"}[missing[0]])]
        if "avail" not in s:
            s["avail"] = True
            return [("tool", "check_availability", {k: s[k] for k in ("room_type", "check_in", "nights")})]
        if feedback and feedback["tool"] == "check_availability":
            if feedback["result"].get("available", 0) < 1:
                return [("say", "I'm sorry, that room type is sold out for those dates.")]
            return [("tool", "create_reservation", {k: s[k] for k in ("guest", "room_type", "check_in", "nights")})]
    return [("say", "Sorry, could you rephrase that?")]
