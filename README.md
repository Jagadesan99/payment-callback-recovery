# Payment callback recovery

A shopper sees a charge, but the store still shows an unpaid order. Support wants a retry button. What should it retry?

This local sandbox resends an **order confirmation** to a simulated merchant. It never charges a card. The operator sees the gateway timeline and the reason a case is eligible or blocked. All eight sample orders are fictional.

![Order investigation with a gateway timeline and operator approval](preview.png)

## Try the failure in two minutes

With Python 3.12, from the project folder in a fresh virtual environment:

~~~sh
python -m pip install -r requirements.txt
python -m uvicorn app:create_app --factory --port 8000
~~~

Open [the desk](http://127.0.0.1:8000/). Data persists in two local SQLite databases in state/. Start from a new working directory for a fresh exercise.

1. Open ORD-1043. The merchant expects INR 3,250 and the capture shows INR 3,200. Retry is unavailable. The API enforces the same check.
2. Pick ORD-1042, tick **Simulate a lost response** and approve. The merchant commits its update and returns a simulated 504. The operator sees an unknown outcome.
3. Retry from the refreshed view. The merchant recognizes the existing confirmation and returns the original outcome as a duplicate. The log shows two attempts, while the merchant database holds one receipt.
4. Filter by Delivered. Reload the browser to verify the result survives a refresh.

An optional Docker build is provided for local use. Bind to loopback only. Use a named volume at /desk/state for persistence.

~~~sh
docker build -t callback-desk .
docker run --rm -p 127.0.0.1:8000:8000 -v desk-data:/desk/state callback-desk
~~~

## What happens behind the screen

| Boundary | Contract |
|---|---|
| Merchant intake | Import [orders.csv](orders.csv) on first start. All orders start without a receipt. Amounts use integer minor units. |
| Gateway intake | [events.json](events.json) seeds the event log. POST /events accepts one event. Identical IDs and facts are no-ops. Changed facts for the same ID return 409. |
| Review | [ledger.py](ledger.py) sorts by event time and evaluates the full history. A reversal, refund, failed attempt, second capture or value mismatch requires investigation. |
| Delivery | [app.py](app.py) verifies the reviewed revision in a write transaction and records the attempt before delivery. HTTPX connects to [merchant.py](merchant.py) through an in-process ASGI transport. |
| Receipt | The merchant uses the order as its idempotency key. Reusing a key with a different capture or amount causes a conflict. |

Open [API docs](http://127.0.0.1:8000/docs) and submit the following event after reviewing ORD-1048 in another tab. Approve from the old tab to see the stale review rejected.

~~~json
{"event_id":"late-reversal","order_id":"ORD-1048","time":"2026-06-03T09:25:00Z","kind":"reversed","amount":172000,"currency":"INR"}
~~~

## Verification

~~~sh
python -m unittest -v
python -m pip install playwright
python -m playwright install chromium
python browser_test.py
~~~

The first command checks state transitions, conflicting IDs, concurrent approvals, restart after an unknown response and more. The optional browser test uses temporary files and regenerates the screenshot. Override CHROMIUM_PATH only for a custom local Chromium binary.

## Pilot handoff

The assumption to validate first is whether the merchant supports one full capture per order and remembers delivery keys. A store with split captures needs a different key and fulfillment policy. If the receiver lacks idempotency, keep the console read-only.

Start a pilot with read-only shadow traffic. Compare recommendations with manual decisions and track incorrect eligibility, duplicate merchant effects and time to resolve each case. Stop writes on any duplicate effect or unexplained mismatch. Preserve the log for review. Disabling retries cannot undo a delivered confirmation.

This demo omits identity management, authenticated event sources and external network calls. An event arriving after approval can change the order's status while delivery is in flight. A live receiver would need to verify current order state before fulfillment. A process failure after recording an attempt leaves it unconfirmed for manual review. Keep the sandbox local and use fictional data only.
