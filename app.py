"""Run with python -m uvicorn app:create_app --factory."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
import httpx
from pydantic import BaseModel, ConfigDict, Field

from ledger import Event, ROOT, ingest, initialize, inspect
from merchant import receiver


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    simulate_loss: bool = False


@contextmanager
def connection(path, write=False):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def create_app(folder=Path("state")):
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / "desk.db"
    with connection(path) as db:
        initialize(db)
    shop = receiver(folder / "merchant.db")
    app = FastAPI(title="Payment callback recovery")

    @app.get("/")
    def home():
        return FileResponse(ROOT / "index.html")

    @app.get("/orders")
    def orders():
        with connection(path) as db:
            return [inspect(db, row["id"]) for row in db.execute("SELECT id FROM orders ORDER BY id")]

    @app.post("/events")
    def add(event: Event):
        try:
            with connection(path, write=True) as db:
                return {"inserted": ingest(db, event)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/orders/{order_id}/retry")
    async def retry(order_id: str, approval: Approval):
        with connection(path, write=True) as db:
            try:
                case = inspect(db, order_id)
            except KeyError:
                raise HTTPException(404, "Unknown order")
            if case["revision"] != approval.revision or case["status"] != "Ready":
                raise HTTPException(409, "Order changed or blocked. Refresh and review.")
            capture = next(e for e in case["events"] if e["kind"] == "captured")
            db.execute("INSERT INTO attempts(order_id,event_id,outcome) VALUES (?,?,?)",
                       (order_id, capture["id"], "unconfirmed"))
            attempt = db.execute("SELECT last_insert_rowid()").fetchone()[0]

        # Release the database before making the call. Concurrent resends use the same key.
        payload = dict(order_id=order_id, capture_id=capture["id"],
                       amount=case["amount"], currency=case["currency"])
        headers = {"Idempotency-Key": "confirm/" + order_id,
                   "Simulate-Loss": str(approval.simulate_loss)}
        transport = httpx.ASGITransport(app=shop)
        async with httpx.AsyncClient(transport=transport, base_url="http://merchant.test") as client:
            response = await client.post("/confirm", headers=headers, json=payload)
        outcome = response.json()["outcome"] if response.status_code == 200 else "unconfirmed"
        if response.status_code == 409:
            outcome = "conflict"
        with connection(path, write=True) as db:
            db.execute("UPDATE attempts SET outcome=? WHERE rowid=?", (outcome, attempt))
            return inspect(db, order_id)

    return app
