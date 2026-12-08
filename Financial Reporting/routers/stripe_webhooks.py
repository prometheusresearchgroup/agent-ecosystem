"""
Stripe Webhook Router — Days End (DengJen) Revenue Ingestion
Port: 8091  (part of Financial Reporting service)
Endpoint: POST /webhooks/stripe/dengjen

Stripe calls this URL on each payment event.
Configure in Stripe Dashboard → Developers → Webhooks → Add endpoint.

Events handled:
  checkout.session.completed   — Days End game purchase / DLC
  payment_intent.succeeded     — direct charge (fallback path)
  invoice.payment_succeeded    — subscription renewal (future)

On success:
  1. Records revenue in dengjen.db via double-entry (record_revenue)
  2. Immediately records 20% inter-company payable → wiggleworm (PENDING)
  3. Posts to Approval Hub so Jonathan sees real-time revenue notifications

Environment:
  STRIPE_WEBHOOK_SECRET  — from Stripe Dashboard (whsec_...)
  STRIPE_API_KEY         — Stripe secret key (sk_live_... or sk_test_...)
  FINANCIAL_BEARER_TOKEN — for inter-service call to self (same service)

Setup:
  1. Set STRIPE_WEBHOOK_SECRET in Productivity Tools/.env
  2. Set Stripe webhook URL to: https://<your-domain>/webhooks/stripe/dengjen
     (or use Stripe CLI for local testing: stripe listen --forward-to localhost:8091/webhooks/stripe/dengjen)
  3. Select events: checkout.session.completed, payment_intent.succeeded
"""
import hashlib
import hmac
import json
import logging
import os
import urllib.request
from datetime import date, datetime, timezone
from typing import Optional

import stripe
from fastapi import APIRouter, HTTPException, Request, Response

from db.session import get_session
from db.schema import IntercompanyTransaction, IntercompanyType, IntercompanyStatus
from services.double_entry import record_revenue

logger = logging.getLogger("financial_reporting")

# Living Memory integration
try:
    import sys
    _pt = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _pt not in sys.path:
        sys.path.insert(0, _pt)
    from memory.client import MemoryClient
    _mc = MemoryClient("financial_reporting")
except Exception:
    _mc = None

router = APIRouter()

REVENUE_SHARE_RATE = float(os.getenv("REVENUE_SHARE_RATE", "0.20"))
DENGJEN_ENTITY = "dengjen"
PARENT_ENTITY = "wiggleworm"
APPROVAL_HUB_URL = "http://localhost:8096/propose"


def _stripe_secret() -> str:
    return os.getenv("STRIPE_WEBHOOK_SECRET", "")


def _verify_stripe_signature(payload: bytes, sig_header: str, secret: str) -> bool:
    """Verify Stripe webhook signature (HMAC-SHA256)."""
    if not secret:
        return True  # No secret configured — allow in dev/test mode

    try:
        # Stripe signature format: t=<timestamp>,v1=<signature>
        parts = {k: v for k, v in (p.split("=", 1) for p in sig_header.split(","))}
        timestamp = parts.get("t", "")
        signature = parts.get("v1", "")
        signed_payload = f"{timestamp}.{payload.decode('utf-8')}".encode()
        expected = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)
    except Exception:
        return False


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _record_dengjen_revenue(amount_cents: int, description: str, reference: str) -> dict:
    """Write revenue entry to dengjen.db. Returns journal entry info."""
    amount = amount_cents / 100.0
    session = get_session(DENGJEN_ENTITY)
    try:
        entry = record_revenue(
            session=session,
            entity=DENGJEN_ENTITY,
            amount=amount,
            description=description,
            entry_date=_today(),
            cash=True,
            revenue_account_code="4000",
            cash_account_code="1000",
            created_by="stripe_webhook",
        )
        return {"journal_entry_id": entry.id, "amount": amount, "entity": DENGJEN_ENTITY}
    except Exception as e:
        session.rollback()
        raise
    finally:
        session.close()


