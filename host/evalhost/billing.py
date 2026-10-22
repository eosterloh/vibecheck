"""Plan limits and Stripe signature checks. No charge is made unless Stripe keys exist, and this process never charges."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

from .config import NotConfigured
from .state import OrgUsage

PLANS: dict[str, tuple[int, int, float]] = {
    # name -> (usd per month, pull-request runs, budget cap usd)
    "free": (0, 50, 5.0),
    "team": (49, 500, 100.0),
    "scale": (199, 5000, 1000.0),
}


@dataclass(frozen=True)
class Plan:
    name: str
    price_usd: int
    pr_runs: int
    budget_usd: float


def plan(name: str) -> Plan:
    price, runs, budget = PLANS[name]
    return Plan(name, price, runs, budget)


def allow_pr_run(usage: OrgUsage) -> str | None:
    """None when the org may run. Otherwise the exact sentence to put on the pull request."""
    chosen = plan(usage.plan if usage.plan in PLANS else "free")
    if usage.pr_runs >= chosen.pr_runs:
        return (
            f"The {chosen.name} plan includes {chosen.pr_runs} pull request runs. "
            "This pull request is over that limit, so it was not scored. This is not a pass."
        )
    if usage.spend_usd >= chosen.budget_usd:
        return (
            f"The {chosen.name} plan budget cap is ${chosen.budget_usd:.0f}. "
            "It has been reached, so this pull request was not scored. This is not a pass."
        )
    return None


def over_budget(spent_usd: float, cost_usd: float, cap_usd: float) -> bool:
    return spent_usd + cost_usd > cap_usd


def verify_stripe_signature(
    payload: bytes, header: str | None, secret: str, *, now: int | None = None
) -> bool:
    if not header or not secret:
        return False
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    timestamp = parts.get("t")
    signature = parts.get("v1")
    if not timestamp or not signature:
        return False
    current = int(time.time()) if now is None else now
    try:
        if abs(current - int(timestamp)) > 300:
            return False
    except ValueError:
        return False
    signed = f"{timestamp}.".encode() + payload
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def plan_from_event(event: dict[str, object]) -> str | None:
    if event.get("type") != "checkout.session.completed":
        return None
    data = event.get("data")
    if not isinstance(data, dict):
        return None
    obj = data.get("object")
    if not isinstance(obj, dict):
        return None
    metadata = obj.get("metadata")
    if not isinstance(metadata, dict):
        return None
    name = metadata.get("plan")
    if isinstance(name, str) and name in PLANS:
        return name
    return None


def checkout_url(
    plan_name: str,
    *,
    repo: str,
    success_url: str,
    cancel_url: str,
    client: object | None = None,
) -> str:
    """Create a Stripe Checkout Session. No key means no request and no charge."""
    if plan_name not in PLANS:
        raise ValueError(f"unknown plan {plan_name}")
    secret = os.environ.get("STRIPE_SECRET_KEY")
    price = os.environ.get(f"STRIPE_PRICE_{plan_name.upper()}")
    if not secret:
        raise NotConfigured(
            "STRIPE_SECRET_KEY is not set, so checkout is not available. See SETUP.md. No charge was attempted."
        )
    if not price:
        raise NotConfigured(
            f"STRIPE_PRICE_{plan_name.upper()} is not set. Create the price in Stripe test mode. See SETUP.md."
        )
    import httpx

    owns = client is None
    http = client if isinstance(client, httpx.Client) else httpx.Client(timeout=30.0)
    try:
        response = http.post(
            "https://api.stripe.com/v1/checkout/sessions",
            auth=(secret, ""),
            data={
                "mode": "subscription",
                "success_url": success_url,
                "cancel_url": cancel_url,
                "line_items[0][price]": price,
                "line_items[0][quantity]": "1",
                "metadata[plan]": plan_name,
                "metadata[repo]": repo,
            },
        )
    finally:
        if owns:
            http.close()
    if response.status_code >= 400:
        raise RuntimeError(f"Stripe checkout failed: {response.status_code}")
    url = response.json().get("url")
    if not isinstance(url, str) or not url:
        raise RuntimeError("Stripe did not return a checkout URL")
    return url
