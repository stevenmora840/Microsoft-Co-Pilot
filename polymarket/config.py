import os
from dotenv import load_dotenv

load_dotenv()

POLYMARKET_HOST = "https://clob.polymarket.com"
POLYGON_CHAIN_ID = 137

PRIVATE_KEY = os.environ.get("PRIVATE_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

MAX_BET_SIZE = float(os.environ.get("MAX_BET_SIZE", "10.0"))
MAX_DAILY_SPEND = float(os.environ.get("MAX_DAILY_SPEND", "100.0"))
MIN_EDGE = float(os.environ.get("MIN_EDGE", "0.05"))
