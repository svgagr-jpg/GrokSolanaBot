import os
import time
import math
import hmac
import hashlib
import sqlite3
from datetime import datetime, timezone
from typing import Any

import requests
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from streamlit_autorefresh import st_autorefresh

# ============================================================
# FLUX | paper-trading terminal
# Paper trading only. No wallet connection. No real orders.
# ============================================================

APP_NAME = "FLUX"
DB_FILE = os.getenv("FLUX_DB_PATH", "flux_terminal.db")
STARTING_CASH = 1000.0
SCAN_INTERVAL = 60
REFRESH_MS = 5000
DEX_PROFILES = "https://api.dexscreener.com/token-profiles/latest/v1"
DEX_PAIRS = "https://api.dexscreener.com/latest/dex/tokens/{}"
SESSION_TIMEOUT = 60 * 60 * 8
REQUEST_TIMEOUT = 12

st.set_page_config(
    page_title="FLUX // Terminal",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ----------------------------- STYLE -----------------------------
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Mono:wght@400;500&family=Manrope:wght@400;500;600;700;800&display=swap');
:root { --bg:#080b12; --panel:#101622; --panel2:#0c121d; --line:#202b3b;
        --muted:#8290a5; --text:#edf3ff; --cyan:#66f0d0; --violet:#9b8cff;
        --red:#ff667d; --amber:#f5c46a; }
html, body, [class*="css"] { font-family:'Manrope',sans-serif; }
.stApp { background: radial-gradient(ellipse at 12% 0%, #17243b 0%, #080b12 42%, #080b12 100%); color:var(--text); }
[data-testid="stHeader"] { background:rgba(8,11,18,.75); }
[data-testid="stSidebar"] { background:linear-gradient(180deg,#0d1420,#090d15); border-right:1px solid var(--line); }
[data-testid="stSidebar"] * { color:var(--text); }
.block-container { padding-top:1.5rem; padding-bottom:3rem; max-width:1600px; }
h1,h2,h3 { letter-spacing:-.04em; }
h1 { font-weight:800; }
p, label, .stCaption { color:var(--muted); }
div[data-testid="stMetric"] { background:linear-gradient(145deg,#141e2d,#0e1520); border:1px solid #253247; padding:16px 18px; border-radius:16px; }
div[data-testid="stMetricLabel"] { color:#91a0b7; font-size:.78rem; text-transform:uppercase; letter-spacing:.12em; }
div[data-testid="stMetricValue"] { color:#f3f7ff; font-weight:800; }
div[data-testid="stMetricDelta"] { font-family:'DM Mono',monospace; }
.stButton button { border-radius:10px; border:1px solid #34465d; background:#172437; color:#eaf4ff; font-weight:700; transition:.18s ease; }
.stButton button:hover { border-color:var(--cyan); color:var(--cyan); background:#1b2c3d; }
.stButton button[kind="primary"] { background:linear-gradient(100deg,#58d9c2,#8d83ff); color:#071018; border:0; }
.stTextInput input,.stNumberInput input,.stSelectbox div[data-baseweb="select"] { background:#0b121d; color:#edf3ff; border-color:#2a384c; border-radius:10px; }
div[data-testid="stDataFrame"] { border:1px solid var(--line); border-radius:12px; overflow:hidden; }
hr { border-color:#202b3b; }
.flux-brand { display:flex; align-items:center; gap:12px; margin-bottom:12px; }
.flux-mark { width:42px;height:42px;border-radius:13px;display:grid;place-items:center;
 background:linear-gradient(135deg,#63f0cf,#9b8cff);color:#071018;font-size:25px;font-weight:900;
 box-shadow:0 0 30px #66f0d033; }
.flux-name { font-size:25px;font-weight:900;letter-spacing:.18em;color:#f4f7ff; }
.flux-sub { font:11px 'DM Mono'; color:#7e91aa; letter-spacing:.18em; }
.eyebrow { color:#8b9bb1; font:11px 'DM Mono'; letter-spacing:.18em; text-transform:uppercase; }
.panel { background:linear-gradient(145deg,rgba(19,29,44,.96),rgba(12,18,29,.96)); border:1px solid #253247; border-radius:16px; padding:17px 19px; }
.panel-title { font-size:13px; color:#9aabc1; letter-spacing:.12em; text-transform:uppercase; font-weight:800; }
.big-number { font-size:28px; font-weight:800; letter-spacing:-.05em; color:#f3f7ff; }
.good { color:#66f0d0!important; } .bad { color:#ff7186!important; } .warn { color:#f5c46a!important; }
.pill { display:inline-block;padding:4px 9px;border-radius:99px;background:#1a2938;color:#8cebd7;font:10px 'DM Mono';letter-spacing:.1em;border:1px solid #315148; }
div[data-testid="stTabs"] button { color:#94a4ba; font-weight:700; }
div[data-testid="stTabs"] button[aria-selected="true"] { color:#66f0d0; border-bottom-color:#66f0d0; }
.small-muted { color:#78889f; font-size:12px; }
footer {visibility:hidden;}
</style>
""", unsafe_allow_html=True)

# ----------------------------- DATABASE -----------------------------
def db():
    con = sqlite3.connect(DB_FILE, timeout=20, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_address TEXT NOT NULL,
            symbol TEXT NOT NULL,
            name TEXT NOT NULL,
            entry_price REAL NOT NULL,
            amount_usd REAL NOT NULL,
            quantity REAL NOT NULL,
            opened_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN'
        );
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_address TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL,
            amount_usd REAL NOT NULL,
            pnl REAL NOT NULL DEFAULT 0,
            opened_at TEXT NOT NULL,
            closed_at TEXT,
            status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            equity REAL NOT NULL,
            cash REAL NOT NULL,
            open_value REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cooldowns (
            token_address TEXT PRIMARY KEY,
            until_ts REAL NOT NULL
        );
        """)
        defaults = {
            "cash": str(STARTING_CASH), "starting_cash": str(STARTING_CASH),
            "auto_enabled": "0", "max_positions": "4", "trade_size": "25",
            "stop_loss": "12", "take_profit": "35", "daily_loss_limit": "75",
            "min_liquidity": "8000", "min_volume": "5000", "min_score": "72",
            "cooldown_hours": "2", "last_scan": "0",
        }
        for k, v in defaults.items():
            con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))

def get_setting(key, default=None):
    with db() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default

def set_setting(key, value):
    with db() as con:
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)))

def cash():
    return float(get_setting("cash", STARTING_CASH))

def set_cash(value):
    set_setting("cash", round(float(value), 8))

def open_positions():
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM positions WHERE status='OPEN' ORDER BY id DESC").fetchall()]

def all_trades(limit=500):
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

def current_prices(addresses):
    result = {}
    for address in addresses:
        pair = fetch_pair(address)
        if pair:
            result[address] = pair
    return result

# ----------------------------- MARKET DATA -----------------------------
@st.cache_data(ttl=45, show_spinner=False)
def fetch_profiles():
    try:
        r = requests.get(DEX_PROFILES, timeout=REQUEST_TIMEOUT, headers={"User-Agent": "FLUX-PaperTerminal/1.0"})
        r.raise_for_status()
        data = r.json()
        return [x for x in data if x.get("chainId") == "solana" and x.get("tokenAddress")]
    except Exception:
        return []

@st.cache_data(ttl=25, show_spinner=False)
def fetch_pair(address):
    try:
        r = requests.get(DEX_PAIRS.format(address), timeout=REQUEST_TIMEOUT,
                         headers={"User-Agent": "FLUX-PaperTerminal/1.0"})
        r.raise_for_status()
        pairs = r.json().get("pairs") or []
        pairs = [p for p in pairs if p.get("chainId") == "solana"]
        if not pairs:
            return None
        pairs.sort(key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0), reverse=True)
        return pairs[0]
    except Exception:
        return None

def safe_float(value, default=0.0):
    try:
        n = float(value)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError):
        return default

def token_metrics(pair):
    liq = safe_float((pair.get("liquidity") or {}).get("usd"))
    vol = safe_float((pair.get("volume") or {}).get("h24"))
    txns = pair.get("txns") or {}
    h1 = txns.get("h1") or {}
    buys = safe_float(h1.get("buys"))
    sells = safe_float(h1.get("sells"))
    change = safe_float((pair.get("priceChange") or {}).get("h24"))
    price = safe_float(pair.get("priceUsd"))
    fdv = safe_float(pair.get("fdv"))
    age_hours = 9999
    try:
        created = safe_float(pair.get("pairCreatedAt")) / 1000
        if created > 0:
            age_hours = max(0, (time.time() - created) / 3600)
    except Exception:
        pass
    return {"price": price, "liquidity": liq, "volume": vol, "buys": buys,
            "sells": sells, "change": change, "fdv": fdv, "age_hours": age_hours}

def score_token(m):
    score = 0
    reasons = []
    if m["liquidity"] >= 50000: score += 25; reasons.append("deep liquidity")
    elif m["liquidity"] >= 15000: score += 18; reasons.append("usable liquidity")
    elif m["liquidity"] >= 8000: score += 10
    else: reasons.append("thin liquidity")
    if m["volume"] >= 100000: score += 20
    elif m["volume"] >= 25000: score += 15
    elif m["volume"] >= 5000: score += 8
    else: reasons.append("low volume")
    total = m["buys"] + m["sells"]
    if total >= 100 and m["buys"] > m["sells"]: score += 20; reasons.append("buy pressure")
    elif total >= 30: score += 12
    elif total >= 10: score += 6
    else: reasons.append("low activity")
    if m["change"] > -15 and m["change"] < 100: score += 10
    elif m["change"] >= 100: reasons.append("extreme pump")
    else: reasons.append("negative momentum")
    if m["age_hours"] >= 2: score += 10
    elif m["age_hours"] >= .5: score += 5
    else: reasons.append("very new pair")
    if m["sells"] == 0 and m["buys"] > 5: reasons.append("no sells detected")
    else: score += 5
    if m["fdv"] > 0 and m["liquidity"] > 0 and m["fdv"] / m["liquidity"] < 80: score += 10
    return min(score, 100), ", ".join(reasons[:3]) or "balanced market data"

def scan_market(max_tokens=45):
    profiles = fetch_profiles()[:max_tokens]
    rows = []
    for profile in profiles:
        address = profile.get("tokenAddress")
        pair = fetch_pair(address)
        if not pair:
            continue
        m = token_metrics(pair)
        if m["price"] <= 0:
            continue
        score, reason = score_token(m)
        base = pair.get("baseToken") or {}
        rows.append({
            "symbol": base.get("symbol") or "UNKNOWN",
            "name": base.get("name") or "Unknown token",
            "address": address,
            "price": m["price"], "liquidity": m["liquidity"],
            "volume": m["volume"], "change_24h": m["change"],
            "buys_1h": int(m["buys"]), "sells_1h": int(m["sells"]),
            "age_h": round(m["age_hours"], 1), "score": score,
            "signal": "BUY" if score >= 72 and m["liquidity"] >= 8000 and m["volume"] >= 5000 else
                      "WATCH" if score >= 48 else "AVOID",
            "reason": reason, "url": pair.get("url") or "",
        })
    rows.sort(key=lambda x: (x["score"], x["liquidity"]), reverse=True)
    return rows

# ----------------------------- PAPER ENGINE -----------------------------
def cooldown_active(address):
    with db() as con:
        row = con.execute("SELECT until_ts FROM cooldowns WHERE token_address=?", (address,)).fetchone()
    return bool(row and row["until_ts"] > time.time())

def buy_token(token, amount):
    amount = float(amount)
    if amount <= 0 or token["price"] <= 0:
        return False, "Invalid order"
    if cash() < amount:
        return False, "Not enough virtual cash"
    if any(p["token_address"] == token["address"] for p in open_positions()):
        return False, "Position already open"
    if len(open_positions()) >= int(get_setting("max_positions", 4)):
        return False, "Maximum open positions reached"
    if cooldown_active(token["address"]):
        return False, "Token is on cooldown"
    qty = amount / token["price"]
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        con.execute("""INSERT INTO positions(token_address,symbol,name,entry_price,amount_usd,quantity,opened_at,status)
                       VALUES(?,?,?,?,?,?,?,'OPEN')""",
                    (token["address"], token["symbol"], token["name"], token["price"], amount, qty, now))
        con.execute("""INSERT INTO trades(token_address,symbol,side,entry_price,amount_usd,pnl,opened_at,status)
                       VALUES(?,?,'BUY',?,?,0,?,'OPEN')""",
                    (token["address"], token["symbol"], token["price"], amount, now))
    set_cash(cash() - amount)
    return True, f"Paper buy opened for ${amount:.2f}"

def sell_position(position_id, price, reason="MANUAL"):
    with db() as con:
        pos = con.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (position_id,)).fetchone()
        if not pos:
            return False, "Position not found"
        pos = dict(pos)
        exit_value = pos["quantity"] * float(price)
        pnl = exit_value - pos["amount_usd"]
        now = datetime.now(timezone.utc).isoformat()
        con.execute("UPDATE positions SET status='CLOSED' WHERE id=?", (position_id,))
        con.execute("""UPDATE trades SET exit_price=?,pnl=?,closed_at=?,status=? 
                       WHERE token_address=? AND status='OPEN' AND id=(SELECT MAX(id) FROM trades WHERE token_address=? AND status='OPEN')""",
                    (price, pnl, now, reason, pos["token_address"], pos["token_address"]))
        con.execute("INSERT INTO cooldowns(token_address,until_ts) VALUES(?,?) ON CONFLICT(token_address) DO UPDATE SET until_ts=excluded.until_ts",
                    (pos["token_address"], time.time() + int(get_setting("cooldown_hours", 2)) * 3600))
    set_cash(cash() + exit_value)
    return True, pnl

def portfolio_state(price_map):
    positions = open_positions()
    market_value = 0.0
    unrealized = 0.0
    enriched = []
    for p in positions:
        pair = price_map.get(p["token_address"]) or fetch_pair(p["token_address"])
        price = safe_float(pair.get("priceUsd")) if pair else p["entry_price"]
        value = p["quantity"] * price
        pnl = value - p["amount_usd"]
        market_value += value
        unrealized += pnl
        enriched.append({**p, "current_price": price, "market_value": value,
                         "pnl": pnl, "pnl_pct": (pnl / p["amount_usd"] * 100) if p["amount_usd"] else 0})
    c = cash()
    equity = c + market_value
    return c, market_value, unrealized, equity, enriched

def monitor_positions():
    positions = open_positions()
    for p in positions:
        pair = fetch_pair(p["token_address"])
        if not pair:
            continue
        price = safe_float(pair.get("priceUsd"))
        if price <= 0:
            continue
        pct = (price / p["entry_price"] - 1) * 100
        if pct <= -float(get_setting("stop_loss", 12)):
            sell_position(p["id"], price, "STOP_LOSS")
        elif pct >= float(get_setting("take_profit", 35)):
            sell_position(p["id"], price, "TAKE_PROFIT")

def auto_trade(rows):
    if get_setting("auto_enabled", "0") != "1":
        return []
    results = []
    daily_limit = float(get_setting("daily_loss_limit", 75))
    today = datetime.now(timezone.utc).date().isoformat()
    trades = all_trades(1000)
    daily_pnl = sum(t["pnl"] for t in trades if t["closed_at"] and t["closed_at"][:10] == today)
    if daily_pnl <= -daily_limit:
        return ["Daily loss limit reached. Auto mode paused."]
    for token in rows:
        if len(open_positions()) >= int(get_setting("max_positions", 4)):
            break
        if token["signal"] != "BUY":
            continue
        if token["score"] < int(get_setting("min_score", 72)):
            continue
        if token["liquidity"] < float(get_setting("min_liquidity", 8000)):
            continue
        if token["volume"] < float(get_setting("min_volume", 5000)):
            continue
        ok, msg = buy_token(token, float(get_setting("trade_size", 25)))
        if ok:
            results.append(f"{token['symbol']}: {msg}")
    return results

def save_snapshot(equity, cash_value, open_value):
    with db() as con:
        last = con.execute("SELECT created_at FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
        now = datetime.now(timezone.utc).isoformat()
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last["created_at"])).total_seconds() < 45:
            return
        con.execute("INSERT INTO snapshots(created_at,equity,cash,open_value) VALUES(?,?,?,?)",
                    (now, equity, cash_value, open_value))

# ----------------------------- SECURITY / LOGIN -----------------------------
def verify_pin(pin):
    configured = os.getenv("FLUX_PIN", "").strip()
    if not configured:
        return True
    return hmac.compare_digest(str(pin), configured)

def login_gate():
    configured = os.getenv("FLUX_PIN", "").strip()
    if not configured:
        return True
    if st.session_state.get("authenticated"):
        return True
    st.markdown("<div style='height:9vh'></div>", unsafe_allow_html=True)
    left, center, right = st.columns([1, 1.1, 1])
    with center:
        st.markdown("<div class='panel' style='text-align:center;padding:32px'>"
                    "<div class='flux-mark' style='margin:auto'>◈</div>"
                    "<h1 style='margin:14px 0 0'>FLUX</h1>"
                    "<div class='eyebrow'>SECURE TERMINAL ACCESS</div></div>", unsafe_allow_html=True)
        pin = st.text_input("Access PIN", type="password", max_chars=64)
        if st.button("UNLOCK TERMINAL", type="primary", use_container_width=True):
            if verify_pin(pin):
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("Incorrect PIN")
        st.caption("Set FLUX_PIN in your hosting secrets to enable this lock")
    return False

# ----------------------------- HELPERS -----------------------------
def money(v):
    return f"${safe_float(v):,.2f}"

def chart_equity():
    with db() as con:
        data = pd.read_sql_query("SELECT created_at,equity FROM snapshots ORDER BY id", con)
    if data.empty:
        return None
    data["time"] = pd.to_datetime(data["created_at"], errors="coerce")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=data["time"], y=data["equity"], mode="lines",
                             line=dict(color="#66f0d0", width=2.5),
                             fill="tozeroy", fillcolor="rgba(102,240,208,.08)",
                             name="Equity"))
    fig.update_layout(height=280, margin=dict(l=8,r=8,t=10,b=8),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      font=dict(color="#9aabc1"), xaxis=dict(showgrid=False),
                      yaxis=dict(gridcolor="#202b3b", tickprefix="$"),
                      showlegend=False)
    return fig

def token_table(rows):
    if not rows:
        st.info("No tokens found right now. Try scanning again in a moment.")
        return
    df = pd.DataFrame(rows)
    view = df[["symbol","name","price","liquidity","volume","change_24h","score","signal","age_h"]].copy()
    view.columns = ["Ticker","Token","Price USD","Liquidity","24h Volume","24h %","Score","Signal","Age h"]
    st.dataframe(view, use_container_width=True, hide_index=True,
                 column_config={
                     "Price USD": st.column_config.NumberColumn(format="%.10f"),
                     "Liquidity": st.column_config.NumberColumn(format="$%.0f"),
                     "24h Volume": st.column_config.NumberColumn(format="$%.0f"),
                     "24h %": st.column_config.NumberColumn(format="%.2f%%"),
                     "Score": st.column_config.ProgressColumn(min_value=0,max_value=100,format="%d"),
                 })

# ----------------------------- APP -----------------------------
init_db()
if not login_gate():
    st.stop()

st_autorefresh(interval=REFRESH_MS, key="flux_refresh")
monitor_positions()

# cache session market scan so refresh doesn't repeatedly hammer endpoints
if "market_rows" not in st.session_state:
    st.session_state["market_rows"] = []
if "scan_time" not in st.session_state:
    st.session_state["scan_time"] = 0.0
if "scan_message" not in st.session_state:
    st.session_state["scan_message"] = ""

with st.sidebar:
    st.markdown("""
    <div class='flux-brand'>
      <div class='flux-mark'>◈</div>
      <div><div class='flux-name'>FLUX</div><div class='flux-sub'>SOLANA PAPER TERMINAL</div></div>
    </div>
    """, unsafe_allow_html=True)
    st.markdown("<span class='pill'>● PAPER MODE ACTIVE</span>", unsafe_allow_html=True)
    st.write("")
    page = st.radio("WORKSPACE", ["Overview", "Token Scanner", "Positions", "Trade History", "Risk & Settings"], label_visibility="visible")
    st.divider()
    st.markdown("<div class='eyebrow'>ENGINE STATUS</div>", unsafe_allow_html=True)
    st.markdown("<p class='small-muted'>Market feed · DexScreener</p>", unsafe_allow_html=True)
    st.markdown("<p class='small-muted'>Execution · Virtual only</p>", unsafe_allow_html=True)
    st.markdown("<p class='small-muted'>Database · SQLite</p>", unsafe_allow_html=True)
    st.divider()
    if st.button("LOCK SESSION", use_container_width=True):
        st.session_state["authenticated"] = False
        st.rerun()
    st.caption("FLUX is a simulation. Prices may be delayed or unavailable.")

st.markdown("<div class='eyebrow'>SOLANA // MARKET INTELLIGENCE</div>", unsafe_allow_html=True)
st.title("FLUX Terminal")
st.markdown("<span class='small-muted'>A focused paper-trading workspace for tracking new Solana tokens.</span>", unsafe_allow_html=True)

# scan button available on all pages
top_a, top_b, top_c = st.columns([1,1,3])
with top_a:
    if st.button("↻  SCAN MARKET", type="primary", use_container_width=True):
        with st.spinner("Scanning Solana token profiles..."):
            rows = scan_market()
            st.session_state["market_rows"] = rows
            st.session_state["scan_time"] = time.time()
            st.session_state["scan_message"] = f"{len(rows)} tokens scanned"
            auto_msgs = auto_trade(rows)
            st.session_state["auto_messages"] = auto_msgs
        st.rerun()
with top_b:
    if st.button("CLEAR CACHE", use_container_width=True):
        fetch_profiles.clear()
        fetch_pair.clear()
        st.session_state["market_rows"] = []
        st.rerun()
with top_c:
    last_scan = st.session_state.get("scan_time", 0)
    label = datetime.fromtimestamp(last_scan).strftime("%H:%M:%S") if last_scan else "not yet scanned"
    st.markdown(f"<div style='padding:10px 0' class='small-muted'>Last manual scan: <b>{label}</b> · Auto refresh: 5 sec · Scan interval: manual</div>", unsafe_allow_html=True)

rows = st.session_state["market_rows"]
price_map = current_prices([p["token_address"] for p in open_positions()])
cash_value, open_value, unrealized, equity, enriched_positions = portfolio_state(price_map)
save_snapshot(equity, cash_value, open_value)
closed = [t for t in all_trades(1000) if t["status"] != "OPEN"]
realized = sum(t["pnl"] for t in closed)

# overview KPI strip
if page == "Overview":
    k1,k2,k3,k4 = st.columns(4)
    k1.metric("TOTAL EQUITY", money(equity), f"{(equity/STARTING_CASH-1)*100:+.2f}%")
    k2.metric("VIRTUAL CASH", money(cash_value))
    k3.metric("OPEN P&L", money(unrealized), f"{(unrealized/max(1,sum(p['amount_usd'] for p in enriched_positions))*100):+.2f}%")
    k4.metric("REALIZED P&L", money(realized), f"{len(closed)} closed trades")
    st.write("")
    left, right = st.columns([1.5,1])
    with left:
        st.markdown("<div class='panel-title'>Portfolio performance</div>", unsafe_allow_html=True)
        fig = chart_equity()
        if fig: st.plotly_chart(fig, use_container_width=True, config={"displayModeBar":False})
        else: st.info("Portfolio chart will build as the terminal records snapshots.")
    with right:
        st.markdown("<div class='panel-title'>Execution controls</div>", unsafe_allow_html=True)
        auto = st.toggle("Auto sniper", value=get_setting("auto_enabled","0")=="1")
        set_setting("auto_enabled", "1" if auto else "0")
        st.caption("Auto sniper evaluates tokens after a manual market scan. It does not run as an independent 24/7 worker.")
        st.metric("Open positions", len(enriched_positions), f"max {get_setting('max_positions','4')}")
        st.metric("Scanned tokens", len(rows))
        if st.session_state.get("auto_messages"):
            for msg in st.session_state["auto_messages"][:4]:
                st.caption(msg)
    st.write("")
    st.markdown("<div class='panel-title'>Open positions</div>", unsafe_allow_html=True)
    if enriched_positions:
        p_df = pd.DataFrame(enriched_positions)[["symbol","entry_price","current_price","amount_usd","market_value","pnl","pnl_pct"]]
        p_df.columns = ["Token","Entry","Current","Invested","Value","P&L","P&L %"]
        st.dataframe(p_df, use_container_width=True, hide_index=True,
                     column_config={"P&L":st.column_config.NumberColumn(format="$%.2f"),
                                    "P&L %":st.column_config.NumberColumn(format="%.2f%%")})
    else:
        st.caption("No open positions yet. Scan the market and open a paper position.")

elif page == "Token Scanner":
    st.markdown("<div class='panel-title'>Live token discovery</div>", unsafe_allow_html=True)
    st.caption("Scores are heuristic signals, not predictions. Always inspect the token and liquidity yourself.")
    if rows:
        token_table(rows)
        st.divider()
        st.subheader("Paper order")
        choices = {f"{r['symbol']} · score {r['score']} · {r['address'][:7]}…": r for r in rows}
        selected_label = st.selectbox("Choose token", list(choices.keys()))
        selected = choices[selected_label]
        a,b,c = st.columns([1,1,2])
        with a:
            amount = st.number_input("Order size USD", min_value=1.0, max_value=1000.0,
                                     value=float(get_setting("trade_size","25")), step=5.0)
        with b:
            st.metric("Signal score", f"{selected['score']}/100")
        with c:
            st.markdown(f"<div class='small-muted'>Liquidity {money(selected['liquidity'])} · 24h volume {money(selected['volume'])}<br>{selected['reason']}</div>", unsafe_allow_html=True)
        if st.button("OPEN PAPER POSITION", type="primary"):
            ok,msg = buy_token(selected, amount)
            st.success(msg) if ok else st.error(msg)
            st.rerun()
        if selected.get("url"):
            st.markdown(f"[Open pair on DexScreener]({selected['url']})")
    else:
        st.info("Press SCAN MARKET to load the latest Solana token profiles.")

elif page == "Positions":
    st.markdown("<div class='panel-title'>Position management</div>", unsafe_allow_html=True)
    if enriched_positions:
        for p in enriched_positions:
            pct = p["pnl_pct"]
            with st.container(border=True):
                x,y,z = st.columns([2,1,1])
                x.markdown(f"**{p['symbol']}**  <span class='small-muted'>{p['token_address'][:9]}…</span>", unsafe_allow_html=True)
                x.caption(f"Opened {p['opened_at'][:19].replace('T',' ')} UTC")
                y.metric("Position value", money(p["market_value"]), f"{pct:+.2f}%")
                z.metric("Unrealized P&L", money(p["pnl"]))
                if z.button("CLOSE POSITION", key=f"close_{p['id']}"):
                    ok,result = sell_position(p["id"], p["current_price"])
                    st.success(f"Closed · P&L {money(result)}") if ok else st.error(result)
                    st.rerun()
    else:
        st.info("No open positions.")
    st.caption("Stop loss and take profit are checked when the app refreshes and market data is available.")

elif page == "Trade History":
    st.markdown("<div class='panel-title'>Trade ledger</div>", unsafe_allow_html=True)
    trades = all_trades(1000)
    if trades:
        df = pd.DataFrame(trades)
        cols = ["id","symbol","side","entry_price","exit_price","amount_usd","pnl","status","opened_at","closed_at"]
        df = df[cols]
        df.columns = ["ID","Token","Side","Entry","Exit","Size USD","P&L","Status","Opened","Closed"]
        st.dataframe(df, use_container_width=True, hide_index=True,
                     column_config={"P&L":st.column_config.NumberColumn(format="$%.2f"),
                                    "Size USD":st.column_config.NumberColumn(format="$%.2f"),
                                    "Entry":st.column_config.NumberColumn(format="%.10f"),
                                    "Exit":st.column_config.NumberColumn(format="%.10f")})
        csv = pd.DataFrame(trades).to_csv(index=False).encode("utf-8")
        st.download_button("DOWNLOAD CSV", csv, "flux_trade_history.csv", "text/csv")
    else:
        st.info("No trades recorded yet.")

elif page == "Risk & Settings":
    st.markdown("<div class='panel-title'>Risk engine configuration</div>", unsafe_allow_html=True)
    st.warning("These settings affect simulated trades only. Auto mode is not a guaranteed strategy.")
    with st.form("risk_settings"):
        a,b,c = st.columns(3)
        with a:
            trade_size = st.number_input("Default order size USD", 1.0, 1000.0, float(get_setting("trade_size","25")), 1.0)
            max_pos = st.number_input("Max open positions", 1, 20, int(get_setting("max_positions","4")))
            min_score = st.slider("Minimum auto score", 0, 100, int(get_setting("min_score","72")))
        with b:
            sl = st.number_input("Stop loss %", 1.0, 90.0, float(get_setting("stop_loss","12")), 1.0)
            tp = st.number_input("Take profit %", 1.0, 500.0, float(get_setting("take_profit","35")), 1.0)
            daily = st.number_input("Daily loss limit USD", 1.0, 1000.0, float(get_setting("daily_loss_limit","75")), 1.0)
        with c:
            min_liq = st.number_input("Minimum liquidity USD", 0.0, 10000000.0, float(get_setting("min_liquidity","8000")), 500.0)
            min_vol = st.number_input("Minimum 24h volume USD", 0.0, 10000000.0, float(get_setting("min_volume","5000")), 500.0)
            cooldown = st.number_input("Cooldown hours", 0, 168, int(get_setting("cooldown_hours","2")))
        save = st.form_submit_button("SAVE CONFIGURATION", type="primary")
        if save:
            values = {"trade_size":trade_size,"max_positions":max_pos,"min_score":min_score,
                      "stop_loss":sl,"take_profit":tp,"daily_loss_limit":daily,
                      "min_liquidity":min_liq,"min_volume":min_vol,"cooldown_hours":cooldown}
            for k,v in values.items(): set_setting(k,v)
            st.success("Risk configuration saved")
    st.divider()
    st.subheader("Account & database")
    st.write(f"Starting virtual balance: **{money(get_setting('starting_cash', STARTING_CASH))}**")
    st.write(f"Current virtual cash: **{money(cash())}**")
    st.caption(f"Database file: {DB_FILE}")
    with st.expander("Danger zone"):
        st.error("Resetting deletes all FLUX positions, trades, snapshots and settings.")
        confirm = st.checkbox("I understand this permanently resets this local FLUX database")
        if st.button("RESET FLUX DATABASE", disabled=not confirm):
            with db() as con:
                con.executescript("DROP TABLE IF EXISTS settings; DROP TABLE IF EXISTS positions; DROP TABLE IF EXISTS trades; DROP TABLE IF EXISTS snapshots; DROP TABLE IF EXISTS cooldowns;")
            init_db()
            st.session_state["market_rows"] = []
            st.success("Local FLUX database reset")
            st.rerun()

st.markdown("<hr>", unsafe_allow_html=True)
st.markdown(
    "<div style='display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap'>"
    "<span class='eyebrow'>FLUX // TERMINAL BUILD 1.0</span>"
    "<span class='small-muted'>PAPER TRADING ONLY · NOT FINANCIAL ADVICE · MARKET DATA VIA DEXSCREENER</span>"
    "</div>", unsafe_allow_html=True
)
