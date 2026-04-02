# Polymarket Betting Agent

Claude-powered agent that browses Polymarket, analyses prediction markets,
and places bets where it finds positive expected value.

## Architecture

```
run agent.py
  ├── market_fetcher.py  — pulls active markets from Polymarket CLOB API
  ├── agent.py           — sends market data to Claude Opus 4.6 (adaptive thinking)
  │                        receives structured bet recommendations
  │                        applies risk guardrails
  │                        executes limit orders via CLOB API
  └── config.py          — reads .env settings
```

## Setup

### 1. Polygon wallet with USDC

You need a Polygon wallet funded with USDC (the collateral on Polymarket).

- Create a wallet (MetaMask or any EVM wallet)
- Bridge USDC to Polygon via https://wallet.polygon.technology
- Export the private key

### 2. Polymarket approval

- Go to https://polymarket.com and connect your wallet
- Accept terms and approve the CLOB contract to spend your USDC

### 3. Environment variables

```bash
cp .env.example .env
# edit .env and fill in:
#   PRIVATE_KEY       — your Polygon wallet private key (0x...)
#   ANTHROPIC_API_KEY — your Anthropic API key
#   MAX_BET_SIZE      — max USDC per individual bet (default: 10)
#   MAX_DAILY_SPEND   — total USDC cap per day (default: 100)
#   MIN_EDGE          — minimum edge to bet (default: 0.05 = 5%)
```

### 4. Install dependencies

```bash
pip install py-clob-client anthropic python-dotenv
```

## Usage

```bash
# Dry run — analyse markets, print recommendations, don't place orders
python agent.py --dry-run

# Live mode — place real bets
python agent.py
```

## Risk controls

| Control | Default | Description |
|---------|---------|-------------|
| `MAX_BET_SIZE` | $10 USDC | Hard cap per order |
| `MAX_DAILY_SPEND` | $100 USDC | Daily budget; stops when reached |
| `MIN_EDGE` | 5% | Only bets where Claude's fair value differs from market by ≥5% |
| Max bets/session | 3 | Claude recommends at most 3 bets per run |

All orders are GTC limit orders at the current ask price — they will only fill
if the market moves to your price or better.

## How it works

1. **Market fetch** — pulls up to 30 active markets sorted by volume from
   `https://clob.polymarket.com`

2. **Claude analysis** — sends market data (question, date, price, volume) to
   Claude Opus 4.6 with adaptive thinking enabled. Claude estimates true
   probabilities and identifies mispriced markets.

3. **Guardrails** — each recommendation is checked against bet-size caps,
   daily budget, and minimum edge before execution.

4. **Execution** — approved bets are submitted as signed GTC limit orders
   via the py-clob-client library.
