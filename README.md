# hotel-desk-agent

[![CI](https://github.com/iwang-1/hotel-desk-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/iwang-1/hotel-desk-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A call-handling agent harness for a hotel front desk, plus a mock property-management system (PMS) it integrates with.

## What's inside

- **PMS (`pms.py`, FastAPI + SQLite)** - per-night room inventory, atomic check-and-reserve (two callers can't take the last room), per-night overlap handling (a stay may start on another's checkout day), idempotent `POST /reservations`, cancellation that returns inventory.
  Endpoints: `GET /availability`, `POST /reservations`, `DELETE /reservations/{id}`; unknown room types and stays outside 1 to 30 nights are rejected. Build the app with `create_pms(inventory)`.
- **Agent harness (`agent.py`)** - the model proposes `say` / `tool` actions; the harness enforces policy regardless of model behaviour: mutating tools (`create_reservation`, `cancel_reservation`) run only after the *caller's* explicit "yes" to a read-back of the exact arguments (single-use; changed arguments are rejected), a per-call tool-call budget, escalation via `transfer_to_human`, and card-number/phone redaction in transcripts. Policy errors are returned to the model as feedback.
- **Dialog policy (`rule_model.py`)** - a small rule-based slot-filling model (room type, date, nights, name; confirmation number for cancellations) behind the same interface a chat model would use.

## Run the tests

```sh
python -m venv .venv && .venv/bin/pip install fastapi httpx pytest && .venv/bin/python -m pytest     # 7 tests
```

Tests cover a full booking call with read-back confirmation, a model that tries to book without a yes, sold-out last room then cancel-frees-it, overlapping stays, idempotent retries, escalation, tool budget and redaction.

## Scope and limits
Everything is text-in/text-out against a mock PMS. **No LLM, speech, telephony or real hotel-system integration is included**: the shipped dialog policy is rule-based, so this shows the integration and safety harness rather than model quality. No real hotels, guests or calls; card handling is redaction only (no payments).
