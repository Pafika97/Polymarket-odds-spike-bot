import os
import time
import sqlite3
from typing import Dict, List, Tuple
import requests
from dotenv import load_dotenv

CLOB_BASE = "https://clob.polymarket.com"

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
POLL_INTERVAL_SEC = int(os.getenv("POLL_INTERVAL_SEC", "15"))
THRESHOLD_PCT = float(os.getenv("THRESHOLD_PCT", "5.0"))
WINDOW_MIN = int(os.getenv("WINDOW_MIN", "5"))
ONLY_ACTIVE_MARKETS = os.getenv("ONLY_ACTIVE_MARKETS", "true").lower() == "true"
MIN_SPREAD_BPS = int(os.getenv("MINIMUM_TRADEABLE_SPREAD_BPS", "200"))
MAX_MARKETS = int(os.getenv("MAX_MARKETS", "0"))

assert TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env"

DB_PATH = os.path.join(os.path.dirname(__file__), "state.sqlite")
conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()
cur.execute("""
CREATE TABLE IF NOT EXISTS prices(
    asset_id TEXT PRIMARY KEY,
    last_mid REAL,
    last_ts INTEGER,
    window_mid REAL,
    window_ts INTEGER,
    market_slug TEXT,
    question TEXT,
    outcome TEXT,
    condition_id TEXT
)
""")
conn.commit()

