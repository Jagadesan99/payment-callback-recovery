"""Mock receiving API. One merchant effect per order, even if a receipt is lost."""
from contextlib import closing
import sqlite3

from fastapi import FastAPI, Header, HTTPException

from ledger import Order


class Confirmation(Order):
    capture_id: str


def receiver(path):
    app = FastAPI()
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS receipts(
            order_id TEXT PRIMARY KEY, capture_id TEXT UNIQUE, amount INTEGER, currency TEXT
        )""")

    @app.post("/confirm")
    def confirm(body: Confirmation, idempotency_key: str = Header(),
                simulate_loss: bool = Header(False)):
        if idempotency_key != "confirm/" + body.order_id:
            raise HTTPException(400, "Unexpected delivery key")
        args = (body.order_id, body.capture_id, body.amount, body.currency)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM receipts WHERE order_id=? OR capture_id=?",
                                  args[:2]).fetchone()
            if previous:
                if previous != args:
                    raise HTTPException(409, "Key reused for a different payload")
                return {"outcome": "duplicate"}
            db.execute("INSERT INTO receipts VALUES (?,?,?,?)", args)
        # Inject a gateway error only after the merchant transaction commits.
        if simulate_loss:
            raise HTTPException(504, "Receipt lost after commit")
        return {"outcome": "applied"}

    return app