def _record_intercompany_payable(amount: float, description: str) -> dict:
    """
    Immediately record the 20% inter-company payable from dengjen → wiggleworm.
    Status = PENDING (Jonathan batch-approves monthly via /intercompany/revenue_sharing/approve).
    """
    share = round(amount * REVENUE_SHARE_RATE, 2)
    if share <= 0:
        return {"skipped": True, "reason": "amount too small"}
    session = get_session(DENGJEN_ENTITY)
    try:
        txn = IntercompanyTransaction(
            from_entity=DENGJEN_ENTITY,
            to_entity=PARENT_ENTITY,
            date=_today(),
            amount=share,
            description=description,
            type=IntercompanyType.REVENUE_SHARE,
            status=IntercompanyStatus.PENDING,
        )
        session.add(txn)
        session.commit()
        return {"intercompany_id": txn.id, "share_amount": share, "status": "PENDING"}
    except Exception as e:
        session.rollback()
        raise
    finally:
        session.close()


def _notify_approval_hub(amount: float, stripe_event_type: str,
                          description: str, stripe_id: str):
    """Fire-and-forget notification to Approval Hub (informational — no action required)."""
    draft = json.dumps({
        "type": "stripe_revenue",
        "entity": DENGJEN_ENTITY,
        "event": stripe_event_type,
        "stripe_id": stripe_id,
        "amount_usd": amount,
        "description": description,
        "intercompany_payable_usd": round(amount * REVENUE_SHARE_RATE, 2),
        "note": "Revenue recorded automatically. 20% payable queued. No action required unless figures look wrong.",
    })
    payload = json.dumps({
        "entity": DENGJEN_ENTITY,
        "bot_name": "stripe_webhook",
        "output_type": "log",
        "draft_content": draft,
    }).encode()
    try:
        req = urllib.request.Request(
            APPROVAL_HUB_URL, data=payload,
            headers={"Content-Type": "application/json"}, method="POST"
        )
        urllib.request.urlopen(req, timeout=3)
    except Exception:
        pass  # Never fail a webhook response due to hub notification


