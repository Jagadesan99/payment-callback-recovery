"""Immutable gateway observations and a conservative single-capture policy."""
import csv
from datetime import timezone
import json
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

ROOT = Path(__file__).parent


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(pattern=r"^ORD-[0-9]{4,10}$")
    amount: int = Field(strict=True, gt=0, le=10**10)
    currency: Literal["INR", "USD"]


class Event(Order):
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    kind: Literal["authorized", "captured", "reversed", "refunded", "failed"]
    time: AwareDatetime


def ingest(db, event):
    data = (event.event_id, event.order_id, event.kind, event.amount, event.currency,
            event.time.astimezone(timezone.utc).isoformat(timespec="microseconds"))
    existing = db.execute("SELECT * FROM events WHERE id=?", (event.event_id,)).fetchone()
    if existing:
        if tuple(existing) != data:
            raise ValueError("Conflicting facts for this event ID")
        return False
    if not db.execute("SELECT 1 FROM orders WHERE id=?", (event.order_id,)).fetchone():
        raise ValueError("Import the merchant order first")
    db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)", data)
    return True


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, amount INTEGER, currency TEXT);
        CREATE TABLE IF NOT EXISTS events(
            id TEXT PRIMARY KEY, order_id TEXT, kind TEXT, amount INTEGER, currency TEXT, time TEXT
        );
        CREATE INDEX IF NOT EXISTS timeline ON events(order_id,time);
        CREATE TABLE IF NOT EXISTS attempts(
            order_id TEXT, event_id TEXT, outcome TEXT, time TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    if db.execute("SELECT count(*) FROM orders").fetchone()[0]:
        return
    with (ROOT / "orders.csv").open(newline="") as source:
        for row in csv.DictReader(source):
            order = Order(**{**row, "amount": int(row["amount"])})
            db.execute("INSERT INTO orders VALUES (?,?,?)",
                       (order.order_id, order.amount, order.currency))
    for row in json.loads((ROOT / "events.json").read_text()):
        ingest(db, Event(**row))


def decision(order, events, attempts):
    kinds = {e["kind"] for e in events}
    captures = [e for e in events if e["kind"] == "captured"]
    if kinds & {"reversed", "refunded", "failed"}:
        return "Hold", "Conflicting event", "Check reversals, failures or refunds with the gateway."
    if len(captures) > 1:
        return "Hold", "Multiple captures", "Escalate both capture IDs to the payments team."
    if any((e["amount"], e["currency"]) != (order["amount"], order["currency"]) for e in events):
        return "Hold", "Value mismatch", "Compare the amount and currency against the merchant order."
    if not captures:
        return "Waiting", "No capture", "Wait for a capture. An authorization alone is insufficient."
    if any(a["outcome"] == "conflict" for a in attempts):
        return "Hold", "Merchant conflict", "Reconcile the existing merchant receipt before proceeding."
    if any(a["outcome"] in ("applied", "duplicate") for a in attempts):
        return "Delivered", "Confirmed", "The merchant acknowledged the order update."
    if attempts:
        return "Ready", "Receipt unknown", "Retry with the same key. The first update may have succeeded."
    return "Ready", "Missing receipt", "One matching capture. Retry only the order confirmation."


def inspect(db, order_id):
    row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise KeyError(order_id)
    events = [dict(r) for r in db.execute(
        "SELECT * FROM events WHERE order_id=? ORDER BY time,id", (order_id,))]
    attempts = [dict(r) for r in db.execute(
        "SELECT * FROM attempts WHERE order_id=? ORDER BY rowid", (order_id,))]
    status, reason, next_step = decision(row, events, attempts)
    return dict(row, events=events, attempts=attempts, status=status, reason=reason,
                next_step=next_step, revision=len(events)+len(attempts))
