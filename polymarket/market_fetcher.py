"""Fetch and filter active Polymarket markets."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from py_clob_client.client import ClobClient

from config import POLYMARKET_HOST


@dataclass
class Market:
    condition_id: str
    question: str
    outcomes: list[str]
    token_ids: list[str]
    end_date: str
    volume: float
    best_bid: float  # best YES bid price (0-1)
    best_ask: float  # best YES ask price (0-1)
    mid: float       # midpoint price (0-1)
    active: bool

    def implied_prob(self) -> float:
        """Midpoint price as implied probability."""
        return self.mid

    def spread(self) -> float:
        return self.best_ask - self.best_bid

    def to_dict(self) -> dict:
        return {
            "condition_id": self.condition_id,
            "question": self.question,
            "outcomes": self.outcomes,
            "end_date": self.end_date,
            "volume_usd": self.volume,
            "yes_bid": round(self.best_bid, 4),
            "yes_ask": round(self.best_ask, 4),
            "yes_mid": round(self.mid, 4),
            "spread": round(self.spread(), 4),
        }


def fetch_active_markets(client: ClobClient, limit: int = 20) -> list[Market]:
    """Return up to `limit` active binary markets sorted by volume."""
    raw = client.get_markets(next_cursor="")
    items: list[dict] = raw.get("data", []) if isinstance(raw, dict) else raw

    markets: list[Market] = []
    for item in items:
        try:
            market = _parse_market(client, item)
            if market and market.active:
                markets.append(market)
        except Exception:
            continue

    markets.sort(key=lambda m: m.volume, reverse=True)
    return markets[:limit]


def _parse_market(client: ClobClient, item: dict) -> Market | None:
    tokens = item.get("tokens", [])
    if len(tokens) < 2:
        return None

    yes_token = next((t for t in tokens if t.get("outcome", "").upper() == "YES"), tokens[0])
    no_token = next((t for t in tokens if t.get("outcome", "").upper() == "NO"), tokens[1])

    token_id = yes_token.get("token_id", "")
    if not token_id:
        return None

    try:
        book = client.get_order_book(token_id)
        bids = book.bids or []
        asks = book.asks or []
        best_bid = float(bids[0].price) if bids else 0.0
        best_ask = float(asks[0].price) if asks else 1.0
        mid = (best_bid + best_ask) / 2
    except Exception:
        mid = float(yes_token.get("price", 0.5))
        best_bid = mid - 0.02
        best_ask = mid + 0.02

    return Market(
        condition_id=item.get("condition_id", ""),
        question=item.get("question", ""),
        outcomes=[t.get("outcome", "") for t in tokens],
        token_ids=[t.get("token_id", "") for t in tokens],
        end_date=item.get("end_date_iso", "unknown"),
        volume=float(item.get("volume", 0)),
        best_bid=best_bid,
        best_ask=best_ask,
        mid=mid,
        active=item.get("active", False) and not item.get("closed", True),
    )