def _process_event(event_type: str, event_data: dict, stripe_id: str) -> Optional[dict]:
    """
    Route Stripe event to the correct handler.
    Returns result dict or None if event is not relevant.
    """
    obj = event_data.get("object", {})

    if event_type == "checkout.session.completed":
        amount_cents = obj.get("amount_total", 0)
        currency = obj.get("currency", "usd").lower()
        customer_email = obj.get("customer_details", {}).get("email", "unknown")
        metadata = obj.get("metadata", {})
        product = metadata.get("product", "Days End purchase")
        description = f"Days End: {product} — {customer_email} ({currency.upper()})"
        reference = stripe_id

        if currency != "usd":
            # Non-USD: record at face value (currency conversion TODO)
            pass

        rev = _record_dengjen_revenue(amount_cents, description, reference)
        ic = _record_intercompany_payable(rev["amount"], f"20% share — {description}")
        _notify_approval_hub(rev["amount"], event_type, description, stripe_id)
        if _mc:
            try:
                _mc.publish_insight(
                    f"Stripe revenue: ${rev['amount']:.2f} — {description} "
                    f"(IC payable: ${ic.get('share_amount', 0):.2f})",
                    context={"amount": rev["amount"], "event_type": event_type,
                             "ic_share": ic.get("share_amount", 0)},
                    tier="DEPARTMENT", tier_name="wiggleworm_financial", entity="wiggleworm",
                    tags=["revenue", "stripe", "dengjen"],
                )
            except Exception:
                pass
        return {"event": event_type, "revenue": rev, "intercompany": ic}

    elif event_type == "payment_intent.succeeded":
        amount_cents = obj.get("amount", 0)
        description = obj.get("description") or "Direct payment — Days End"
        description = f"Days End: {description}"

        rev = _record_dengjen_revenue(amount_cents, description, stripe_id)
        ic = _record_intercompany_payable(rev["amount"], f"20% share — {description}")
        _notify_approval_hub(rev["amount"], event_type, description, stripe_id)
        return {"event": event_type, "revenue": rev, "intercompany": ic}

    elif event_type == "invoice.payment_succeeded":
        amount_cents = obj.get("amount_paid", 0)
        customer_email = obj.get("customer_email", "unknown")
        period_end = obj.get("period_end")
        description = f"Days End subscription — {customer_email}"

        rev = _record_dengjen_revenue(amount_cents, description, stripe_id)
        ic = _record_intercompany_payable(rev["amount"], f"20% share — {description}")
        _notify_approval_hub(rev["amount"], event_type, description, stripe_id)
        return {"event": event_type, "revenue": rev, "intercompany": ic}

    elif event_type in ("charge.refunded", "charge.dispute.created"):
        # Refund/chargeback: create negative IC payable to reverse the share
        amount_cents = obj.get("amount_refunded", obj.get("amount", 0))
        amount = amount_cents / 100.0
        reason = obj.get("reason", event_type)
        description = f"Refund/chargeback — {reason}"

        # Record negative revenue (reversal)
        session = get_session(DENGJEN_ENTITY)
        try:
            from services.double_entry import record_revenue
            entry = record_revenue(
                session=session,
                entity=DENGJEN_ENTITY,
                amount=-amount,
                description=description,
                entry_date=_today(),
                cash=True,
                revenue_account_code="4000",
                cash_account_code="1000",
                created_by="stripe_webhook_refund",
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        # Negative IC payable (reversal of the 20% share)
        share = round(amount * REVENUE_SHARE_RATE, 2)
        if share > 0:
            refund_session = get_session(DENGJEN_ENTITY)
            try:
                txn = IntercompanyTransaction(
                    from_entity=PARENT_ENTITY,
                    to_entity=DENGJEN_ENTITY,
                    date=_today(),
                    amount=share,
                    description=f"Refund reversal — {description}",
                    type=IntercompanyType.REVENUE_SHARE,
                    status=IntercompanyStatus.PENDING,
                )
                refund_session.add(txn)
                refund_session.commit()
            except Exception:
                refund_session.rollback()
                raise
            finally:
                refund_session.close()

        if _mc:
            try:
                _mc.publish_insight(
                    f"Stripe REFUND: -${amount:.2f} — {description} "
                    f"(IC reversal: -${share:.2f})",
                    context={"amount": -amount, "event_type": event_type},
                    tier="DEPARTMENT", tier_name="wiggleworm_financial",
                    entity="wiggleworm", tags=["refund", "stripe", "dengjen"],
                )
            except Exception:
                pass

        return {"event": event_type, "refund_amount": amount,
                "ic_reversal": share, "stripe_id": stripe_id}

    # Unhandled event type — Stripe expects 200 anyway
    return None


@router.post("/webhooks/stripe/dengjen", include_in_schema=False)
async def stripe_webhook_dengjen(request: Request):
    """
    Stripe webhook endpoint for DengJen / Days End game revenue.
    Must return 200 quickly — Stripe retries on failure.
    """
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    secret = _stripe_secret()

    if secret and not _verify_stripe_signature(payload, sig_header, secret):
        raise HTTPException(400, "Invalid Stripe signature")

    try:
        event = json.loads(payload)
    except json.JSONDecodeError:
        raise HTTPException(400, "Invalid JSON payload")

    event_type = event.get("type", "")
    event_id = event.get("id", "unknown")
    event_data = event.get("data", {})

    result = _process_event(event_type, event_data, event_id)

    if result is None:
        # Unhandled event type — acknowledge receipt
        return Response(
            content=json.dumps({"received": True, "event": event_type, "processed": False}),
            media_type="application/json"
        )

    return {"received": True, "processed": True, **result}


@router.post("/webhooks/stripe/dengjen/test")
def stripe_webhook_test(amount_usd: float = 9.99, product: str = "Days End starter pack"):
    """
    Test endpoint — simulate a Stripe payment without real webhook.
    Only works when STRIPE_WEBHOOK_SECRET is not set (dev/test mode).
    """
    if _stripe_secret():
        raise HTTPException(403, "Test endpoint disabled when STRIPE_WEBHOOK_SECRET is set")

    amount_cents = int(amount_usd * 100)
    description = f"Days End: {product} — test@example.com (USD)"
    rev = _record_dengjen_revenue(amount_cents, description, "test_pi_000000")
    ic = _record_intercompany_payable(rev["amount"], f"20% share — {description}")
    _notify_approval_hub(rev["amount"], "test.payment", description, "test_pi_000000")
    return {"test": True, "revenue": rev, "intercompany": ic}
