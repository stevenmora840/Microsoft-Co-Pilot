"""Claude-powered Polymarket betting agent.

Flow:
  1. Fetch active markets from Polymarket CLOB API.
  2. Send market data to Claude (Opus 4.6 with adaptive thinking).
  3. Claude returns structured bet recommendations.
  4. Apply risk guardrails (max bet size, daily spend cap, min edge).
  5. Execute approved bets via the CLOB API.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import anthropic
from py_clob_client.client import ClobClient
from py_clob_client import OrderArgs, OrderType

import config
from market_fetcher import Market, fetch_active_markets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class BetRecommendation:
    condition_id: str
    question: str
    side: str          # "YES" or "NO"
    token_id: str
    size_usd: float    # how much USDC to spend
    limit_price: float # price (0-1) we're willing to pay
    rationale: str
    confidence: float  # 0-1


@dataclass
class DailyBudget:
    date: str = field(default_factory=lambda: date.today().isoformat())
    spent: float = 0.0

    def remaining(self) -> float:
        return max(0.0, config.MAX_DAILY_SPEND - self.spent)

    def record(self, amount: float) -> None:
        self.spent += amount


# ---------------------------------------------------------------------------
# Claude analysis
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are an expert prediction-market analyst and trader.
Your job is to identify mispriced markets on Polymarket and recommend bets
that have a positive expected value.

You will receive a JSON list of active markets. Each market has:
- question: the event being predicted
- end_date: when the market resolves
- yes_mid: current market-implied probability for YES (0 to 1)
- yes_bid / yes_ask: best bid and ask for the YES outcome
- spread: bid-ask spread (lower is better)
- volume_usd: total trading volume

For each market you find compelling, output a JSON object:
{
  "condition_id": "<id>",
  "question": "<question>",
  "side": "YES" or "NO",
  "fair_value": <your estimated true probability 0-1>,
  "size_usd": <suggested bet in USDC, max 10>,
  "rationale": "<1-2 sentences>",
  "confidence": <0.0 to 1.0>
}

Rules:
- Only recommend bets where |fair_value - market_price| >= 0.05 (5% edge).
- Prefer markets with volume > $10,000 (more liquid).
- Prefer markets resolving within 30 days.
- Recommend at most 3 bets per session.
- If no markets are compelling, return an empty array.

Respond ONLY with a valid JSON array of recommendation objects (or [])."""


def ask_claude(markets: list[Market]) -> list[BetRecommendation]:
    """Ask Claude to analyse markets and return bet recommendations."""
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    market_data = [m.to_dict() for m in markets]
    user_msg = json.dumps(market_data, indent=2)

    log.info("Sending %d markets to Claude for analysis...", len(markets))

    with client.messages.stream(
        model="claude-opus-4-6",
        max_tokens=4096,
        thinking={"type": "adaptive"},
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    ) as stream:
        response = stream.get_final_message()

    raw = next(
        (b.text for b in response.content if b.type == "text"),
        "[]",
    )

    try:
        items: list[dict] = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("Claude returned non-JSON: %s", raw[:200])
        return []

    recommendations: list[BetRecommendation] = []
    for item in items:
        # Resolve token_id from matching market
        mkt = next((m for m in markets if m.condition_id == item.get("condition_id")), None)
        if not mkt:
            continue

        side = item.get("side", "YES").upper()
        if side == "YES":
            token_id = mkt.token_ids[0] if mkt.token_ids else ""
            limit_price = mkt.best_ask  # buying YES → pay the ask
        else:
            token_id = mkt.token_ids[1] if len(mkt.token_ids) > 1 else ""
            limit_price = 1.0 - mkt.best_bid  # buying NO

        recommendations.append(BetRecommendation(
            condition_id=item["condition_id"],
            question=item.get("question", mkt.question),
            side=side,
            token_id=token_id,
            size_usd=float(item.get("size_usd", 1.0)),
            limit_price=round(limit_price, 4),
            rationale=item.get("rationale", ""),
            confidence=float(item.get("confidence", 0.5)),
        ))

    return recommendations


# ---------------------------------------------------------------------------
# Risk guardrails
# ---------------------------------------------------------------------------

def apply_guardrails(
    rec: BetRecommendation,
    budget: DailyBudget,
) -> tuple[bool, str]:
    """Return (approved, reason)."""
    if budget.remaining() <= 0:
        return False, "daily budget exhausted"

    size = min(rec.size_usd, config.MAX_BET_SIZE, budget.remaining())
    if size < 0.50:
        return False, "effective size too small after capping"

    rec.size_usd = size  # mutate to capped value

    edge = abs(rec.confidence - rec.limit_price)
    if edge < config.MIN_EDGE:
        return False, f"edge {edge:.2%} < minimum {config.MIN_EDGE:.2%}"

    if not rec.token_id:
        return False, "no token_id resolved"

    return True, "ok"


# ---------------------------------------------------------------------------
# Order execution
# ---------------------------------------------------------------------------

def execute_bet(clob: ClobClient, rec: BetRecommendation) -> dict[str, Any]:
    """Place a limit order on Polymarket. Returns the order response."""
    order_args = OrderArgs(
        token_id=rec.token_id,
        price=rec.limit_price,
        size=rec.size_usd,
    )
    signed_order = clob.create_order(order_args)
    resp = clob.post_order(signed_order, OrderType.GTC)
    return resp


# ---------------------------------------------------------------------------
# Main agent loop
# ---------------------------------------------------------------------------

def run(dry_run: bool = False) -> None:
    """Run one betting session."""
    if not config.PRIVATE_KEY:
        raise ValueError("PRIVATE_KEY not set in environment")
    if not config.ANTHROPIC_API_KEY:
        raise ValueError("ANTHROPIC_API_KEY not set in environment")

    clob = ClobClient(
        host=config.POLYMARKET_HOST,
        chain_id=config.POLYGON_CHAIN_ID,
        key=config.PRIVATE_KEY,
    )

    budget = DailyBudget()
    log.info("Session start — daily budget remaining: $%.2f", budget.remaining())

    # 1. Fetch markets
    markets = fetch_active_markets(clob, limit=30)
    log.info("Fetched %d active markets", len(markets))
    if not markets:
        log.warning("No markets returned — exiting.")
        return

    # 2. Ask Claude
    recommendations = ask_claude(markets)
    log.info("Claude recommended %d bets", len(recommendations))

    if not recommendations:
        log.info("No bets recommended this session.")
        return

    # 3. Guardrails + execution
    for rec in recommendations:
        approved, reason = apply_guardrails(rec, budget)
        if not approved:
            log.info("SKIPPED  [%s] %s — %s", rec.side, rec.question[:60], reason)
            continue

        log.info(
            "BET %s $%.2f @ %.4f  [%s]\n  Rationale: %s",
            rec.side, rec.size_usd, rec.limit_price, rec.question[:70], rec.rationale,
        )

        if dry_run:
            log.info("  (dry-run — not submitted)")
            budget.record(rec.size_usd)
            continue

        try:
            resp = execute_bet(clob, rec)
            log.info("  Order response: %s", resp)
            budget.record(rec.size_usd)
        except Exception as exc:
            log.error("  Order failed: %s", exc)

    log.info("Session end — spent $%.2f today", budget.spent)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Polymarket AI betting agent")
    parser.add_argument("--dry-run", action="store_true", help="Analyse but don't place orders")
    args = parser.parse_args()

    run(dry_run=args.dry_run)
