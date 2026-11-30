import streamlit as st
import sqlite3
import requests
import pandas as pd
import time
import math
import logging
from datetime import datetime, timezone, timedelta

# ============================================================
# FLUX — Solana meme coin paper-trading dashboard
# Keeps the existing V7 database and table structure.
# Paper trading only. No wallet connection or real transactions.
# ============================================================

APP_NAME = "FLUX"
VERSION = "1.0"
DB_FILE = "night_run_v7.db"  # Keep existing V7 data
STARTING_BALANCE = 1000.0
DEX_API = "https://api.dexscreener.com"
TIMEOUT = 12

st.set_page_config(
    page_title="FLUX",
    page_icon="F",
    layout="wide",
    initial_sidebar_state="expanded",
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("flux")


# ----------------------------- STYLE -----------------------------

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Mono:wght@400;500&family=Manrope:wght@400;500;600;700;800&display=swap');

:root {
    --bg: #08090d;
    --panel: #101218;
    --panel2: #141720;
    --line: #252a36;
    --muted: #858b9b;
    --text: #f2f4f8;
    --green: #b7f36b;
    --red: #ff6b78;
    --blue: #8ca8ff;
}
.stApp {
    background:
      radial-gradient(ellipse at 8% 0%, rgba(183,243,107,.075), transparent 28%),
      radial-gradient(ellipse at 92% 8%, rgba(140,168,255,.07), transparent 30%),
      var(--bg);
    color: var(--text);
    font-family: 'Manrope', sans-serif;
}
.block-container {max-width: 1540px; padding-top: 1.4rem; padding-bottom: 3rem;}
[data-testid="stSidebar"] {background:#0b0d12; border-right:1px solid var(--line);}
[data-testid="stMetric"] {
    background: linear-gradient(145deg,#151922,#101218);
    border:1px solid var(--line); border-radius:15px; padding:16px 18px;
}
[data-testid="stMetricLabel"] {color:var(--muted);}
[data-testid="stMetricValue"] {font-family:'DM Mono',monospace; color:var(--text);}
[data-testid="stMetricDelta"] {font-family:'DM Mono',monospace;}
.stButton button {
    border:1px solid #39452d; border-radius:10px;
    background:linear-gradient(135deg,#c7ff79,#9edb52);
    color:#11150c; font-weight:800; min-height:42px;
}
.stButton button:hover {border-color:#e1ffb8; color:#080a06;}
.stDownloadButton button {
    border-radius:10px; border:1px solid var(--line);
    background:#171b25; color:var(--text);
}
div[data-testid="stTabs"] button {font-weight:700; color:#9298a8;}
div[data-testid="stTabs"] button[aria-selected="true"] {color:var(--green);}
hr {border-color:var(--line);}
h1,h2,h3 {letter-spacing:-.04em;}
.flux-card {
    background:linear-gradient(145deg,#151922,#101218);
    border:1px solid var(--line); border-radius:16px;
    padding:18px 20px; margin-bottom:12px;
}
.eyebrow {
    color:var(--green); font-family:'DM Mono',monospace;
    font-size:11px; letter-spacing:2px; font-weight:500;
}
.muted {color:var(--muted);}
.mono {font-family:'DM Mono',monospace;}
.pill {
    display:inline-block; padding:5px 9px; border-radius:20px;
    background:#202633; color:#c8d0df; font-size:11px;
    font-family:'DM Mono',monospace;
}
.green {color:var(--green);}
.red {color:var(--red);}
[data-testid="stDataFrame"] {border:1px solid var(--line); border-radius:12px;}
</style>
""", unsafe_allow_html=True)


# ----------------------------- STATE -----------------------------

DEFAULTS = {
    "tokens": [],
    "last_scan": None,
    "scan_count": 0,
    "scan_error": "",
    "auto_enabled": False,
}
for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ----------------------------- DATABASE -----------------------------

def now():
    return datetime.now(timezone.utc).isoformat()

def db():
    return sqlite3.connect(DB_FILE, timeout=30)

def init_db():
    con = db()
    cur = con.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS portfolio (
        id INTEGER PRIMARY KEY CHECK(id=1),
        cash REAL NOT NULL, starting_balance REAL NOT NULL, created_at TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, token_address TEXT, symbol TEXT,
        name TEXT, entry_price REAL, current_price REAL, quantity REAL,
        invested REAL, stop_loss REAL, take_profit REAL, score REAL,
        opened_at TEXT, status TEXT DEFAULT 'OPEN')""")
    cur.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, token_address TEXT, symbol TEXT,
        side TEXT, price REAL, quantity REAL, amount REAL, pnl REAL DEFAULT 0,
        reason TEXT, timestamp TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS price_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, token_address TEXT, symbol TEXT,
        price REAL, timestamp TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, cash REAL, market_value REAL,
        equity REAL, realized_pnl REAL, timestamp TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS cooldowns (
        token_address TEXT PRIMARY KEY, last_trade TEXT)""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trades(timestamp)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_prices_token ON price_history(token_address)")
    cur.execute("SELECT COUNT(*) FROM portfolio")
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO portfolio (id,cash,starting_balance,created_at) VALUES (1,?,?,?)",
            (STARTING_BALANCE, STARTING_BALANCE, now()),
        )
    con.commit()
    con.close()

def portfolio_row():
    con = db()
    row = con.execute("SELECT cash,starting_balance FROM portfolio WHERE id=1").fetchone()
    con.close()
    return row or (STARTING_BALANCE, STARTING_BALANCE)

def cash():
    return float(portfolio_row()[0])

def positions(status="OPEN"):
    con = db()
    rows = con.execute("""
        SELECT id,token_address,symbol,name,entry_price,current_price,quantity,
               invested,stop_loss,take_profit,score,opened_at,status
        FROM positions WHERE status=? ORDER BY id DESC
    """, (status,)).fetchall()
    con.close()
    return pd.DataFrame(rows, columns=[
        "id","token_address","symbol","name","entry_price","current_price",
        "quantity","invested","stop_loss","take_profit","score","opened_at","status"
    ])

def trades(limit=1000):
    con = db()
    rows = con.execute("""
        SELECT token_address,symbol,side,price,quantity,amount,pnl,reason,timestamp
        FROM trades ORDER BY id DESC LIMIT ?
    """, (int(limit),)).fetchall()
    con.close()
    return pd.DataFrame(rows, columns=[
        "address","symbol","side","price","quantity","amount","pnl","reason","timestamp"
    ])

def realized_pnl():
    con = db()
    value = con.execute("SELECT COALESCE(SUM(pnl),0) FROM trades WHERE side='SELL'").fetchone()[0]
    con.close()
    return float(value or 0)

def daily_pnl():
    day = datetime.now(timezone.utc).date().isoformat()
    con = db()
    value = con.execute(
        "SELECT COALESCE(SUM(pnl),0) FROM trades WHERE side='SELL' AND timestamp LIKE ?",
        (day + "%",),
    ).fetchone()[0]
    con.close()
    return float(value or 0)

def save_price(address, symbol, price):
    con = db()
    con.execute(
        "INSERT INTO price_history (token_address,symbol,price,timestamp) VALUES (?,?,?,?)",
        (address, symbol, float(price), now()),
    )
    con.commit()
    con.close()

def save_snapshot():
    open_pos = positions()
    market_value = 0.0
    if not open_pos.empty:
        market_value = float((open_pos.quantity * open_pos.current_price).sum())
    con = db()
    con.execute("""
        INSERT INTO snapshots (cash,market_value,equity,realized_pnl,timestamp)
        VALUES (?,?,?,?,?)
    """, (cash(), market_value, cash() + market_value, realized_pnl(), now()))
    con.commit()
    con.close()


# ----------------------------- MARKET DATA -----------------------------

def num(value, default=0.0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default

@st.cache_data(ttl=25, show_spinner=False)
def fetch_profiles():
    response = requests.get(
        f"{DEX_API}/token-profiles/latest/v1",
        timeout=TIMEOUT,
        headers={"User-Agent": "FLUX-paper-terminal"},
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        return []
    return [x for x in data if x.get("chainId") == "solana" and x.get("tokenAddress")]

@st.cache_data(ttl=15, show_spinner=False)
def fetch_pairs(address):
    response = requests.get(
        f"{DEX_API}/token-pairs/v1/solana/{address}",
        timeout=TIMEOUT,
        headers={"User-Agent": "FLUX-paper-terminal"},
    )
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, list) else []

def market_data(profile):
    address = profile.get("tokenAddress")
    pairs = [p for p in fetch_pairs(address) if p.get("chainId") == "solana"]
    if not pairs:
        return None
    pairs.sort(key=lambda p: num((p.get("liquidity") or {}).get("usd")), reverse=True)
    pair = pairs[0]
    base = pair.get("baseToken") or {}
    liq = pair.get("liquidity") or {}
    vol = pair.get("volume") or {}
    tx = pair.get("txns") or {}
    h1, h24 = tx.get("h1") or {}, tx.get("h24") or {}
    change = pair.get("priceChange") or {}
    return {
        "address": address,
        "symbol": base.get("symbol") or "UNKNOWN",
        "name": base.get("name") or "Unknown",
        "price": num(pair.get("priceUsd")),
        "liquidity": num(liq.get("usd")),
        "volume_5m": num(vol.get("m5")),
        "volume_1h": num(vol.get("h1")),
        "volume_24h": num(vol.get("h24")),
        "buys_1h": num(h1.get("buys")),
        "sells_1h": num(h1.get("sells")),
        "buys_24h": num(h24.get("buys")),
        "sells_24h": num(h24.get("sells")),
        "change_5m": num(change.get("m5")),
        "change_1h": num(change.get("h1")),
        "change_24h": num(change.get("h24")),
        "market_cap": num(pair.get("marketCap")),
        "fdv": num(pair.get("fdv")),
        "dex": pair.get("dexId", "unknown"),
        "url": pair.get("url", ""),
    }


# ----------------------------- SCORING -----------------------------

def score_token(t):
    liq = t["liquidity"]
    vol = t["volume_24h"]
    buys, sells = t["buys_1h"], t["sells_1h"]
    total = buys + sells
    ratio = buys / max(sells, 1)

    liq_score = 20 if liq >= 100000 else 17 if liq >= 50000 else 14 if liq >= 25000 else 10 if liq >= 10000 else 6 if liq >= 5000 else 0
    vol_score = 20 if vol >= 500000 else 17 if vol >= 100000 else 14 if vol >= 50000 else 10 if vol >= 20000 else 6 if vol >= 5000 else 0
    tx_score = min(15, total / 4) + (5 if ratio >= 2 else 3 if ratio >= 1.3 else 0)
    tx_score = min(20, tx_score)

    momentum = 0
    if -5 <= t["change_5m"] <= 15: momentum += 5
    if 0 <= t["change_1h"] <= 30: momentum += 7
    if 0 <= t["change_24h"] <= 100: momentum += 8
    if t["change_5m"] > 50: momentum -= 10
    if t["change_1h"] > 100: momentum -= 10
    momentum = max(0, min(20, momentum))

    risk = 0
    if liq < 5000: risk += 30
    if vol < 5000: risk += 15
    if sells == 0 and buys > 10: risk += 15
    if t["change_5m"] > 80: risk += 15
    if t["change_1h"] > 150: risk += 20
    if t["price"] <= 0: risk += 100
    risk = min(100, risk)

    total_score = max(0, min(100, liq_score + vol_score + tx_score + momentum - risk * .35))
    signal = "BUY" if total_score >= 75 and risk < 35 else "WATCH" if total_score >= 50 and risk < 60 else "AVOID"
    t.update(score=round(total_score, 1), risk=round(risk, 1), signal=signal)
    return t

def scan_market(limit):
    results, errors = [], 0
    try:
        profiles = fetch_profiles()[:limit]
    except Exception as exc:
        st.session_state.scan_error = str(exc)
        return []
    bar = st.progress(0)
    status = st.empty()
    for i, profile in enumerate(profiles):
        try:
            status.caption(f"Scanning Solana tokens · {i + 1}/{len(profiles)}")
            item = market_data(profile)
            if item and item["price"] > 0:
                results.append(score_token(item))
        except Exception as exc:
            errors += 1
            log.warning("Token scan failed: %s", exc)
        bar.progress((i + 1) / max(1, len(profiles)))
        time.sleep(0.06)
    bar.empty()
    status.empty()
    results.sort(key=lambda x: x["score"], reverse=True)
    st.session_state.tokens = results
    st.session_state.last_scan = now()
    st.session_state.scan_count += 1
    st.session_state.scan_error = f"{errors} token lookups failed" if errors else ""
    return results


# ----------------------------- PAPER EXECUTION -----------------------------

def cooldown_active(address, minutes=30):
    con = db()
    row = con.execute("SELECT last_trade FROM cooldowns WHERE token_address=?", (address,)).fetchone()
    con.close()
    if not row:
        return False
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(row[0]) < timedelta(minutes=minutes)
    except Exception:
        return False

def open_trade(token, amount, stop_pct=10, take_pct=30):
    price = num(token.get("price"))
    amount = num(amount)
    if price <= 0 or amount <= 0:
        return False, "Invalid price or amount"
    if amount > cash():
        return False, "Not enough virtual cash"
    address = token["address"]
    if cooldown_active(address):
        return False, "Token is on cooldown"
    current = positions()
    if len(current) >= 10:
        return False, "Maximum of 10 open positions reached"
    if not current.empty and address in current.token_address.values:
        return False, "Position already open for this token"

    qty = amount / price
    con = db()
    con.execute("""
        INSERT INTO positions (token_address,symbol,name,entry_price,current_price,
        quantity,invested,stop_loss,take_profit,score,opened_at,status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,'OPEN')
    """, (
        address, token.get("symbol", "UNKNOWN"), token.get("name", "Unknown"),
        price, price, qty, amount, price * (1 - stop_pct / 100),
        price * (1 + take_pct / 100), num(token.get("score")), now()
    ))
    con.execute("""
        INSERT INTO trades (token_address,symbol,side,price,quantity,amount,pnl,reason,timestamp)
        VALUES (?,?, 'BUY', ?,?,?,0,'PAPER_ENTRY',?)
    """, (address, token.get("symbol", "UNKNOWN"), price, qty, amount, now()))
    con.execute("UPDATE portfolio SET cash=cash-? WHERE id=1", (amount,))
    con.execute("""
        INSERT INTO cooldowns(token_address,last_trade) VALUES (?,?)
        ON CONFLICT(token_address) DO UPDATE SET last_trade=excluded.last_trade
    """, (address, now()))
    con.execute(
        "INSERT INTO price_history(token_address,symbol,price,timestamp) VALUES (?,?,?,?)",
        (address, token.get("symbol", ""), price, now()),
    )
    con.commit()
    con.close()
    return True, "Paper position opened"

def close_trade(position_id, price, reason="MANUAL"):
    price = num(price)
    if price <= 0:
        return False, "Invalid exit price"
    con = db()
    row = con.execute("""
        SELECT token_address,symbol,quantity,invested,status
        FROM positions WHERE id=?
    """, (int(position_id),)).fetchone()
    if not row:
        con.close()
        return False, "Position not found"
    address, symbol, qty, invested, status = row
    if status != "OPEN":
        con.close()
        return False, "Position already closed"
    proceeds = float(qty) * price
    pnl = proceeds - float(invested)
    con.execute("UPDATE positions SET current_price=?,status='CLOSED' WHERE id=?", (price, int(position_id)))
    con.execute("""
        INSERT INTO trades (token_address,symbol,side,price,quantity,amount,pnl,reason,timestamp)
        VALUES (?,?,'SELL',?,?,?,?,?,?)
    """, (address, symbol, price, qty, proceeds, pnl, reason, now()))
    con.execute("UPDATE portfolio SET cash=cash+? WHERE id=1", (proceeds,))
    con.execute(
        "INSERT INTO price_history(token_address,symbol,price,timestamp) VALUES (?,?,?,?)",
        (address, symbol, price, now()),
    )
    con.commit()
    con.close()
    return True, pnl

def update_open_prices(token_list):
    if not token_list:
        return
    price_map = {t["address"]: t for t in token_list}
    current = positions()
    if current.empty:
        return
    con = db()
    for _, pos in current.iterrows():
        item = price_map.get(pos.token_address)
        if item:
            con.execute("UPDATE positions SET current_price=? WHERE id=?", (item["price"], int(pos.id)))
            con.execute(
                "INSERT INTO price_history(token_address,symbol,price,timestamp) VALUES (?,?,?,?)",
                (pos.token_address, pos.symbol, item["price"], now()),
            )
    con.commit()
    con.close()

def monitor_positions():
    current = positions()
    for _, pos in current.iterrows():
        price = num(pos.current_price)
        if price <= 0:
            continue
        if price <= num(pos.stop_loss):
            close_trade(pos.id, price, "STOP_LOSS")
        elif price >= num(pos.take_profit):
            close_trade(pos.id, price, "TAKE_PROFIT")

def run_sniper(token_list, size, max_open, min_score, loss_limit):
    if daily_pnl() <= -abs(loss_limit):
        return 0
    opened = 0
    for token in token_list:
        if token.get("signal") != "BUY" or num(token.get("score")) < min_score:
            continue
        if num(token.get("risk")) >= 35 or num(token.get("liquidity")) < 5000 or num(token.get("volume_24h")) < 5000:
            continue
        if len(positions()) >= max_open:
            break
        ok, _ = open_trade(token, size)
        if ok:
            opened += 1
    return opened


# ----------------------------- ANALYTICS -----------------------------

def metrics():
    current = positions()
    market_value = 0.0
    invested = 0.0
    if not current.empty:
        market_value = float((current.quantity * current.current_price).sum())
        invested = float(current.invested.sum())
    equity = cash() + market_value
    start = float(portfolio_row()[1])
    return {
        "cash": cash(), "market": market_value, "invested": invested,
        "unrealized": market_value - invested, "realized": realized_pnl(),
        "equity": equity, "return_pct": ((equity / start) - 1) * 100 if start else 0,
    }

def stats():
    frame = trades(5000)
    sells = frame[frame.side == "SELL"] if not frame.empty else pd.DataFrame()
    if sells.empty:
        return {"closed": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "profit_factor": 0.0}
    wins = sells[sells.pnl > 0]
    losses = sells[sells.pnl < 0]
    gross_loss = abs(float(losses.pnl.sum()))
    pf = float(wins.pnl.sum()) / gross_loss if gross_loss else 0.0
    return {
        "closed": len(sells), "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / len(sells) * 100, "profit_factor": pf,
    }


# ----------------------------- UI HELPERS -----------------------------

def header():
    m = metrics()
    st.markdown(f"""
    <div class="flux-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:15px;flex-wrap:wrap">
        <div>
          <div class="eyebrow">SOLANA PAPER TRADING TERMINAL</div>
          <div style="font-size:38px;font-weight:800;letter-spacing:-2px">FLUX<span style="color:#b7f36b">.</span></div>
          <div class="muted" style="font-size:12px">Market intelligence · Scanner · Paper execution</div>
        </div>
        <div style="text-align:right">
          <span class="pill">● SIMULATION MODE</span>
          <div class="muted mono" style="margin-top:9px">{datetime.now().strftime("%d %b %Y · %H:%M:%S")}</div>
        </div>
      </div>
    </div>
    """, unsafe_allow_html=True)

def metric_row():
    m = metrics()
    cols = st.columns(5)
    cols[0].metric("TOTAL EQUITY", f"${m['equity']:,.2f}", f"{m['return_pct']:+.2f}%")
    cols[1].metric("AVAILABLE CASH", f"${m['cash']:,.2f}")
    cols[2].metric("OPEN VALUE", f"${m['market']:,.2f}")
    cols[3].metric("UNREALIZED P/L", f"${m['unrealized']:+,.2f}")
    cols[4].metric("REALIZED P/L", f"${m['realized']:+,.2f}")

def scanner_tab():
    st.subheader("Market scanner")
    st.caption("New Solana token profiles ranked by a simple rule-based score. Scores are not predictions.")
    left, right = st.columns([1, 3])
    with left:
        limit = st.selectbox("Tokens per scan", [10, 20, 30, 40, 60], index=2)
        if st.button("Scan market", use_container_width=True):
            with st.spinner("Scanning token pairs..."):
                scan_market(limit)
                update_open_prices(st.session_state.tokens)
                monitor_positions()
                st.rerun()
    with right:
        if st.session_state.last_scan:
            st.caption(f"Last scan: {st.session_state.last_scan} · Scan #{st.session_state.scan_count}")
        if st.session_state.scan_error:
            st.warning(st.session_state.scan_error)
    data = st.session_state.tokens
    if not data:
        st.info("Run a scan to load tokens.")
        return
    df = pd.DataFrame(data)
    cols = ["symbol","name","price","liquidity","volume_24h","change_1h","score","risk","signal"]
    st.dataframe(
        df[cols], use_container_width=True, hide_index=True,
        column_config={
            "price": st.column_config.NumberColumn("Price (USD)", format="%.10f"),
            "liquidity": st.column_config.NumberColumn("Liquidity", format="$%.0f"),
            "volume_24h": st.column_config.NumberColumn("24h volume", format="$%.0f"),
            "change_1h": st.column_config.NumberColumn("1h change", format="%.2f%%"),
            "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100),
            "risk": st.column_config.ProgressColumn("Risk", min_value=0, max_value=100),
        },
    )
    choices = [f"{t['symbol']} · {t['address'][:7]}" for t in data]
    selected = st.selectbox("Token details", choices)
    token = data[choices.index(selected)]
    a, b, c, d = st.columns(4)
    a.metric("Score", f"{token['score']:.1f}/100")
    b.metric("Risk", f"{token['risk']:.1f}/100")
    c.metric("Liquidity", f"${token['liquidity']:,.0f}")
    d.metric("24h volume", f"${token['volume_24h']:,.0f}")
    st.markdown(f"**{token['name']} ({token['symbol']})** · `{token['address']}`")
    if token.get("url"):
        st.markdown(f"[Open pair on DexScreener]({token['url']})")
    amount = st.number_input("Paper position size (USD)", min_value=1.0, max_value=max(1.0, cash()), value=min(25.0, max(1.0, cash())), step=5.0)
    x, y = st.columns(2)
    with x:
        stop = st.number_input("Stop loss %", min_value=1.0, max_value=90.0, value=10.0)
    with y:
        take = st.number_input("Take profit %", min_value=1.0, max_value=500.0, value=30.0)
    if st.button("Open paper position"):
        ok, msg = open_trade(token, amount, stop, take)
        if ok:
            st.success(msg)
            st.rerun()
        else:
            st.error(msg)

def positions_tab():
    st.subheader("Open positions")
    frame = positions()
    if frame.empty:
        st.info("No open positions yet.")
        return
    frame["market_value"] = frame.quantity * frame.current_price
    frame["pnl"] = frame.market_value - frame.invested
    frame["pnl_pct"] = frame.pnl / frame.invested.replace(0, float("nan")) * 100
    st.dataframe(frame[["symbol","entry_price","current_price","invested","market_value","pnl","pnl_pct","score"]],
                 use_container_width=True, hide_index=True,
                 column_config={
                     "entry_price": st.column_config.NumberColumn("Entry", format="%.10f"),
                     "current_price": st.column_config.NumberColumn("Current", format="%.10f"),
                     "invested": st.column_config.NumberColumn("Invested", format="$%.2f"),
                     "market_value": st.column_config.NumberColumn("Value", format="$%.2f"),
                     "pnl": st.column_config.NumberColumn("P/L", format="$%.2f"),
                     "pnl_pct": st.column_config.NumberColumn("P/L %", format="%.2f%%"),
                 })
    for _, p in frame.iterrows():
        with st.expander(f"{p.symbol} · P/L ${p.pnl:+.2f}"):
            st.write(f"Entry ${p.entry_price:.10f} · Current ${p.current_price:.10f}")
            st.write(f"Stop ${p.stop_loss:.10f} · Target ${p.take_profit:.10f}")
            if st.button("Close position", key=f"close_{p.id}"):
                ok, result = close_trade(p.id, p.current_price, "MANUAL")
                if ok:
                    st.success(f"Closed · P/L ${result:+.2f}")
                    st.rerun()
                st.error(result)

def sniper_tab():
    st.subheader("Auto sniper")
    st.caption("Rule-based automatic paper entries. This only runs when the app is active and this page is rerun.")
    st.session_state.auto_enabled = st.toggle("Enable auto sniper", value=st.session_state.auto_enabled)
    a, b, c = st.columns(3)
    with a:
        size = st.number_input("Trade size", min_value=1.0, max_value=500.0, value=25.0, step=5.0)
    with b:
        maximum = st.slider("Max open positions", 1, 10, 5)
    with c:
        minimum = st.slider("Minimum score", 50, 100, 75)
    loss_limit = st.number_input("Daily loss limit", min_value=1.0, max_value=500.0, value=50.0)
    open_count = len(positions())
    x, y, z = st.columns(3)
    x.metric("Status", "ENABLED" if st.session_state.auto_enabled else "PAUSED")
    y.metric("Open positions", f"{open_count}/{maximum}")
    z.metric("Today's realized P/L", f"${daily_pnl():+.2f}")
    if st.button("Run sniper once", use_container_width=True):
        if not st.session_state.tokens:
            st.warning("Scan the market first.")
        else:
            opened = run_sniper(st.session_state.tokens, size, maximum, minimum, loss_limit)
            st.success(f"{opened} paper position(s) opened.")
            st.rerun()
    if st.session_state.auto_enabled:
        st.info("Auto mode is armed, but this Streamlit-only version does not run continuously in the background. A separate cloud worker is needed for 24/7 execution.")

def analytics_tab():
    st.subheader("Performance")
    s = stats()
    m = metrics()
    a, b, c, d = st.columns(4)
    a.metric("Closed trades", s["closed"])
    b.metric("Win rate", f"{s['win_rate']:.1f}%")
    c.metric("Wins / losses", f"{s['wins']} / {s['losses']}")
    d.metric("Profit factor", f"{s['profit_factor']:.2f}")
    con = db()
    history = pd.read_sql_query("SELECT equity,timestamp FROM snapshots ORDER BY id", con)
    con.close()
    st.markdown("#### Equity history")
    if not history.empty:
        history["timestamp"] = pd.to_datetime(history["timestamp"])
        st.line_chart(history.set_index("timestamp")["equity"])
    else:
        st.caption("No snapshots yet. Save one from Settings to start the chart.")
    st.markdown("#### Portfolio breakdown")
    st.write({
        "Cash": round(m["cash"], 2),
        "Open position value": round(m["market"], 2),
        "Unrealized P/L": round(m["unrealized"], 2),
        "Realized P/L": round(m["realized"], 2),
        "Total return %": round(m["return_pct"], 2),
    })

def history_tab():
    st.subheader("Trade history")
    frame = trades()
    if frame.empty:
        st.info("No trades recorded.")
        return
    st.dataframe(frame, use_container_width=True, hide_index=True)
    st.download_button("Download CSV", frame.to_csv(index=False).encode("utf-8"),
                       file_name="flux_trades.csv", mime="text/csv")

def settings_tab():
    st.subheader("Settings")
    st.info("FLUX uses virtual funds only. It does not connect to a wallet or send transactions.")
    st.warning("Never enter a seed phrase or private key into this app.")
    st.write(f"Database file: `{DB_FILE}`")
    if st.button("Save portfolio snapshot"):
        save_snapshot()
        st.success("Snapshot saved.")
    frame = trades(10000)
    if not frame.empty:
        st.download_button("Export trade history", frame.to_csv(index=False).encode("utf-8"),
                           file_name="flux_trade_history.csv", mime="text/csv")
    st.markdown("#### Reset portfolio")
    st.caption("This permanently deletes the V7 paper-trading records in the local database.")
    confirm = st.checkbox("I understand and want to reset the paper portfolio")
    if st.button("Reset portfolio", disabled=not confirm):
        con = db()
        for table in ("positions", "trades", "price_history", "snapshots", "cooldowns"):
            con.execute(f"DELETE FROM {table}")
        con.execute("UPDATE portfolio SET cash=?,starting_balance=?,created_at=? WHERE id=1",
                    (STARTING_BALANCE, STARTING_BALANCE, now()))
        con.commit()
        con.close()
        st.success("Portfolio reset.")
        st.rerun()


# ----------------------------- APP -----------------------------

def main():
    init_db()
    header()
    metric_row()
    st.markdown("")
    tabs = st.tabs(["Overview", "Scanner", "Positions", "Auto sniper", "Analytics", "History", "Settings"])
    with tabs[0]:
        st.subheader("Overview")
        m = metrics()
        a, b, c = st.columns(3)
        a.metric("Scanner tokens", len(st.session_state.tokens))
        b.metric("Scans completed", st.session_state.scan_count)
        c.metric("Daily realized P/L", f"${daily_pnl():+.2f}")
        st.markdown("#### Current positions")
        frame = positions()
        if frame.empty:
            st.caption("Your open positions will appear here.")
        else:
            st.dataframe(frame[["symbol","entry_price","current_price","invested","score"]],
                         use_container_width=True, hide_index=True)
        st.markdown("#### Quick actions")
        st.caption("Use the Scanner tab to fetch current token data. Use Positions to manage paper trades.")
    with tabs[1]:
        scanner_tab()
    with tabs[2]:
        positions_tab()
    with tabs[3]:
        sniper_tab()
    with tabs[4]:
        analytics_tab()
    with tabs[5]:
        history_tab()
    with tabs[6]:
        settings_tab()
    st.divider()
    st.caption("FLUX · PAPER TRADING ONLY · Market data by DexScreener · No wallet connection · No real transactions")

if __name__ == "__main__":
    main()