def tg_send(text: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send error:", e)

def get_all_markets() -> List[dict]:
    markets: List[dict] = []
    next_cursor = ""
    while True:
        url = f"{CLOB_BASE}/markets"
        params = {}
        if next_cursor != "":
            params["next_cursor"] = next_cursor
        r = requests.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        page = data.get("data", [])
        if ONLY_ACTIVE_MARKETS:
            page = [m for m in page if m.get("active", True) and not m.get("closed", False)]
        markets.extend(page)
        next_cursor = data.get("next_cursor", "LTE=")
        if next_cursor == "LTE=":
            break
        if MAX_MARKETS and len(markets) >= MAX_MARKETS:
            markets = markets[:MAX_MARKETS]
            break
    return markets

def batches(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i+n]

def get_prices_bulk(token_ids: List[str]) -> Dict[str, Dict[str, float]]:
    # Returns {asset_id: {"BUY": price, "SELL": price}} with floats; 0.0 if missing
    out: Dict[str, Dict[str, float]] = {}
    params = []
    for tid in token_ids:
        params.append({"token_id": tid, "side": "BUY"})
        params.append({"token_id": tid, "side": "SELL"})
    for chunk in batches(params, 200):
        r = requests.post(f"{CLOB_BASE}/prices", json={"params": chunk}, timeout=30)
        r.raise_for_status()
        data = r.json() or {}
        for asset_id, sides in data.items():
            d = out.setdefault(asset_id, {"BUY": 0.0, "SELL": 0.0})
            for side, price in sides.items():
                try:
                    d[side] = float(price)
                except Exception:
                    pass
    return out

def calc_mid(buy: float, sell: float) -> Tuple[float, float]:
    # Returns (mid, spread_bps)
    if buy > 0 and sell > 0:
        mid = (buy + sell) / 2.0
        spread_bps = (sell - buy) / max(1e-9, mid) * 10000.0
        return mid, spread_bps
    p = sell if sell > 0 else buy
    return p, 99999.0

def upsert_price_row(asset_id: str, mid: float, now: int, meta: dict) -> None:
    cur.execute("SELECT last_mid,last_ts,window_mid,window_ts FROM prices WHERE asset_id = ?", (asset_id,))
    row = cur.fetchone()
    if row is None:
        cur.execute(
            """INSERT INTO prices(asset_id,last_mid,last_ts,window_mid,window_ts,market_slug,question,outcome,condition_id)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (asset_id, mid, now, mid, now, meta.get("market_slug",""), meta.get("question",""),
             meta.get("outcome",""), meta.get("condition_id",""))
        )
    else:
        last_mid,last_ts,window_mid,window_ts = row
        if window_ts is None or now - int(window_ts) >= WINDOW_MIN*60:
            window_mid, window_ts = (last_mid if last_mid is not None else mid), now
        cur.execute(
            """UPDATE prices
               SET last_mid=?, last_ts=?, window_mid=?, window_ts=?, market_slug=?, question=?, outcome=?, condition_id=?
               WHERE asset_id=?""",
            (mid, now, window_mid, window_ts, meta.get("market_slug",""), meta.get("question",""),
             meta.get("outcome",""), meta.get("condition_id",""), asset_id)
        )
    conn.commit()

def check_trigger(asset_id: str) -> Tuple[bool, float, float]:
    cur.execute("SELECT last_mid,window_mid FROM prices WHERE asset_id=?", (asset_id,))
    row = cur.fetchone()
    if not row:
        return (False, 0.0, 0.0)
    last_mid, window_mid = row
    if last_mid is None or window_mid is None:
        return (False, 0.0, 0.0)
    delta_pp = (float(last_mid) - float(window_mid)) * 100.0
    if abs(delta_pp) >= THRESHOLD_PCT:
        return (True, float(window_mid)*100.0, float(last_mid)*100.0)
    return (False, float(window_mid)*100.0, float(last_mid)*100.0)

def main_loop():
    tg_send("🤖 Polymarket Monitor запущен. Порог: ≥ %.2f п.п. за %d мин. Интервал: %ds" % (THRESHOLD_PCT, WINDOW_MIN, POLL_INTERVAL_SEC))
    while True:
        try:
            markets = get_all_markets()
            asset_meta = {}
            token_ids = []
            for m in markets:
                slug = m.get("market_slug") or ""
                question = m.get("question") or ""
                condition_id = m.get("condition_id") or ""
                for t in (m.get("tokens") or []):
                    tid = t.get("token_id")
                    outcome = t.get("outcome")
                    if not tid:
                        continue
                    token_ids.append(tid)
                    asset_meta[tid] = {
                        "market_slug": slug,
                        "question": question,
                        "outcome": outcome,
                        "condition_id": condition_id,
                    }
            if not token_ids:
                time.sleep(POLL_INTERVAL_SEC)
                continue
            prices = get_prices_bulk(token_ids)
            now = int(time.time())
            for tid, sides in prices.items():
                buy = float(sides.get("BUY", 0.0) or 0.0)
                sell = float(sides.get("SELL", 0.0) or 0.0)
                mid, spread_bps = calc_mid(buy, sell)
                if MIN_SPREAD_BPS > 0 and spread_bps > MIN_SPREAD_BPS:
                    continue
                meta = asset_meta.get(tid, {"market_slug":"","question":"","outcome":"","condition_id":""})
                upsert_price_row(tid, mid, now, meta)
                triggered, old_pp, new_pp = check_trigger(tid)
                if triggered:
                    url = f"https://polymarket.com/market/{meta['market_slug']}" if meta.get('market_slug') else "https://polymarket.com/"
                    arrow = "⬆️" if new_pp > old_pp else "⬇️"
                    msg = (
                        f"⚡️ РЕЗКИЙ СДВИГ КОТИРОВОК ({arrow} {new_pp - old_pp:+.2f} п.п.)\n"
                        f"<b>{meta.get('question','')}</b>\n"
                        f"Исход: <b>{meta.get('outcome','')}</b>\n"
                        f"От {old_pp:.2f}% до {new_pp:.2f}% за ~{WINDOW_MIN} мин\n"
                        f"Спред: {spread_bps:.0f} б.п.\n"
                        f"<a href='{url}'>Открыть на Polymarket</a>"
                    )
                    tg_send(msg)
            time.sleep(POLL_INTERVAL_SEC)
        except Exception as e:
            print("Loop error:", e)
            time.sleep(POLL_INTERVAL_SEC)

if __name__ == "__main__":
    main_loop()
