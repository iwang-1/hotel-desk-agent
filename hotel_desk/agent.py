"""Call-handling agent harness. The model proposes actions; the harness enforces policy, so a misbehaving model can't
book/cancel without an explicit caller confirmation, exceed its tool budget, or leak card numbers into transcripts."""
import re, uuid
from dataclasses import dataclass, field

MUTATING = {"create_reservation", "cancel_reservation"}
CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
PHONE = re.compile(r"\b\(?\d{3}\)?[ -]?\d{3}[ -]?\d{4}\b")


def redact(text: str) -> str:
    return PHONE.sub("[PHONE]", CARD.sub("[CARD]", text))


class PolicyError(Exception):
    pass


@dataclass
class Call:
    pms: object                      # httpx.Client-like bound to the PMS
    max_tool_calls: int = 6
    transcript: list = field(default_factory=list)
    tool_calls: int = 0
    confirmed: bool = False          # set only from a caller utterance, never by the model
    pending: dict | None = None
    escalated: bool = False
    idem: str = field(default_factory=lambda: uuid.uuid4().hex)

    def hear(self, utterance: str):
        self.transcript.append(("caller", redact(utterance)))
        # explicit-yes detection happens on the caller's words, not on anything the model says
        self.confirmed = bool(self.pending) and bool(re.fullmatch(r"\s*(yes|yeah|yep|confirm(ed)?|that'?s right|please do)\W*", utterance, re.I))

    def say(self, text: str):
        self.transcript.append(("agent", redact(text)))

    def run_tool(self, name: str, args: dict) -> dict:
        if self.tool_calls >= self.max_tool_calls:
            raise PolicyError("tool budget exhausted")
        self.tool_calls += 1
        if name == "transfer_to_human":
            self.escalated = True
            return {"transferred": True}
        if name in MUTATING:
            if not (self.confirmed and self.pending and self.pending["name"] == name and self.pending["args"] == args):
                self.pending = {"name": name, "args": args}   # model must read back exactly these args and wait for a yes
                raise PolicyError("confirmation required")
            self.confirmed = False; self.pending = None
        if name == "check_availability":
            r = self.pms.get("/availability", params=args)
        elif name == "create_reservation":
            r = self.pms.post("/reservations", json={**args, "idempotency_key": self.idem})
        elif name == "cancel_reservation":
            r = self.pms.delete(f"/reservations/{args['reservation_id']}")
        else:
            raise PolicyError(f"unknown tool {name}")
        if r.status_code >= 400:
            return {"error": r.json().get("detail", r.status_code)}
        return r.json()


def run_call(model, call: Call, caller_turns: list[str]):
    """model(call, last_utterance) -> list of actions [("say", text) | ("tool", name, args)]; policy errors go back to the model."""
    for utterance in caller_turns:
        call.hear(utterance)
        feedback = None
        for _ in range(4):
            progressed = False
            for act in model(call, utterance, feedback):      # run every action the model proposed this step, in order
                if act[0] == "say":
                    call.say(act[1]); progressed = True
                else:
                    try:
                        feedback = {"tool": act[1], "result": call.run_tool(act[1], act[2])}
                    except PolicyError as e:
                        feedback = {"tool": act[1], "policy_error": str(e)}
                        break                                 # policy errors go straight back to the model
            if progressed or call.escalated:
                break
    return call
