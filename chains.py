import httpx, time, asyncio, re, json, sqlite3, os, base64
from datetime import datetime
from labels import label
import addrutil, evmcfg, utxo
from evmcfg import EVM, EVM_CHAINS, NEW as EVM_NEW
# HTTP cache: disposable. On an ephemeral disk (Render free) it is simply rebuilt after restarts.
CACHE_PATH = os.environ.get("CHAINTRACE_CACHE", os.path.join(os.path.dirname(__file__), "cache.sqlite"))
CACHE_MAX_ROWS = int(os.environ.get("CHAINTRACE_CACHE_MAX_ROWS", "20000"))
def _open_cache():
    try:
        os.makedirs(os.path.dirname(CACHE_PATH) or ".", exist_ok=True)
        db = sqlite3.connect(CACHE_PATH, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL"); db.execute("CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY, ts REAL, v TEXT)")
        return db
    except Exception as e:   # corrupt/unwritable -> fall back to in-memory cache
        print("cache.sqlite unavailable, using memory:", e)
        db = sqlite3.connect(":memory:", check_same_thread=False); db.execute("CREATE TABLE cache(k TEXT PRIMARY KEY, ts REAL, v TEXT)"); return db
DB = _open_cache(); DB.execute("PRAGMA cache_size=-4000")
_writes = [0]
WARN = []
BSDEAD = {}   # explorer host -> time it last refused us (Cloudflare challenge / key required); skipped for 15 min
def _bs_base(chain):
    """first usable Blockscout API base for the chain (public instance, then the keyed multichain API), or None"""
    for b in EVM[chain]["bs"]:
        if time.time() - BSDEAD.get(b.split("/api/v2")[0], 0) > 900: return b
    return None
CP_LAST = [None]   # counterparties of the most recent page (read synchronously right after ADDR returns)
NEG = {}
STATS = {"hit": 0, "miss": 0}
class _C:
    def __contains__(self, k):
        r = DB.execute("SELECT ts FROM cache WHERE k=?", (repr(k),)).fetchone(); return bool(r)
    def __getitem__(self, k):
        ts, v = DB.execute("SELECT ts, v FROM cache WHERE k=?", (repr(k),)).fetchone(); return (ts, json.loads(v))
    def __setitem__(self, k, tv):
        DB.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (repr(k), tv[0], json.dumps(tv[1]))); DB.commit()
        _writes[0] += 1
        if _writes[0] % 500 == 0:   # keep disk bounded: drop oldest rows beyond cap
            DB.execute("DELETE FROM cache WHERE k IN (SELECT k FROM cache ORDER BY ts DESC LIMIT -1 OFFSET ?)", (CACHE_MAX_ROWS,)); DB.commit()
_cache = _C()
TTL = 300
LONG = 30 * 86400   # immutable data (old pages, confirmed txs)
SEM = {"mempool.space": asyncio.Semaphore(3), "blockscout": asyncio.Semaphore(6), "solana": asyncio.Semaphore(1), "trongrid": asyncio.Semaphore(3), "xrpl": asyncio.Semaphore(2), "other": asyncio.Semaphore(4)}
def _sem(u):
    if "blockscout" in u or u.startswith(os.environ.get("CHAINTRACE_BS", "https://eth.blockscout.com")) or "explorer.optimism.io" in u: return SEM["blockscout"]   # stalled Blockscout never starves RPC
    if "trongrid.io" in u or "tronstack.io" in u: return SEM["trongrid"]
    if "xrplcluster.com" in u or "ripple.com" in u or "xrpl.org" in u: return SEM["xrpl"]
    return next((v for k, v in SEM.items() if k in u), SEM["other"])
def ts_of(t):
    if t is None: return None
    if isinstance(t, (int, float)): return int(t)
    try: return int(datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp())
    except Exception: return None
def enc(c): return base64.urlsafe_b64encode(json.dumps(c).encode()).decode() if c else None
def dec(c): return json.loads(base64.urlsafe_b64decode(c.encode())) if c else None
client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=6), headers={"User-Agent": "chaintrace-mvp"},
                           limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
# ---- USD prices (CoinGecko free simple-price, cached 10 min) ----
PRICE = {"USDT": 1.0, "USDC": 1.0, "DAI": 1.0, "USDS": 1.0, "PYUSD": 1.0, "FDUSD": 1.0, "TUSD": 1.0, "USDE": 1.0,
         "USDT0": 1.0, "USD₮0": 1.0, "USDC.E": 1.0, "USDBC": 1.0, "BUSD": 1.0, "BSC-USD": 1.0, "AXLUSDC": 1.0}
_price_ts = [0.0]
_price_task = [None]; _cg_fail = [0.0]
CG_IDS = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "TRX": "tron", "XRP": "ripple", "BNB": "binancecoin", "POL": "polygon-ecosystem-token",
          "LTC": "litecoin", "DOGE": "dogecoin", "BCH": "bitcoin-cash"}
ALIAS = {"BTC": ("WBTC", "BTCB", "CBBTC"), "ETH": ("WETH", "STETH"), "SOL": ("WSOL",), "BNB": ("WBNB",), "POL": ("WPOL", "MATIC", "WMATIC")}
def _set_prices(m):
    for k, v in m.items():
        if v:
            PRICE[k] = float(v)
            for a in ALIAS.get(k, ()): PRICE[a] = float(v)
async def _refresh_prices():
    ex = "skipped (failed <1h ago)"
    if time.time() - _cg_fail[0] > 3600:
        try:
            d = await asyncio.wait_for(get("https://api.coingecko.com/api/v3/simple/price?ids=" + ",".join(CG_IDS.values()) + "&vs_currencies=usd", ttl=600), 4)
            m = {k: (d.get(i) or {}).get("usd") for k, i in CG_IDS.items()}
            if not all(m.get(k) for k in ("BTC", "ETH")): raise Exception("incomplete")
            _set_prices(m); _price_ts[0] = time.time(); return
        except Exception as e: ex = e; _cg_fail[0] = time.time()   # CoinGecko often 403/429s shared cloud IPs such as Render
    try:   # fallback: Coinbase spot
        syms = tuple(CG_IDS)
        r = await asyncio.wait_for(asyncio.gather(*[get(f"https://api.coinbase.com/v2/prices/{c}-USD/spot", ttl=600) for c in syms], return_exceptions=True), 5)
        m = {c: float(x["data"]["amount"]) for c, x in zip(syms, r) if isinstance(x, dict) and x.get("data")}
        if not m.get("BTC"): raise Exception("coinbase incomplete")
        _set_prices(m); _price_ts[0] = time.time()
    except Exception as ex2:
        print("price fetch failed:", ex, "| fallback:", ex2); _price_ts[0] = time.time() - 540   # retry in ~1 min
async def ensure_prices():
    """USD prices, refreshed every 10 min; concurrent callers share one in-flight refresh"""
    if time.time() - _price_ts[0] < 600: return PRICE
    if _price_task[0] is None or _price_task[0].done(): _price_task[0] = asyncio.create_task(_refresh_prices())
    try: await asyncio.shield(_price_task[0])
    except Exception: pass
    return PRICE
def usd_of(amount, unit, rate=None):
    p = rate or PRICE.get((unit or "").upper())
    try: return round(float(amount) * float(p), 2) if p and amount is not None else None
    except Exception: return None
import contextvars
FRESH = contextvars.ContextVar("fresh", default=None)   # watchlist checks: cap TTL of mutable data (first pages, balances)
RAW = contextvars.ContextVar("raw", default=None)       # watchlist checks: receive the un-aggregated edges of a page
def _ttl(ttl):
    f = FRESH.get(); return min(ttl, f) if f and ttl < LONG else ttl
MP_MIRROR = "https://blockstream.info/api"   # Esplora API, same paths as mempool.space; used when mempool.space is unreachable
MPDEAD = {"t": 0}
async def get(url, ttl=TTL, **kw):
    if url.startswith("https://mempool.space/api/"):
        alt = MP_MIRROR + url[len("https://mempool.space/api"):]
        if time.time() - MPDEAD["t"] < 600: return await _get(alt, ttl, **kw)
        try: return await _get(url, ttl, **kw)
        except (httpx.TransportError, httpx.TimeoutException) as e: why = type(e).__name__
        except httpx.HTTPStatusError as e:
            if e.response.status_code < 500 and e.response.status_code != 429: raise
            why = f"HTTP {e.response.status_code}"
        except Exception as e:
            if "rate limited" not in str(e): raise
            why = "rate limited"
        MPDEAD["t"] = time.time(); _warn(f"mempool.space unavailable ({why}): using blockstream.info")
        return await _get(alt, ttl, **kw)
    return await _get(url, ttl, **kw)
async def _get(url, ttl=TTL, **kw):
    ttl = _ttl(ttl); k = ("GET", url, str(kw))
    if k in _cache and time.time() - _cache[k][0] < ttl: STATS["hit"] += 1; return _cache[k][1]
    STATS["miss"] += 1
    async with _sem(url):
      for i in range(4):
        if "api.blockscout.com/" in url and evmcfg.BS_KEY: r = await client.get(url, headers={"Authorization": f"Bearer {evmcfg.BS_KEY}"}, **kw)
        else: r = await client.get(url, **kw)
        if r.status_code == 429: await asyncio.sleep(1.5 * (i + 1)); continue
        if r.status_code in (401, 402, 403) and ("blockscout" in url or "explorer.optimism.io" in url):
            BSDEAD[url.split("/api/v2")[0]] = time.time(); _warn(f"explorer refused ({r.status_code}): {url.split('/api/v2')[0]}")
        r.raise_for_status(); break
      if "solana" not in url: await asyncio.sleep(0.15)
    if r.status_code == 429: raise Exception("rate limited")
    d = r.json(); _cache[k] = (time.time(), d); return d
async def rpc(url, method, params, ttl=None):
    k = (url, method, str(params))
    ttl = _ttl(ttl or (LONG if method == "getTransaction" else TTL))
    if k in _cache and time.time() - _cache[k][0] < ttl: STATS["hit"] += 1; return _cache[k][1]
    STATS["miss"] += 1
    async with _sem(url):
      for i in range(5):
        r = await client.post(url, json={"jsonrpc":"2.0","id":1,"method":method,"params":params})
        if r.status_code == 429: await asyncio.sleep(2 * (i + 1)); continue
        r.raise_for_status(); break
      if "solana" in url: await asyncio.sleep(0.12)
    if r.status_code == 429: raise Exception("rate limited")
    j = r.json()
    if "error" in j: raise Exception(j["error"])
    _cache[k] = (time.time(), j["result"]); return j["result"]

def detect(q, chain=None):
    """-> (chain, 'address'|'tx'). 0x values are ambiguous across EVM chains: 'base:0x…' or chain= picks one (default Ethereum)."""
    q = (q or "").strip()
    uq = q[3:] if q.startswith("tx:") else q
    up, _, ur = uq.partition(":")
    if up in utxo.CHAINS:   # "ltc:…", "doge:…", "bch:…" (address or tx hash)
        if re.fullmatch(r"[0-9a-fA-F]{64}", ur): return up, "tx"
        return (up, "address") if utxo.detect_addr(ur, up) == up or (up == "bch" and utxo.validate("bch", ur) is None) else (None, None)
    if uq.lower().startswith("bitcoincash:"): return ("bch", "address") if utxo.cash_decode(uq) else (None, None)
    if chain in utxo.CHAINS:
        if re.fullmatch(r"[0-9a-fA-F]{64}", uq): return chain, "tx"
        if utxo.detect_addr(uq, chain) == chain: return chain, "address"
    pc, rest = evmcfg.split(q)
    if pc:
        if re.fullmatch(r"0x[0-9a-fA-F]{40}", rest): return pc, "address"
        if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", rest): return pc, "tx"
        return None, None
    if q.startswith("tx:"): q = q[3:]
    ev = chain if chain in EVM else "eth"
    if re.fullmatch(r"0x[0-9a-fA-F]{40}", q): return ev, "address"
    if re.fullmatch(r"0x[0-9a-fA-F]{64}", q): return ev, "tx"
    if addrutil.is_tron_address(q): return "tron", "address"
    if addrutil.is_xrp_address(q): return "xrp", "address"
    uc = utxo.detect_addr(q)
    if uc: return uc, "address"
    if re.fullmatch(r"[0-9a-fA-F]{64}", q): return "btc", "tx"   # bare 64-hex: BTC by default; pass chain=tron|xrp to force
    if re.fullmatch(r"(bc1[02-9ac-hj-np-z]{11,71}|[13][1-9A-HJ-NP-Za-km-z]{25,34})", q): return "btc", "address"
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{80,90}", q): return "sol", "tx"
    if re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", q): return "sol", "address"
    return None, None

def node(chain, a, tags=None):
    if chain in utxo.CHAINS and a != "coinbase":
        b = utxo.bare(chain, a); l = label(chain, b, tags); return {"id": utxo.nid(chain, b), "chain": chain, "address": b, **l}
    if chain in EVM_NEW:
        b = evmcfg.bare(a); l = label(chain, b, tags); return {"id": evmcfg.nid(chain, b), "chain": chain, "address": b, **l}
    l = label(chain, a, tags); return {"id": a, "chain": chain, **l}
def is_evm(c): return c in EVM

# ---------------- BTC (mempool.space) ----------------
MP = "https://mempool.space/api"
def btc_edges(tx):
    ins = {}; outs = {}
    for v in tx["vin"]:
        a = (v.get("prevout") or {}).get("scriptpubkey_address") or ("coinbase" if v.get("is_coinbase") else None)
        if a: ins[a] = ins.get(a, 0) + (v.get("prevout") or {}).get("value", 0)
    for o in tx["vout"]:
        a = o.get("scriptpubkey_address")
        if a: outs[a] = outs.get(a, 0) + o["value"]
    return ins, outs
async def btc_address(a, limit=25):
    info = await get(f"{MP}/address/{a}"); txs = (await get(f"{MP}/address/{a}/txs"))[:limit]
    cs, ms = info["chain_stats"], info["mempool_stats"]
    bal = (cs["funded_txo_sum"] - cs["spent_txo_sum"] + ms["funded_txo_sum"] - ms["spent_txo_sum"]) / 1e8
    nodes = {a: node("btc", a)}; edges = []; hist = []; cluster = {a}
    for tx in txs:
        ins, outs = btc_edges(tx)
        sent = ins.get(a, 0); recv = outs.get(a, 0)
        if a in ins:  # common-input-ownership heuristic
            cluster |= {x for x in ins if x != "coinbase"}
            for o, v in outs.items():
                if o != a: edges.append({"source": a, "target": o, "amount": v/1e8, "unit": "BTC", "tx": tx["txid"]})
        else:
            for i, v in ins.items():
                edges.append({"source": i, "target": a, "amount": recv/1e8 if len(ins)==1 else v/1e8, "unit": "BTC", "tx": tx["txid"]})
        hist.append({"tx": tx["txid"], "time": tx["status"].get("block_time"), "delta": (recv - sent)/1e8, "unit": "BTC",
                     "fee": tx.get("fee",0)/1e8, "confirmed": tx["status"]["confirmed"]})
    edges = _agg(edges, 40)
    for e in edges:
        for k in ("source","target"): nodes.setdefault(e[k], node("btc", e[k]))
    return {"chain":"btc","address":a,"balance":bal,"unit":"BTC","tx_count":cs["tx_count"]+ms["tx_count"],
            "txs":hist,"nodes":list(nodes.values()),"edges":edges,"cluster":sorted(cluster)}
async def btc_tx(h):
    tx = await get(f"{MP}/tx/{h}"); ins, outs = btc_edges(tx); nodes = {}; edges = []
    tid = "tx:" + h; bt = tx["status"].get("block_time")
    nodes[tid] = {"id": tid, "chain":"btc","kind":"tx","name":"tx "+h[:10],"tags":[],"risk":0}
    for i, v in ins.items(): edges.append({"source": i, "target": tid, "amount": v/1e8, "unit": "BTC", "tx": h, "time": bt})
    for o, v in outs.items(): edges.append({"source": tid, "target": o, "amount": v/1e8, "unit": "BTC", "tx": h, "time": bt})
    for e in edges:
        for k in ("source","target"): nodes.setdefault(e[k], node("btc", e[k]))
    return {"chain":"btc","tx":h,"fee":tx.get("fee",0)/1e8,"time":tx["status"].get("block_time"),"unit":"BTC",
            "cluster":sorted(x for x in ins if x!="coinbase"),"nodes":list(nodes.values()),"edges":edges,
            "inputs":[{"address":k,"value":v/1e8} for k,v in ins.items()],"outputs":[{"address":k,"value":v/1e8} for k,v in outs.items()]}

def _agg(edges, cap):
    m = {}
    for e in edges:
        k = (e["source"], e["target"])
        t = e.get("time") if isinstance(e.get("time"), (int, float)) else ts_of(e.get("time"))
        if k in m:
            x = m[k]; x["amount"] += e["amount"]; x["count"] += 1
            if t: x["first"] = min(x.get("first") or t, t); x["last"] = max(x.get("last") or t, t)
            if e.get("flags"): x["flags"] = sorted(set(x.get("flags") or []) & set(e["flags"]))   # flagged only if every transfer is
            else: x["flags"] = []
        else: m[k] = {**e, "count": 1, "first": t, "last": t, "flags": list(e.get("flags") or [])}
        if e.get("destination_tag") is not None:   # XRP: keep every tag seen on the aggregated pair (identifies the exchange customer)
            dt = m[k].setdefault("destination_tags", [])
            if e["destination_tag"] not in dt and len(dt) < 25: dt.append(e["destination_tag"])
    return sorted(m.values(), key=lambda e: -e["amount"])[:cap]

# ---------------- ETH (Blockscout + public RPC) ----------------
BS = os.environ.get("CHAINTRACE_BS", "https://eth.blockscout.com/api/v2"); ETH_RPC = "https://ethereum-rpc.publicnode.com"
def _tags(x):
    if not x: return []
    t = [g["name"] for g in ((x.get("metadata") or {}).get("tags") or [])]
    t += [g.get("display_name") or g.get("label") for g in (x.get("public_tags") or [])]
    if x.get("name") and not t: t.append(x["name"])
    return [s for s in t if s]
async def eth_address(a, limit=40):
    info, txs, tts = await asyncio.gather(get(f"{BS}/addresses/{a}"), get(f"{BS}/addresses/{a}/transactions"),
                                          get(f"{BS}/addresses/{a}/token-transfers"), return_exceptions=False)
    try: bal = int(await rpc(ETH_RPC, "eth_getBalance", [a, "latest"]), 16) / 1e18; src = "rpc"
    except Exception: bal = int(info.get("coin_balance") or 0) / 1e18; src = "blockscout"
    al = a.lower(); seen = {}; edges = []; hist = []
    def reg(x):
        if x and x.get("hash"): seen.setdefault(x["hash"], _tags(x))
    reg({**info, "hash": info["hash"]})
    for t in txs.get("items", [])[:limit]:
        f, to = t.get("from"), t.get("to"); reg(f); reg(to)
        v = int(t.get("value") or 0) / 1e18
        if f and to: edges.append({"source": f["hash"], "target": to["hash"], "amount": v, "tx": t["hash"], "unit":"ETH"})
        hist.append({"tx": t["hash"], "time": t.get("timestamp"), "delta": v if (to and to["hash"].lower()==al) else -v,
                     "unit":"ETH", "method": t.get("method"), "status": t.get("status")})
    for t in tts.get("items", [])[:limit]:
        f, to = t.get("from"), t.get("to"); reg(f); reg(to)
        tok = t.get("token") or {}; tot = t.get("total") or {}
        try: v = int(tot.get("value") or 0) / 10 ** int(tot.get("decimals") or tok.get("decimals") or 0)
        except Exception: v = 0
        sym = tok.get("symbol") or "TOKEN"
        if f and to: edges.append({"source": f["hash"], "target": to["hash"], "amount": v, "tx": t.get("transaction_hash"), "unit": sym})
        hist.append({"tx": t.get("transaction_hash"), "time": t.get("timestamp"), "delta": v if (to and to["hash"].lower()==al) else -v, "unit": sym, "method":"token transfer"})
    edges = _agg_unit(edges, 50)
    nodes = {k: node("eth", k, v) for k, v in seen.items() if any(k in (e["source"], e["target"]) for e in edges) or k == info["hash"]}
    tc = info.get("transactions_count")
    try:
        c = await get(f"{BS}/addresses/{a}/counters"); tc = c.get("transactions_count")
    except Exception: pass
    hist.sort(key=lambda h: h.get("time") or "", reverse=True)
    return {"chain":"eth","address":info["hash"],"balance":bal,"balance_source":src,"unit":"ETH","tx_count":tc,
            "is_contract":info.get("is_contract"),"txs":hist[:60],"nodes":list(nodes.values()),"edges":edges}
# ---- noise flags: 'zero' value, 'approval' calls, 'spam' tokens (Blockscout reputation / URL-like names), 'unpriced' tokens
APPROVE = re.compile(r"approv|allowance|setApprovalForAll|permit", re.I)
SPAMNAME = re.compile(r"https?:|www\.|\.(com|io|org|net|xyz|app|site|top|finance|gift)\b|t\.me|claim|reward|visit|airdrop|voucher|\$ ?\d|✅|🎁", re.I)
def token_flags(tok, rate, v):
    fl = []
    if not v: fl.append("zero")
    rep = (tok.get("reputation") or "ok").lower()
    if rep not in ("ok", "") or SPAMNAME.search(f"{tok.get('name') or ''} {tok.get('symbol') or ''}"): fl.append("spam")
    if rate is None and (tok.get("symbol") or "").upper() not in PRICE:
        fl.append("unpriced")
        try: many = int(tok.get("holders_count") or tok.get("holders") or 0) >= 20000
        except Exception: many = False
        if many and "spam" not in fl: fl.append("spam")   # airdrop heuristic: no market price but very widely distributed
    return fl
def _agg_unit(edges, cap):
    m = {}
    for e in edges:
        k = (e["source"], e["target"], e["unit"])
        t = e.get("time") if isinstance(e.get("time"), (int, float)) else ts_of(e.get("time"))
        if k in m:
            x = m[k]; x["amount"] += e["amount"]; x["count"] += 1
            if t: x["first"] = min(x.get("first") or t, t); x["last"] = max(x.get("last") or t, t)
            if e.get("flags"): x["flags"] = sorted(set(x.get("flags") or []) & set(e["flags"]))   # flagged only if every transfer is
            else: x["flags"] = []
        else: m[k] = {**e, "count": 1, "first": t, "last": t, "flags": list(e.get("flags") or [])}
    for e in m.values(): e["usd"] = usd_of(e["amount"], e["unit"], e.pop("rate", None))
    # keep the biggest flows by USD where known, then by frequency
    return sorted(m.values(), key=lambda e: (-(e["usd"] or 0), -e["count"]))[:cap]
def counterparties(chain, focus, agg, raw=None, limit=150):
    """per (counterparty, direction) summary of flows touching `focus`: USD, per-token amounts, tx count, first/last seen, flags"""
    fl = focus.lower() if chain in EVM else focus; cps = {}
    for e in agg:
        s_, t_ = (e["source"].lower(), e["target"].lower()) if chain in EVM else (e["source"], e["target"])
        if s_ == fl and t_ != fl: cp, d = e["target"], "out"
        elif t_ == fl and s_ != fl: cp, d = e["source"], "in"
        else: continue
        if cp.startswith("tx:") or cp == "coinbase": continue
        x = cps.setdefault((cp, d), {"id": cp, "dir": d, "usd": 0.0, "count": 0, "units": {}, "uusd": {}, "ucount": {}, "first": None, "last": None, "flags": None})
        x["usd"] += e.get("usd") or 0; x["count"] += e.get("count", 1)
        x["units"][e["unit"]] = x["units"].get(e["unit"], 0) + (e.get("amount") or 0)
        x["uusd"][e["unit"]] = round(x["uusd"].get(e["unit"], 0) + (e.get("usd") or 0), 2); x["ucount"][e["unit"]] = x["ucount"].get(e["unit"], 0) + e.get("count", 1)
        for k_, fn in (("first", min), ("last", max)):
            if e.get(k_): x[k_] = fn(x[k_] or e[k_], e[k_])
        x["flags"] = sorted(set(e.get("flags") or [])) if x["flags"] is None else sorted(set(x["flags"]) & set(e.get("flags") or []))
    out = sorted(cps.values(), key=lambda x: (-x["usd"], -x["count"]))[:limit]
    for x in out:
        x["usd"] = round(x["usd"], 2); n = node(chain, x["id"])
        x.update(name=n.get("name"), kind=n.get("kind"), risk=n.get("risk"))
        if n.get("sanctions"): x["sanctions"] = [{k: h.get(k) for k in ("short", "entry", "uid", "as_of", "url", "wording")} for h in n["sanctions"]]
        if n.get("reports"): x["reports"] = {"count": n["reports"]["count"], "categories": n["reports"]["categories"]}
    series = []
    for e in (raw or []):
        s_, t_ = (e["source"].lower(), e["target"].lower()) if chain in EVM else (e["source"], e["target"])
        if fl not in (s_, t_) or s_ == t_: continue
        t = e.get("time") if isinstance(e.get("time"), (int, float)) else ts_of(e.get("time"))
        if t: series.append([t, round(usd_of(e.get("amount"), e.get("unit"), e.get("rate")) or 0, 2), "out" if s_ == fl else "in", e["unit"], 1 if e.get("flags") else 0])
    series.sort(); return {"counterparties": out, "series": series[-800:]}
async def eth_tx(h):
    (t, err), (tt_, _) = await asyncio.gather(_cap(get(f"{BS}/transactions/{h}"), BS_TIMEOUT + 3), _cap(get(f"{BS}/transactions/{h}/token-transfers"), BS_TIMEOUT))
    if t is None:   # Blockscout down / 5xx for this tx: decode it from the public RPC instead (same path as the other EVM chains)
        try:
            d = await evm_tx(h, "eth"); d["warnings"] = [f"Ethereum explorer unavailable ({err}): decoded from public RPC (tx + receipt logs; internal transfers not shown)"]; return d
        except Exception: raise Exception(f"Blockscout transaction endpoint unavailable ({err}); try again shortly")
    tts = (tt_ or {}).get("items", [])
    tid = "tx:" + h; nodes = {tid: {"id": tid,"chain":"eth","kind":"tx","name":"tx "+h[:10],"tags":[],"risk":0}}; edges = []
    f, to = t.get("from"), t.get("to")
    for x in (f, to):
        if x: nodes[x["hash"]] = node("eth", x["hash"], _tags(x))
    v = int(t.get("value") or 0) / 1e18
    if f: edges.append({"source": f["hash"], "target": tid, "amount": v, "unit":"ETH", "tx": h})
    if to: edges.append({"source": tid, "target": to["hash"], "amount": v, "unit":"ETH", "tx": h})
    for tt in tts:
        a, b = tt.get("from"), tt.get("to"); tok = tt.get("token") or {}; tot = tt.get("total") or {}
        try: val = int(tot.get("value") or 0) / 10 ** int(tot.get("decimals") or tok.get("decimals") or 0)
        except Exception: val = 0
        for x in (a, b):
            if x: nodes.setdefault(x["hash"], node("eth", x["hash"], _tags(x)))
        if a and b: edges.append({"source": a["hash"], "target": b["hash"], "amount": val, "unit": tok.get("symbol") or "TOKEN", "tx": h})
    sw = None
    try:   # readable DEX swap step (public RPC receipt logs); the raw transfers stay in the graph
        import swaps
        sw = await asyncio.wait_for(swaps.decode(h), 9)
        if sw:
            canon = {k.lower(): k for k in nodes}
            sn, se = swaps.graph(sw, canon, tid)
            nodes[tid].update(kind="swap", name=sn[0]["name"], swap=sw)
            for n_ in sn[1:]: nodes.setdefault(n_["id"], n_)
            keys = {(e["source"], e["target"], e["unit"]) for e in se}
            edges = [e for e in edges if (e["source"], e["target"], e["unit"]) not in keys] + se
    except Exception: sw = None
    return {"chain":"eth","tx":h,"time":t.get("timestamp"),"status":t.get("status"),"method":t.get("method"),
            "fee":int((t.get("fee") or {}).get("value") or 0)/1e18,"unit":"ETH","nodes":list(nodes.values()),"edges":edges, "swaps": [sw] if sw else []}

# ---------------- SOL (public RPC) ----------------
SOL = "https://api.mainnet-beta.solana.com"
SYS = {"11111111111111111111111111111111","ComputeBudget111111111111111111111111111111"}
def sol_transfers(tx):
    """Extract (from, to, amount, unit) from parsed SOL + SPL transfers; token accounts resolved to owners."""
    if not tx: return []
    m = tx["transaction"]["message"]; meta = tx.get("meta") or {}
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in m["accountKeys"]]
    owner = {}; mint = {}
    for b in (meta.get("preTokenBalances") or []) + (meta.get("postTokenBalances") or []):
        owner[keys[b["accountIndex"]]] = b.get("owner"); mint[keys[b["accountIndex"]]] = b.get("mint")
    ins = list(m.get("instructions", []))
    for ii in meta.get("innerInstructions") or []: ins += ii.get("instructions", [])
    out = []
    for i in ins:
        p = i.get("parsed")
        if not isinstance(p, dict) or p.get("type") not in ("transfer", "transferChecked"): continue
        info = p.get("info", {})
        if i.get("program") == "system":
            out.append((info.get("source"), info.get("destination"), int(info.get("lamports", 0))/1e9, "SOL"))
        elif i.get("program") in ("spl-token", "spl-token-2022"):
            s, d = info.get("source"), info.get("destination")
            amt = (info.get("tokenAmount") or {}).get("uiAmount")
            mt = info.get("mint") or mint.get(s) or mint.get(d)
            if amt is None:
                dec = next((b["uiTokenAmount"]["decimals"] for b in (meta.get("postTokenBalances") or []) if b.get("mint")==mt), 0)
                amt = int(info.get("amount", 0)) / 10 ** dec
            unit = SOL_TOKENS.get(mt, (mt or "SPL")[:6] + "…")
            out.append((owner.get(s) or info.get("authority") or s, owner.get(d) or d, amt, unit))
    return [o for o in out if o[0] and o[1]]
SOL_REF_PAGES = int(os.environ.get("CHAINTRACE_SOL_REF_PAGES", "3"))   # extra pages scanned when a page has only zero-movement references
SOL_DEADLINE = float(os.environ.get("CHAINTRACE_SOL_DEADLINE", "17"))
SOL_TOKENS = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v":"USDC","Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB":"USDT",
              "So11111111111111111111111111111111111111112":"wSOL"}
async def sol_address(a, limit=15):
    bal = (await rpc(SOL, "getBalance", [a]))["value"] / 1e9
    sigs = await rpc(SOL, "getSignaturesForAddress", [a, {"limit": limit}])
    edges = []; hist = []
    for s in sigs:
        try: tx = await rpc(SOL, "getTransaction", [s["signature"], {"encoding":"jsonParsed","maxSupportedTransactionVersion":0}])
        except Exception: tx = None
        tr = sol_transfers(tx); d = {}
        for f, t, v, u in tr:
            edges.append({"source": f, "target": t, "amount": v, "unit": u, "tx": s["signature"]})
            if t == a: d[u] = d.get(u, 0) + v
            if f == a: d[u] = d.get(u, 0) - v
        hist.append({"tx": s["signature"], "time": s.get("blockTime"), "delta": round(next(iter(d.values()), 0), 9),
                     "unit": next(iter(d), "SOL"), "status": "error" if s.get("err") else "ok", "method": f"{len(tr)} transfer(s)"})
    edges = _agg_unit(edges, 50); nodes = {a: node("sol", a)}
    for e in edges:
        for k in ("source","target"): nodes.setdefault(e[k], node("sol", e[k]))
    try: tokens = await rpc(SOL, "getTokenAccountsByOwner", [a, {"programId":"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}, {"encoding":"jsonParsed"}])
    except Exception: tokens = {"value": []}
    tb = []
    for t in tokens.get("value", [])[:50]:
        inf = t["account"]["data"]["parsed"]["info"]; amt = inf["tokenAmount"].get("uiAmount") or 0
        if amt: tb.append({"mint": inf["mint"], "symbol": SOL_TOKENS.get(inf["mint"]), "amount": amt})
    return {"chain":"sol","address":a,"balance":bal,"unit":"SOL","tx_count":f"{len(sigs)} (recent)","tokens":tb[:20],
            "txs":hist,"nodes":list(nodes.values()),"edges":edges}
async def sol_tx(sig):
    tx = await rpc(SOL, "getTransaction", [sig, {"encoding":"jsonParsed","maxSupportedTransactionVersion":0}])
    if not tx: raise Exception("transaction not found")
    tid = "tx:" + sig; nodes = {tid: {"id": tid,"chain":"sol","kind":"tx","name":"tx "+sig[:10],"tags":[],"risk":0}}; edges = []
    for f, t, v, u in sol_transfers(tx):
        edges.append({"source": f, "target": t, "amount": v, "unit": u, "tx": sig})
        for x in (f, t): nodes.setdefault(x, node("sol", x))
    return {"chain":"sol","tx":sig,"time":tx.get("blockTime"),"fee":(tx.get("meta") or {}).get("fee",0)/1e9,"unit":"SOL",
            "status":"error" if (tx.get("meta") or {}).get("err") else "ok","nodes":list(nodes.values()),"edges":edges}

ADDR = {"btc": btc_address, "eth": eth_address, "sol": sol_address}
TX = {"btc": btc_tx, "eth": eth_tx, "sol": sol_tx}

# ======== v2: paginated history (overrides v1 address fetchers) ========
def _inrange(t, f, to):
    return t is None or ((f is None or t >= f) and (to is None or t <= to))
def _finish_page(chain, focus, edges, hist, ntags=None, cap=60):
    if RAW.get() is not None: RAW.get()["edges"] = [dict(e) for e in edges]
    raw = edges; agg = _agg_unit([dict(e) for e in edges], 10 ** 9); edges = agg[:cap]; ntags = ntags or {}
    try: CP_LAST[0] = counterparties(chain, focus, agg, raw)
    except Exception as ex: CP_LAST[0] = {"counterparties": [], "series": [], "error": str(ex)}
    nodes = {focus: node(chain, focus, ntags.get(focus))}
    for e in edges:
        for k in ("source", "target"): nodes.setdefault(e[k], node(chain, e[k], ntags.get(e[k])))
    hist.sort(key=lambda h: h.get("time") or 0, reverse=True)
    for h in hist: h["usd"] = usd_of(abs(h.get("delta") or 0), h.get("unit"), h.pop("rate", None))
    return list(nodes.values()), edges, hist

async def btc_page(a, cursor=None):
    if cursor == "__chain__": url = f"{MP}/address/{a}/txs/chain"   # first confirmed page (first page was all mempool)
    else: url = f"{MP}/address/{a}/txs" + (f"/chain/{cursor}" if cursor else "")
    txs = await get(url, ttl=LONG if cursor and cursor != "__chain__" else 900)
    conf = [t for t in txs if t["status"]["confirmed"]]
    nxt = conf[-1]["txid"] if len(conf) >= 25 else None
    if not cursor and len(txs) >= 25 and len(conf) < 25: nxt = conf[-1]["txid"] if conf else "__chain__"   # mempool-heavy first page
    return txs, nxt
async def btc_address(a, cursor=None, f=None, to=None, pages=1):
    out = {"chain": "btc", "address": a, "unit": "BTC"}; await ensure_prices()
    if not cursor:
        info = await get(f"{MP}/address/{a}"); cs, ms = info["chain_stats"], info["mempool_stats"]
        out["balance"] = (cs["funded_txo_sum"] - cs["spent_txo_sum"] + ms["funded_txo_sum"] - ms["spent_txo_sum"]) / 1e8
        out["tx_count"] = cs["tx_count"] + ms["tx_count"]
    edges, hist, cluster = [], [], {a}
    for _ in range(max(1, pages)):
        txs, cursor_n = await btc_page(a, cursor)
        for tx in txs:
            t = tx["status"].get("block_time")
            if not _inrange(t, f, to): continue
            ins, outs = btc_edges(tx); sent = ins.get(a, 0); recv = outs.get(a, 0)
            if a in ins:
                cluster |= {x for x in ins if x != "coinbase"}
                for o, v in outs.items():
                    if o != a: edges.append({"source": a, "target": o, "amount": v/1e8, "unit": "BTC", "tx": tx["txid"], "time": t})
            else:
                for i, v in ins.items():
                    edges.append({"source": i, "target": a, "amount": recv/1e8 if len(ins)==1 else v/1e8, "unit": "BTC", "tx": tx["txid"], "time": t})
            hist.append({"tx": tx["txid"], "time": t, "delta": (recv - sent)/1e8, "unit": "BTC", "fee": tx.get("fee",0)/1e8, "confirmed": tx["status"]["confirmed"]})
        cursor = cursor_n
        oldest = min((x["status"].get("block_time") or 9e12 for x in txs), default=None)
        if not cursor or (f and oldest and oldest < f): cursor = None if (f and oldest and oldest < f) else cursor; break
        if hist: break  # got something in range; let user click "load more"
    out["nodes"], out["edges"], out["txs"] = _finish_page("btc", a, edges, hist); out["cp"] = CP_LAST[0]
    out["cluster"] = sorted(cluster); out["next"] = cursor
    return out

BS_TIMEOUT = float(os.environ.get("CHAINTRACE_BS_TIMEOUT", "9"))      # hard per-call cap for Blockscout info/counters/tx
BS_STREAM_TIMEOUT = float(os.environ.get("CHAINTRACE_BS_STREAM_TIMEOUT", "11"))   # history streams (token-transfers is often ~9s)
ETH_RPCS = EVM["eth"]["rpcs"]   # free, keyless public RPCs (raced)
FAST = contextvars.ContextVar("fast", default=False)   # set by /api/lookup (interactive); traces/scans keep full waits
SOFT = float(os.environ.get("CHAINTRACE_ETH_SOFT", "4"))    # interactive soft deadline for Blockscout history streams
HEDGE = float(os.environ.get("CHAINTRACE_ETH_HEDGE", "2.5"))  # start the Ethplorer hedge after this many seconds
ETHPLORER = "https://api.ethplorer.io"                                 # documented public 'freekey' (no signup), fallback only
async def _cap(coro, t):
    try: return await asyncio.wait_for(coro, t), None
    except Exception as ex: return None, type(ex).__name__ or "error"
INFLIGHT = {}   # (url, kw) -> task; joins duplicate in-flight fetches (e.g. the client's auto-refresh)
def _bg_get(url, cap, ttl=TTL, **kw):
    """start (or join) a capped GET as a background task; awaiting it with asyncio.wait never cancels it,
    so a slow indexer answer still lands in the cache for the follow-up request"""
    k = (url, str(kw)); t = INFLIGHT.get(k)
    if t is None or t.done():
        t = asyncio.create_task(asyncio.wait_for(get(url, ttl=ttl, **kw), cap)); INFLIGHT[k] = t
        def _done(x, k=k):
            if INFLIGHT.get(k) is x: INFLIGHT.pop(k, None)
            if not x.cancelled(): x.exception()   # mark retrieved
        t.add_done_callback(_done)
    return t
def _warn(m):
    WARN.append(m); del WARN[:-200]
def _bs_start(a, path, params, cap, base=None, ka=None):
    if params == "done": return "done"
    if time.time() - NEG.get(f"{ka or a}/{path}/{params}", 0) < 600: return "neg"
    return _bg_get(f"{base or BS}/addresses/{a}/{path}", cap, ttl=LONG if params else 900, params=params or {})
def _bs_take(a, path, params, t):
    """-> (items, next, status) with status None (ok) | 'failed' | 'pending' (still loading in the background)"""
    if t == "done": return [], "done", None
    if t == "neg": return [], params, "failed"
    if not t.done(): return [], params, "pending"
    if t.cancelled() or t.exception() is not None:
        err = "cancelled" if t.cancelled() else (type(t.exception()).__name__ or "error")
        NEG[f"{a}/{path}/{params}"] = time.time(); _warn(f"blockscout {path} unavailable for {a[:10]}: {err}"); return [], params, "failed"
    d = t.result(); return d.get("items", []), (d.get("next_page_params") or "done"), None
async def _bs_stream(a, path, params):
    """one Blockscout history stream; never raises. returns (items, next, failed)"""
    if params == "done": return [], "done", False
    nk = f"{a}/{path}/{params}"
    if time.time() - NEG.get(nk, 0) < 600: return [], params, True
    d, err = await _cap(get(f"{BS}/addresses/{a}/{path}", ttl=LONG if params else 900, params=params or {}), 8 if "internal" in path else BS_STREAM_TIMEOUT)
    if d is None:
        NEG[nk] = time.time(); _warn(f"blockscout {path} unavailable for {a[:10]}: {err}"); return [], params, True
    return d.get("items", []), (d.get("next_page_params") or "done"), False
async def eth_rpc_any(method, params, t=7, chain="eth"):
    """race the chain's free RPCs; first good answer wins"""
    async def one(u):
        r = await rpc(u, method, params)
        if r is None: raise Exception("empty")
        return r
    tasks = [asyncio.create_task(one(u)) for u in EVM[chain]["rpcs"]]
    try:
        for fut in asyncio.as_completed(tasks, timeout=t):
            try: return await fut
            except Exception: continue
    except Exception: pass
    finally:
        for x in tasks: x.cancel()
    return None
async def _ethplorer_history(a, want_eth=True, want_tok=True, base=None, unit="ETH"):
    """fallback history when Blockscout streams fail (native transfers + token transfers, last ~50 each).
    Ethplorer for Ethereum; Binplorer (same API, same public 'freekey') for BNB Smart Chain."""
    base = base or ETHPLORER; nm = "Binplorer" if "binplorer" in base else "Ethplorer"
    al = a.lower(); edges = []; hist = []
    async def none(): return None
    (txs, _), (th, _) = await asyncio.gather(
        _cap(get(f"{base}/getAddressTransactions/{al}", ttl=600, params={"apiKey": "freekey", "limit": 50}) if want_eth else none(), 8),
        _cap(get(f"{base}/getAddressHistory/{al}", ttl=600, params={"apiKey": "freekey", "limit": 50, "type": "transfer"}) if want_tok else none(), 8))
    for t in (txs if isinstance(txs, list) else []):
        fr, too, v = t.get("from"), t.get("to"), float(t.get("value") or 0)
        if fr and too: edges.append({"source": fr, "target": too, "amount": v, "tx": t.get("hash"), "unit": unit, "time": t.get("timestamp")})
        hist.append({"tx": t.get("hash"), "time": t.get("timestamp"), "delta": v if (too or "").lower() == al else -v, "unit": unit, "status": "ok" if t.get("success", True) else "error", "method": f"transfer ({nm.lower()})"})
    for t in ((th or {}).get("operations") or []):
        ti = t.get("tokenInfo") or {}; sym = ti.get("symbol") or "TOKEN"
        try: v = int(t.get("value") or 0) / 10 ** int(ti.get("decimals") or 0)
        except Exception: v = 0
        try: rate = float((ti.get("price") or {}).get("rate")) if ti.get("price") else None
        except Exception: rate = None
        fr, too = t.get("from"), t.get("to")
        if fr and too: edges.append({"source": fr, "target": too, "amount": v, "tx": t.get("transactionHash"), "unit": sym, "time": t.get("timestamp"), "rate": rate})
        hist.append({"tx": t.get("transactionHash"), "time": t.get("timestamp"), "delta": v if (too or "").lower() == al else -v, "unit": sym, "method": f"token transfer ({nm.lower()})", "rate": rate})
    return edges, hist, (isinstance(txs, list) or th is not None)
async def evm_address(a, cursor=None, f=None, to=None, pages=1, chain="eth"):
    a = evmcfg.bare(a); cfg = EVM[chain]; U = cfg["unit"]; BSU = _bs_base(chain); ka = a if chain == "eth" else f"{chain}:{a}"; a0 = a
    deep = cursor[3:] if isinstance(cursor, str) and cursor.startswith("dh:") else None   # page 2+ of a deep-history source (history.py)
    if deep: BSU = None
    out = {"chain": chain, "unit": U, "address": a, "chain_name": cfg["name"]}
    t0 = time.time(); DEADLINE = float(os.environ.get("CHAINTRACE_ETH_DEADLINE", "18")); miss = []; pending = []
    fast = FAST.get() and not cursor and not (f or to)   # interactive first page: soft deadline + background completion
    tm = {}; mark = lambda k: tm.setdefault(k, round(time.time() - t0, 2))
    prices = asyncio.create_task(ensure_prices())        # concurrent with the fetches (was a serial step before them)
    async def _bs_info(path, cap):
        nk = f"{ka}/{path or 'info'}"
        if not BSU or time.time() - NEG.get(nk, 0) < 600: return None
        t = _bg_get(f"{BSU}/addresses/{a}{path}", BS_TIMEOUT + 6 if fast else cap, ttl=900)   # same TTL as the first history page
        done, _ = await asyncio.wait({t}, timeout=cap)
        if not done: return None
        if t.cancelled() or t.exception() is not None: NEG[nk] = time.time(); return None
        return t.result()
    async def _hdr():
        # every source capped and concurrent; any of them may fail without failing the lookup
        rpcs = asyncio.gather(eth_rpc_any("eth_getBalance", [a, "latest"], chain=chain), eth_rpc_any("eth_getCode", [a, "latest"], chain=chain), eth_rpc_any("eth_getTransactionCount", [a, "latest"], chain=chain))
        bsi = asyncio.ensure_future(asyncio.gather(_bs_info("", BS_TIMEOUT), _bs_info("/counters", min(6, BS_TIMEOUT))))
        bal, code, nonce = await rpcs; mark("rpc")
        if fast and bal and code is not None:   # RPC already gave balance/type; Blockscout info only adds the counters
            hd = asyncio.ensure_future(hist_done.wait())   # info/counters get until the history is ready, then a 0.3s grace
            await asyncio.wait({bsi, hd}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            if not bsi.done(): await asyncio.wait({bsi}, timeout=max(0.3, 1.5 - (time.time() - t0)))
            hd.cancel()
            info, cnt = bsi.result() if bsi.done() else (None, None)
            if not bsi.done(): bsi.add_done_callback(lambda x: x.cancelled() or x.exception())   # finishes in the background (cache fill)
        else: info, cnt = await bsi
        mark("info")
        if info: out["address"] = info.get("hash") or a
        elif not (fast and bal) and BSU: miss.append("address info")
        if bal: out["balance"] = int(bal, 16) / 1e18; out["balance_source"] = "rpc"
        elif info: out["balance"] = int(info.get("coin_balance") or 0) / 1e18; out["balance_source"] = "blockscout"
        else: out["balance"] = None; out["balance_source"] = "unavailable"
        out["is_contract"] = info.get("is_contract") if info else (None if code is None else code not in ("0x", "0x0", ""))
        if cnt: out["tx_count"] = cnt.get("transactions_count"); out["token_transfers_count"] = cnt.get("token_transfers_count")
        elif not (fast and nonce) and BSU: miss.append("counters")
        try: cval = int(out.get("tx_count") or 0)
        except Exception: cval = 0
        if nonce and int(nonce, 16) > cval:   # missing/stale Blockscout counter (total txs can't be below outgoing nonce) -> RPC nonce
            out["tx_count"] = int(nonce, 16); out["tx_count_note"] = "outgoing txs (nonce) from RPC"
    hist_done = asyncio.Event()
    hdr = asyncio.create_task(_hdr()) if not cursor else None   # runs concurrently with the history streams
    cur = (None if deep else dec(cursor)) or {"t": None, "k": None, "i": None}
    al = a.lower(); ntags = {}; edges = []; hist = []
    def reg(x):
        if x and x.get("hash"): ntags.setdefault(x["hash"], _tags(x))
    failed = set(); spec = None
    if not cursor and not (f or to):
        known_bad = not BSU or any(time.time() - NEG.get(f"{ka}/{p_}/None", 0) < 600 for p_ in ("transactions", "token-transfers"))
        async def _spec():   # hedge: if Blockscout hasn't answered within HEDGE s, fetch the fallback in parallel (at once if it just failed / no explorer)
            await asyncio.sleep(0 if known_bad else (HEDGE if fast else 5)); return await _fallback_history(chain, a, True, True)
        spec = asyncio.create_task(_spec())
    for _ in range(max(1, pages)):
        caps = {"transactions": BS_STREAM_TIMEOUT, "token-transfers": BS_STREAM_TIMEOUT, "internal-transactions": 8}
        if BSU: st = {p_: _bs_start(a, p_, cur[k_], BS_STREAM_TIMEOUT + 8 if fast else caps[p_], BSU, ka) for p_, k_ in (("transactions", "t"), ("token-transfers", "k"), ("internal-transactions", "i"))}
        else: st = {"transactions": "neg", "token-transfers": "neg", "internal-transactions": "done"}   # no reachable explorer: keyless fallback only
        live = {t for t in st.values() if isinstance(t, asyncio.Task)}
        if fast and live:
            main = {st[p_] for p_ in ("transactions", "token-transfers") if st[p_] in live}
            if main: await asyncio.wait(main, timeout=SOFT)
            if st["internal-transactions"] in live:   # internal txs: a short grace once the main streams are in, never the full soft wait
                await asyncio.wait({st["internal-transactions"]}, timeout=max(0, min(SOFT - (time.time() - t0), 1.5 if main else SOFT)))
            slow = [p_ for p_, t in st.items() if isinstance(t, asyncio.Task) and not t.done()]
            if slow:   # past the soft deadline: use Ethplorer for slow tx/token streams if it answers; never wait on internal txs alone
                hist_slow = [p_ for p_ in slow if p_ != "internal-transactions"]
                got_any = any(isinstance(t, asyncio.Task) and t.done() and not t.cancelled() and t.exception() is None for p_, t in st.items() if p_ != "internal-transactions")
                if hist_slow and spec:
                    try: sp = await asyncio.wait_for(asyncio.shield(spec), max(0.5, BS_STREAM_TIMEOUT - (time.time() - t0)))
                    except Exception: sp = (None, None, False)
                    if not sp[2]:   # fallback failed too: wait for Blockscout up to the normal cap
                        await asyncio.wait({st[p_] for p_ in hist_slow}, timeout=max(0, BS_STREAM_TIMEOUT - (time.time() - t0)))
                elif hist_slow or not got_any:
                    await asyncio.wait({st[p_] for p_ in slow}, timeout=max(0, BS_STREAM_TIMEOUT - (time.time() - t0)))
        elif live: await asyncio.wait(live, timeout=max(caps.values()))
        mark("history")
        (tx, ct, f1), (tt, ck, f2), (it, ci, f3) = [_bs_take(ka, p_, cur[k_], st[p_]) for p_, k_ in (("transactions", "t"), ("token-transfers", "k"), ("internal-transactions", "i"))]
        for n_, fl in (("transactions", f1), ("token transfers", f2), ("internal transactions", f3)):
            if fl == "failed": failed.add(n_)
            elif fl == "pending":
                if fast: pending.append(n_)
                else: failed.add(n_)
        cur = {"t": ct, "k": ck, "i": ci}; times = []
        for t in tx:
            fr, too = t.get("from"), t.get("to"); reg(fr); reg(too); ts = ts_of(t.get("timestamp")); times.append(ts)
            if not _inrange(ts, f, to): continue
            v = int(t.get("value") or 0) / 1e18
            fl = (["zero"] if not v else []) + (["approval"] if APPROVE.search(t.get("method") or "") else [])
            if fr and too: edges.append({"source": fr["hash"], "target": too["hash"], "amount": v, "tx": t["hash"], "unit": U, "time": ts, "flags": fl})
            hist.append({"tx": t["hash"], "time": ts, "delta": v if (too and too["hash"].lower()==al) else -v, "unit": U, "method": t.get("method"), "status": t.get("status"), "flags": fl})
        for t in tt:
            fr, too = t.get("from"), t.get("to"); reg(fr); reg(too); ts = ts_of(t.get("timestamp")); times.append(ts)
            if not _inrange(ts, f, to): continue
            tok = t.get("token") or {}; tot = t.get("total") or {}
            try: v = int(tot.get("value") or 0) / 10 ** int(tot.get("decimals") or tok.get("decimals") or 0)
            except Exception: v = 0
            sym = tok.get("symbol") or "TOKEN"
            try: rate = float(tok.get("exchange_rate")) if tok.get("exchange_rate") else None
            except Exception: rate = None
            fl = token_flags(tok, rate, v)
            if fr and too: edges.append({"source": fr["hash"], "target": too["hash"], "amount": v, "tx": t.get("transaction_hash"), "unit": sym, "time": ts, "rate": rate, "flags": fl, **({"token": tok.get("address_hash") or tok.get("address")} if (tok.get("address_hash") or tok.get("address")) else {})})
            hist.append({"tx": t.get("transaction_hash"), "time": ts, "delta": v if (too and too["hash"].lower()==al) else -v, "unit": sym, "method": "token transfer", "rate": rate, "flags": fl})
        for t in it:
            fr, too = t.get("from"), t.get("to"); reg(fr); reg(too); ts = ts_of(t.get("timestamp")); times.append(ts)
            v = int(t.get("value") or 0) / 1e18
            if not v or not _inrange(ts, f, to): continue
            if fr and too: edges.append({"source": fr["hash"], "target": too["hash"], "amount": v, "tx": t.get("transaction_hash"), "unit": U, "time": ts, "internal": True})
            hist.append({"tx": t.get("transaction_hash"), "time": ts, "delta": v if (too and too["hash"].lower()==al) else -v, "unit": U, "method": "internal"})
        times = [x for x in times if x]
        done = all(v == "done" for v in cur.values())
        if f and times and max(times) < f: done = True
        if done or hist or failed or pending or time.time() - t0 > DEADLINE: break
    hist_done.set()
    if ({"transactions", "token transfers"} & (failed | set(pending))) and (not cursor or deep) and (not (f or to) or not BSU):
        we, wt = "transactions" in (failed | set(pending)), "token transfers" in (failed | set(pending))
        if spec:
            try: e2_, h2_, ok, fsrc = await asyncio.wait_for(spec, 12)
            except Exception: e2_, h2_, ok, fsrc = [], [], False, None
            keep = lambda h_: (we and "token" not in (h_.get("method") or "")) or (wt and "token" in (h_.get("method") or ""))
            e2_ = [e for e in e2_ if (we and e["unit"] == U) or (wt and e["unit"] != U)]; h2_ = [h_ for h_ in h2_ if keep(h_)]
            spec = None
        else: e2_, h2_, ok, fsrc = await _fallback_history(chain, a, we, wt, deep, f, to)
        what = " + ".join(x for x, w in ((f"{U} transfers", we), ("token transfers", wt)) if w)
        cs = {x.lower(): x for e in edges for x in (e["source"], e["target"])}   # reuse checksum forms seen from Blockscout
        for e in e2_: e["source"] = cs.get(e["source"].lower(), e["source"]); e["target"] = cs.get(e["target"].lower(), e["target"])
        if ok: edges += e2_; hist += h2_; out["history_source"] = f"{what} from {fsrc}"; mark("fallback")
        else: out["history_source"] = f"{what} unavailable"
    if spec: spec.cancel()
    if hdr:
        try: await asyncio.wait_for(hdr, max(1, 20 - (time.time() - t0)))
        except Exception: miss.append("header")
        out.setdefault("balance", None)
    try: await asyncio.wait_for(asyncio.shield(prices), 5)
    except Exception: pass
    mark("prices")
    if BSU and chain != "eth" and _bs_base(chain) != BSU and not cursor: BSU = None   # the explorer refused us during this lookup (bot protection)
    if not BSU:   # no explorer for this chain right now: the keyless fallback *is* the source (not a failure); no explorer cursor
        failed -= {"transactions", "token transfers", "internal transactions"}; pending = []
        miss = [m for m in miss if m not in ("internal transactions", "address info", "counters")]
        out["explorer"] = None; out["history_note"] = _NOBS_NOTE.get(cfg["fallback"], "")
        dl = history.LAST.get((chain, a0.lower()))
        if dl and time.time() - dl["t"] < 120:   # a deep-history source served this page: its own cursor + note
            out["history_note"] = f"Full history from {dl['src']}." + (" " + dl["note"] if dl.get("note") else "")
            out["history_deep"] = {"source": dl["src"], "next": bool(dl.get("next"))}
        cur = {"t": "done", "k": "done", "i": "done"}
    else: out["explorer"] = BSU.split("/api/v2")[0]
    # canonical address: from Blockscout info, else the checksummed form seen in edges, else as typed
    if not out.get("address") or out["address"] == a:
        seen = next((x for e in edges for x in (e["source"], e["target"]) if x.lower() == al and x != al), None)
        out["address"] = seen or a
    a = out["address"]
    for e in edges:   # unify case of the focus address across sources
        if e["source"].lower() == al: e["source"] = a
        if e["target"].lower() == al: e["target"] = a
    if chain in EVM_NEW:   # chain-prefixed graph ids ("base:0x…"), checksummed so every source agrees
        from keccak import to_checksum
        cs_ = lambda x: evmcfg.nid(chain, to_checksum(x) if re.fullmatch(r"0x[0-9a-fA-F]{40}", x or "") else x)
        try: out["address_bare"] = to_checksum(a)
        except Exception: out["address_bare"] = a
        for e in edges: e["source"], e["target"] = cs_(e["source"]), cs_(e["target"])
        ntags = {cs_(k): v for k, v in ntags.items()}; a = out["address"] = cs_(a)
    try:
        import swaps   # likely DEX swaps (sent one asset, received another in the same tx): the client asks /api/eth/swaps to decode them
        out["swap_candidates"] = swaps.candidates(a, edges)
    except Exception: pass
    out["nodes"], out["edges"], out["txs"] = _finish_page(chain, a, edges, hist, ntags); out["cp"] = CP_LAST[0]
    out["next"] = None if all(v == "done" for v in cur.values()) or (f and done) else enc(cur)
    if out.get("history_deep"):
        dl = history.LAST.get((chain, a0.lower())) or {}
        out["next"] = ("dh:" + dl["next"]) if dl.get("next") else None
    mark("built"); out["timing"] = tm
    if out.get("history_note"): out["warnings"] = [out["history_note"]]
    if pending:   # still loading from Blockscout in the background; the client re-requests shortly and gets the cached result
        out["pending"] = pending; out["partial"] = True
        out["warnings"] = (out.get("warnings") or []) + [f"Still loading {', '.join(pending)} from Blockscout; this view refreshes automatically"
                           + (f" (meanwhile {out['history_source']})" if out.get("history_source") else "")]
    if failed or miss:
        out["partial"] = True
        out["warnings"] = (out.get("warnings") or []) + [f"Some data unavailable from Blockscout ({', '.join(sorted(failed) + miss)}); showing partial results"
                           + (f" — history from {out['history_source']}" if out.get("history_source") else "")]
    return out

async def eth_address(a, cursor=None, f=None, to=None, pages=1): return await evm_address(a, cursor, f, to, pages, "eth")
_NOBS_NOTE = {"binplorer": "History from Binplorer (BSC twin of Ethplorer, public free key): last ~50 BNB and ~50 token transfers; internal transfers not included",
              "logs": "Explorer API and the keyless full-history source (3xpl) not reachable: history is a recent-window scan of major-token transfers from public RPC logs"
                      " (native-coin transfers not visible except on Polygon). Set ETHERSCAN_API_KEY (Arbitrum/Polygon) or ALCHEMY_API_KEY (any chain), both free, for full history."}
async def sol_address(a, cursor=None, f=None, to=None, pages=1, limit=15):
    out = {"chain": "sol", "address": a, "unit": "SOL"}; t0 = time.time(); await ensure_prices()
    if not cursor:
        out["balance"] = (await rpc(SOL, "getBalance", [a]))["value"] / 1e9
        try: tokens = await asyncio.wait_for(rpc(SOL, "getTokenAccountsByOwner", [a, {"programId":"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}, {"encoding":"jsonParsed"}]), 6)
        except Exception: tokens = {"value": []}
        tb = []
        for t in tokens.get("value", [])[:50]:
            inf = t["account"]["data"]["parsed"]["info"]; amt = inf["tokenAmount"].get("uiAmount") or 0
            if amt: tb.append({"mint": inf["mint"], "symbol": SOL_TOKENS.get(inf["mint"]), "amount": amt})
        out["tokens"] = tb[:20]
    edges, hist = [], []; nxt = cursor; extra = 0; _ = -1
    while True:
        _ += 1
        opts = {"limit": limit}
        if nxt: opts["before"] = nxt
        sigs = await rpc(SOL, "getSignaturesForAddress", [a, opts], ttl=LONG if nxt else 600)
        nxt = sigs[-1]["signature"] if len(sigs) >= limit else None
        stop = False
        for s in sigs:
            if time.time() - t0 > SOL_DEADLINE:   # partial page instead of a proxy timeout; Load more continues from here
                out["partial"] = True; nxt = hist[-1]["tx"] if hist else nxt
                out["warnings"] = [f"Solana RPC is slow right now: showing the {len(hist)} most recent transaction(s) fetched in time; use Load more for the rest"]
                break
            t = s.get("blockTime")
            if to and t and t > to: continue
            if f and t and t < f: stop = True; continue
            try: tx = await rpc(SOL, "getTransaction", [s["signature"], {"encoding":"jsonParsed","maxSupportedTransactionVersion":0}])
            except Exception: tx = None
            tr = sol_transfers(tx); d = {}
            for fr, tt_, v, u in tr:
                edges.append({"source": fr, "target": tt_, "amount": v, "unit": u, "tx": s["signature"], "time": t})
                if tt_ == a: d[u] = d.get(u, 0) + v
                if fr == a: d[u] = d.get(u, 0) - v
            hist.append({"tx": s["signature"], "time": t, "delta": round(next(iter(d.values()), 0), 9), "unit": next(iter(d), "SOL"),
                         "status": "error" if s.get("err") else "ok", "method": f"{len(tr)} transfer(s)"})
        if stop: nxt = None
        # v35: a page whose signatures only *reference* the address (no SOL / token transfer touching it, e.g. offer programs listing a hot
        # wallet as an account) used to end paging, so busy addresses showed an empty graph. Keep going (bounded by pages and the deadline).
        if not nxt or any(a in (e.get("source"), e.get("target")) for e in edges): break
        if out.get("partial") or stop: break
        if _ + 1 >= max(1, pages):
            if extra >= SOL_REF_PAGES or time.time() - t0 > SOL_DEADLINE - 4: break
            extra += 1
            if extra == 1: out.setdefault("warnings", []).append("Solana: the most recent signatures only referenced this address without moving SOL or tokens; older signatures were scanned too.")
    out["nodes"], out["edges"], out["txs"] = _finish_page("sol", a, edges, hist); out["cp"] = CP_LAST[0]
    out["tx_count"] = "paged"; out["next"] = nxt
    return out

ADDR = {"btc": btc_address, "eth": eth_address, "sol": sol_address}

def merge_cp(a, b):
    """merge two counterparties() results (pages)"""
    cp_ = lambda x: dict(x, units=dict(x["units"]), uusd=dict(x.get("uusd") or {}), ucount=dict(x.get("ucount") or {}))
    m = {(x["id"], x["dir"]): cp_(x) for x in a.get("counterparties", [])}
    for x in b.get("counterparties", []):
        k = (x["id"], x["dir"])
        if k not in m: m[k] = cp_(x); continue
        y = m[k]; y["usd"] = round(y["usd"] + x["usd"], 2); y["count"] += x["count"]
        for f_ in ("units", "uusd", "ucount"):
            for u, v in (x.get(f_) or {}).items(): y[f_][u] = y[f_].get(u, 0) + v
        for k_, fn in (("first", min), ("last", max)):
            vals = [v for v in (y.get(k_), x.get(k_)) if v]; y[k_] = fn(vals) if vals else None
        y["flags"] = sorted(set(y.get("flags") or []) & set(x.get("flags") or []))
    ser = sorted((a.get("series") or []) + (b.get("series") or []))
    return {"counterparties": sorted(m.values(), key=lambda x: (-x["usd"], -x["count"]))[:300], "series": ser[-1500:]}

# ---------------- TRON (TronGrid + TronStack fallback) ----------------
TRON_API = ["https://api.trongrid.io", "https://api.tronstack.io"]
TRON_USDT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
TRON_TOKENS = {TRON_USDT: "USDT", "TEkxiTehnzSmSe2XqrBj4w32RUN966rdz8": "USDC", "TPYmHEhy5n8TCEfYGqW2rPxsghSfzghPDn": "USDD"}
def _tron_addr(x):
    if not x: return None
    try: return addrutil.norm_tron(x)
    except Exception: return x if isinstance(x, str) and x.startswith("T") else None
async def _tron_get(path, params=None, ttl=TTL):
    last = None
    for base in TRON_API:
        try:
            return await get(f"{base}{path}", ttl=ttl, params=params or {})
        except Exception as e:
            last = e; WARN.append(f"tron {base.split('//')[1]} {path}: {type(e).__name__}")
    raise Exception(last or "TRON APIs unavailable")
def _tron_native_edges(tx):
    """Extract native TRX TransferContract edges from a TronGrid transaction object."""
    out = []; ts = (tx.get("block_timestamp") or 0) // 1000 or None; tid = tx.get("txID") or tx.get("tx_id")
    ok = all((r.get("contractRet") == "SUCCESS") for r in (tx.get("ret") or [{"contractRet": "SUCCESS"}]))
    if not ok: return out
    for ct in (tx.get("raw_data") or {}).get("contract") or []:
        if ct.get("type") != "TransferContract": continue
        v = (ct.get("parameter") or {}).get("value") or {}
        fr, to = _tron_addr(v.get("owner_address")), _tron_addr(v.get("to_address"))
        amt = int(v.get("amount") or 0) / 1e6
        if fr and to: out.append({"source": fr, "target": to, "amount": amt, "unit": "TRX", "tx": tid, "time": ts})
    return out
async def tron_page(a, cursor=None, kind="native", limit=50):
    """kind=native -> /transactions; kind=trc20 -> /transactions/trc20. cursor is fingerprint."""
    path = f"/v1/accounts/{a}/transactions" + ("/trc20" if kind == "trc20" else "")
    params = {"limit": limit, "only_confirmed": "true"}
    if cursor: params["fingerprint"] = cursor
    d = await _tron_get(path, params, ttl=LONG if cursor else 600)
    items = d.get("data") or []
    nxt = (d.get("meta") or {}).get("fingerprint")
    if not nxt and (d.get("meta") or {}).get("links", {}).get("next"):
        from urllib.parse import urlparse, parse_qs
        nxt = (parse_qs(urlparse(d["meta"]["links"]["next"]).query).get("fingerprint") or [None])[0]
    if len(items) < limit: nxt = None
    return items, nxt
async def tron_address(a, cursor=None, f=None, to=None, pages=1, limit=40):
    a = addrutil.norm_tron(a); out = {"chain": "tron", "address": a, "unit": "TRX"}; await ensure_prices()
    cur = dec(cursor) or {"n": None, "t": None}
    if not cursor:
        try:
            info = await _tron_get(f"/v1/accounts/{a}", ttl=120)
            acc = (info.get("data") or [None])[0] or {}
            out["balance"] = int(acc.get("balance") or 0) / 1e6
            toks = []
            for row in (acc.get("trc20") or []):
                if isinstance(row, dict):
                    for contract, bal in row.items():
                        sym = TRON_TOKENS.get(contract, contract[:6] + "…")
                        try: amt = int(bal) / (10 ** (6 if contract == TRON_USDT else 6))
                        except Exception: amt = 0
                        if amt: toks.append({"contract": contract, "symbol": sym, "amount": amt})
            out["tokens"] = toks[:30]
        except Exception as ex:
            out["balance"] = None; out["warnings"] = [f"TRON account info unavailable: {type(ex).__name__}"]
    edges, hist = [], []; t0 = time.time(); DEADLINE = float(os.environ.get("CHAINTRACE_TRON_DEADLINE", "18"))
    for _ in range(max(1, pages)):
        if time.time() - t0 > DEADLINE: out["partial"] = True; out.setdefault("warnings", []).append("TRON history truncated by time budget; use Load more"); break
        # native + trc20 in parallel
        async def _done(): return [], "done"
        (n_items, n_nxt), (t_items, t_nxt) = await asyncio.gather(
            tron_page(a, cur["n"], "native", limit) if cur["n"] != "done" else _done(),
            tron_page(a, cur["t"], "trc20", limit) if cur["t"] != "done" else _done())
        times = []
        for tx in n_items:
            for e in _tron_native_edges(tx):
                times.append(e.get("time"))
                if not _inrange(e.get("time"), f, to): continue
                edges.append(e)
                delta = e["amount"] if e["target"] == a else -e["amount"]
                hist.append({"tx": e["tx"], "time": e["time"], "delta": delta, "unit": "TRX", "status": "ok", "method": "TransferContract"})
        for t in t_items:
            ts = (t.get("block_timestamp") or 0) // 1000 or None; times.append(ts)
            if not _inrange(ts, f, to): continue
            # TronGrid lists Approvals alongside Transfers; skip non-transfers (max-uint approvals blow up amounts)
            typ = (t.get("type") or t.get("event_name") or "Transfer").lower()
            if "approval" in typ or typ in ("approve",): continue
            fr, too = _tron_addr(t.get("from")), _tron_addr(t.get("to"))
            ti = t.get("token_info") or {}; contract = ti.get("address") or t.get("token_address")
            try:
                raw = int(t.get("value") or 0); decimals = int(ti.get("decimals") or 6)
                # guard against approval leftovers / malformed values
                if raw <= 0 or raw >= 10 ** (decimals + 30): continue
                v = raw / 10 ** decimals
            except Exception: continue
            sym = ti.get("symbol") or TRON_TOKENS.get(contract, "TRC20")
            fl = (["zero"] if not v else []) + (["spam"] if SPAMNAME.search(f"{ti.get('name') or ''} {sym}") else [])
            if fr and too: edges.append({"source": fr, "target": too, "amount": v, "unit": sym, "tx": t.get("transaction_id") or t.get("transaction_hash"), "time": ts, "flags": fl,
                                        **({"token": contract} if contract else {})})
            hist.append({"tx": t.get("transaction_id") or t.get("transaction_hash"), "time": ts,
                         "delta": v if too == a else -v, "unit": sym, "method": "trc20 transfer", "flags": fl})
        cur = {"n": n_nxt or "done", "t": t_nxt or "done"}
        if f and times and max(x for x in times if x) < f: cur = {"n": "done", "t": "done"}
        if (cur["n"] == "done" and cur["t"] == "done") or hist: break
    out["nodes"], out["edges"], out["txs"] = _finish_page("tron", a, edges, hist); out["cp"] = CP_LAST[0]
    out["tx_count"] = "paged"; out["next"] = None if cur["n"] == "done" and cur["t"] == "done" else enc(cur)
    return out
async def tron_tx(h):
    h = h[2:] if h.startswith("0x") else h
    d = await _tron_get(f"/v1/transactions/{h}", ttl=LONG)
    items = d.get("data") if isinstance(d, dict) else None
    tx = (items[0] if items else d) if isinstance(d, dict) else None
    if not tx or not (tx.get("txID") or tx.get("raw_data")):
        # fallback: full-node wallet/gettransactionbyid
        for base in TRON_API:
            try:
                r = await client.post(f"{base}/wallet/gettransactionbyid", json={"value": h}); r.raise_for_status(); tx = r.json(); break
            except Exception: tx = None
        if not tx: raise Exception("TRON transaction not found")
    tid = "tx:" + (tx.get("txID") or h)
    nodes = {tid: {"id": tid, "chain": "tron", "kind": "tx", "name": "tx " + (tx.get("txID") or h)[:10], "tags": [], "risk": 0}}; edges = []
    for e in _tron_native_edges(tx if "raw_data" in tx else {"raw_data": tx.get("raw_data", tx), "txID": h, "ret": [{"contractRet": "SUCCESS"}], "block_timestamp": tx.get("block_timestamp")}):
        edges.append({**e, "tx": h}); 
        for k in ("source", "target"): nodes.setdefault(e[k], node("tron", e[k]))
    # also pull TRC20 transfers for this tx if available
    try:
        info = await _tron_get(f"/v1/transactions/{h}/events", ttl=LONG)
    except Exception: info = None
    ts = (tx.get("block_timestamp") or 0) // 1000 or None
    return {"chain": "tron", "tx": h, "time": ts, "unit": "TRX", "status": "ok",
            "nodes": list(nodes.values()), "edges": edges}

# ---------------- XRP Ledger (public rippled JSON-RPC) ----------------
XRP_RPC = ["https://xrplcluster.com", "https://s2.ripple.com:51234", "https://s1.ripple.com:51234"]
XRP_EPOCH = 946684800   # 2000-01-01 UTC
async def xrp_rpc(method, params, ttl=None):
    last = None
    body = {"method": method, "params": [params]}
    ttl = _ttl(ttl or (LONG if method in ("tx",) else TTL))
    k = ("XRP", method, str(params))
    if k in _cache and time.time() - _cache[k][0] < ttl: STATS["hit"] += 1; return _cache[k][1]
    STATS["miss"] += 1
    for url in XRP_RPC:
        async with SEM["xrpl"]:
            for i in range(3):
                try:
                    r = await client.post(url, json=body)
                    if r.status_code == 429: await asyncio.sleep(1.5 * (i + 1)); continue
                    r.raise_for_status(); j = r.json(); res = j.get("result") or {}
                    if res.get("status") == "error" or res.get("error"):
                        last = Exception(res.get("error_message") or res.get("error") or "xrpl error"); break
                    _cache[k] = (time.time(), res); return res
                except Exception as e:
                    last = e; await asyncio.sleep(0.4 * (i + 1))
        WARN.append(f"xrpl {url}: {type(last).__name__ if last else '?'}")
    raise Exception(last or "XRPL RPCs unavailable")
def _xrp_amount(amt):
    """Return (value, unit, issuer_or_None). Native XRP is drops string; IOUs are {value,currency,issuer}."""
    if isinstance(amt, str): return int(amt) / 1e6, "XRP", None
    if isinstance(amt, dict):
        cur = amt.get("currency") or "IOU"
        if len(cur) == 40:  # hex currency code
            try: cur = bytes.fromhex(cur).rstrip(b"\0").decode("ascii", "ignore") or cur[:6]
            except Exception: cur = cur[:6] + "…"
        try: v = float(amt.get("value") or 0)
        except Exception: v = 0
        return v, cur, amt.get("issuer")
    return 0, "XRP", None
def _xrp_tx_obj(t):
    return t.get("tx") or t.get("tx_json") or t
def _xrp_meta(t):
    return t.get("meta") or t.get("metaData") or {}
def _xrp_time(tx):
    d = tx.get("date")
    return (d + XRP_EPOCH) if isinstance(d, int) else None
def _xrp_payment_edges(t):
    tx = _xrp_tx_obj(t); meta = _xrp_meta(t)
    if tx.get("TransactionType") != "Payment": return []
    if meta.get("TransactionResult") not in (None, "tesSUCCESS"): return []
    delivered = meta.get("delivered_amount") or meta.get("DeliveredAmount") or tx.get("Amount")
    v, unit, issuer = _xrp_amount(delivered)
    fr, to = tx.get("Account"), tx.get("Destination")
    if not fr or not to: return []
    e = {"source": fr, "target": to, "amount": v, "unit": unit, "tx": tx.get("hash"), "time": _xrp_time(tx)}
    if tx.get("DestinationTag") is not None: e["destination_tag"] = tx["DestinationTag"]
    if issuer: e["issuer"] = issuer
    return [e]
async def xrp_address(a, cursor=None, f=None, to=None, pages=1, limit=25):
    if not addrutil.is_xrp_address(a): raise ValueError("not an XRP classic address")
    out = {"chain": "xrp", "address": a, "unit": "XRP"}; await ensure_prices()
    marker = dec(cursor)
    if not cursor:
        try:
            info = await xrp_rpc("account_info", {"account": a, "ledger_index": "validated"}, ttl=120)
            ad = info.get("account_data") or {}
            out["balance"] = int(ad.get("Balance") or 0) / 1e6
            out["tx_count"] = ad.get("Sequence")  # not total txs, but useful activity proxy
            out["sequence"] = ad.get("Sequence")
        except Exception as ex:
            # account not found = unfunded / never activated
            if "actNotFound" in str(ex) or "Account not found" in str(ex):
                out["balance"] = 0; out["warnings"] = ["XRP account not found / unfunded"]
            else:
                out["balance"] = None; out["warnings"] = [f"XRPL account_info: {type(ex).__name__}: {ex}"]
    edges, hist = [], []; t0 = time.time(); DEADLINE = float(os.environ.get("CHAINTRACE_XRP_DEADLINE", "18"))
    for _ in range(max(1, pages)):
        if time.time() - t0 > DEADLINE:
            out["partial"] = True; out.setdefault("warnings", []).append("XRPL history truncated by time budget; use Load more"); break
        params = {"account": a, "ledger_index_min": -1, "ledger_index_max": -1, "limit": limit, "forward": False}
        if marker: params["marker"] = marker
        res = await xrp_rpc("account_tx", params, ttl=LONG if marker else 600)
        txs = res.get("transactions") or []; marker = res.get("marker")
        stop = False
        for t in txs:
            for e in _xrp_payment_edges(t):
                if to and e.get("time") and e["time"] > to: continue
                if f and e.get("time") and e["time"] < f: stop = True; continue
                edges.append(e)
                delta = e["amount"] if e["target"] == a else -e["amount"]
                h = {"tx": e["tx"], "time": e["time"], "delta": delta, "unit": e["unit"], "status": "ok", "method": "Payment"}
                if e.get("destination_tag") is not None: h["destination_tag"] = e["destination_tag"]
                if e.get("issuer"): h["issuer"] = e["issuer"]
                hist.append(h)
        if stop: marker = None
        if not marker or hist: break
    out["nodes"], out["edges"], out["txs"] = _finish_page("xrp", a, edges, hist); out["cp"] = CP_LAST[0]
    # surface destination tags on aggregated edges that still carry them
    out["next"] = enc(marker) if marker else None
    return out
async def xrp_tx(h):
    h = h[2:] if h.startswith("0x") else h
    res = await xrp_rpc("tx", {"transaction": h, "binary": False}, ttl=LONG)
    if res.get("status") == "error" or not (res.get("hash") or res.get("tx_json") or res.get("TransactionType")):
        raise Exception(res.get("error_message") or res.get("error") or "XRP transaction not found")
    # modern rippled returns fields at top level; older wraps in tx_json
    wrapped = {"tx": res if res.get("TransactionType") else res.get("tx_json"), "meta": res.get("meta") or res.get("metaData")}
    if not wrapped["tx"]: wrapped["tx"] = res
    tid = "tx:" + h
    nodes = {tid: {"id": tid, "chain": "xrp", "kind": "tx", "name": "tx " + h[:10], "tags": [], "risk": 0}}; edges = []
    for e in _xrp_payment_edges(wrapped):
        edges.append({**e, "tx": h})
        for k in ("source", "target"): nodes.setdefault(e[k], node("xrp", e[k]))
        if e.get("issuer"): nodes.setdefault(e["issuer"], node("xrp", e["issuer"]))
    return {"chain": "xrp", "tx": h, "time": _xrp_time(wrapped["tx"] or {}), "unit": "XRP",
            "status": "ok" if (_xrp_meta(wrapped).get("TransactionResult") in (None, "tesSUCCESS")) else _xrp_meta(wrapped).get("TransactionResult"),
            "nodes": list(nodes.values()), "edges": edges,
            "destination_tag": (wrapped["tx"] or {}).get("DestinationTag")}


# ---------------- EVM chains beyond Ethereum: keyless fallbacks, RPC tx decoding, tx-chain detection, all-EVM scan ----------------
BINPLORER = "https://api.binplorer.com"
T_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
def _pad(a): return "0x" + "0" * 24 + a.lower()[2:]
def _a32(w): return "0x" + w[-40:].lower()
async def _fallback_history(chain, a, want_native=True, want_tok=True, cursor=None, f=None, to=None):
    """-> (edges, hist, ok, source description). Deep paginated sources first (history.py: keyed Etherscan/Alchemy, keyless 3xpl),
    except Ethereum/BSC without a key (Ethplorer/Binplorer answer faster there); recent-window RPC log scan last."""
    srcs = history.sources(chain)
    if srcs and (cursor or chain not in ("eth", "bsc") or srcs[0] != "3xpl"):
        r = await history.page(chain, a, cursor, f, to); n = 0
        while r["ok"] and (f or to) and not r["hist"] and r["next"] and n < 3:   # date window older than this page: keep paging
            r = await history.page(chain, a, r["next"], f, to); n += 1
        if r["ok"]:
            history.LAST[(chain, a.lower())] = {"t": time.time(), "src": r["src"], "note": r["note"], "next": r["next"]}
            return r["edges"], r["hist"], True, r["src"]
        history.LAST.pop((chain, a.lower()), None)
        if cursor: return [], [], False, f"deep history unavailable ({r['note'][:120]})"
    else: history.LAST.pop((chain, a.lower()), None)
    if chain == "eth":
        e_, h_, ok = await _ethplorer_history(a, want_native, want_tok); return e_, h_, ok, "Ethplorer (fallback, last ~50)"
    if chain == "bsc":
        e_, h_, ok = await _ethplorer_history(a, want_native, want_tok, base=BINPLORER, unit="BNB"); return e_, h_, ok, "Binplorer (last ~50 each)"
    return await _logscan(chain, a, want_native, want_tok)
async def _rpc1(u, method, params, ttl=None, t=8):
    try: return await asyncio.wait_for(rpc(u, method, params, ttl=ttl), t)
    except Exception as ex: return ex
_BTS = {}
async def block_ts(chain, bn):
    k = (chain, bn)
    if k in _BTS: return _BTS[k]
    b = await eth_rpc_any("eth_getBlockByNumber", [hex(bn), False], 6, chain=chain)
    ts = int(b["timestamp"], 16) if b else None
    if ts: _BTS[k] = ts
    if len(_BTS) > 20000: _BTS.clear()
    return ts
async def _logscan(chain, a, want_native=True, want_tok=True):
    """keyless recent-window history: ERC-20 Transfer logs of the chain's major tokens to/from `a` (+ Polygon native POL LogTransfer),
    over a few block windows of the RPC's maximum range. Lead-grade coverage only (recent, major tokens); times read from block headers."""
    cfg = EVM[chain]; L = cfg.get("logs")
    if not L: return [], [], False, "no keyless history source"
    u = L["rpc"]; span = L["span"]; toks = list(evmcfg.TOKENS.get(chain, {}))
    bn = await eth_rpc_any("eth_blockNumber", [], 6, chain=chain)
    if not bn: return [], [], False, "RPC unavailable"
    bn = int(bn, 16); top = bn // span * span; wins = [(top, bn)] + [(top - (i + 1) * span, top - i * span - 1) for i in range(L["windows"] - 1)]
    pa = _pad(a); qs = []
    for lo, hi in wins:
        ttl = LONG if hi < top else 60
        rng = {"fromBlock": hex(lo), "toBlock": hex(hi)}
        if want_tok:
            qs.append((ttl, {**rng, "address": toks, "topics": [T_TRANSFER, pa]}))
            qs.append((ttl, {**rng, "address": toks, "topics": [T_TRANSFER, None, pa]}))
        if want_native and chain == "polygon":
            qs.append((ttl, {**rng, "address": evmcfg.POLYGON_MRC20, "topics": [evmcfg.T_LOGTRANSFER, None, pa]}))
            qs.append((ttl, {**rng, "address": evmcfg.POLYGON_MRC20, "topics": [evmcfg.T_LOGTRANSFER, None, None, pa]}))
    res = await asyncio.gather(*[_rpc1(u, "eth_getLogs", [q], ttl=ttl, t=12) for ttl, q in qs])
    logs, errs = {}, 0
    for r in res:
        if isinstance(r, Exception) or not isinstance(r, list): errs += 1; continue
        for l in r: logs[(l.get("transactionHash"), l.get("logIndex"))] = l
    if errs == len(qs): return [], [], False, f"RPC log scan failed ({type(res[0]).__name__ if res else '?'})"
    blocks = sorted({int(l["blockNumber"], 16) for l in logs.values()}, reverse=True)
    exact = blocks[:40]
    tsl = await asyncio.gather(*[block_ts(chain, b) for b in exact], return_exceptions=True)
    bts = {b: t for b, t in zip(exact, tsl) if isinstance(t, int)}
    try: now_ts = await block_ts(chain, bn)
    except Exception: now_ts = int(time.time())
    btime = (cfg.get("block_time") or {"bsc": 0.75, "arb": 0.25, "base": 2, "polygon": 2, "op": 2}.get(chain, 2))
    edges, hist = [], []; al = a.lower(); toks_info = evmcfg.TOKENS.get(chain, {})
    for l in sorted(logs.values(), key=lambda l: (-int(l["blockNumber"], 16), -int(l.get("logIndex") or "0x0", 16))):
        tp = l.get("topics") or []; b = int(l["blockNumber"], 16)
        ts = bts.get(b); approx = ts is None
        if approx: ts = int((now_ts or time.time()) - (bn - b) * btime)
        if tp[0] == T_TRANSFER and len(tp) == 3:
            sym, dec = toks_info.get(l["address"].lower(), ("TOKEN", 18)); fr, too = _a32(tp[1]), _a32(tp[2])
            v = int(l.get("data") or "0x0", 16) / 10 ** dec; m = "token transfer (RPC logs)"
        elif tp[0] == evmcfg.T_LOGTRANSFER and len(tp) == 4:
            sym = cfg["unit"]; fr, too = _a32(tp[2]), _a32(tp[3]); v = int((l.get("data") or "0x")[2:66] or "0", 16) / 1e18; m = "native transfer (RPC logs)"
        else: continue
        e = {"source": fr, "target": too, "amount": v, "tx": l.get("transactionHash"), "unit": sym, "time": ts, "flags": [] if v else ["zero"]}
        if approx: e["time_approx"] = True
        edges.append(e)
        hist.append({"tx": l.get("transactionHash"), "time": ts, "delta": v if too == al else -v, "unit": sym, "method": m + (" · time approx." if approx else ""), "flags": e["flags"]})
    days = round(len(wins) * span * btime / 86400, 1)
    return edges, hist, True, f"public RPC log scan (last ~{days} days, major tokens{' + native POL' if chain == 'polygon' else ''}; lead-grade)"
async def evm_tx(h, chain):
    """any EVM chain, keyless: public RPC tx + receipt logs (native value, ERC-20 transfers, Polygon native LogTransfer) + DEX swap decode"""
    import swaps
    from keccak import to_checksum
    h = h.lower() if h.startswith("0x") else "0x" + h.lower(); cfg = EVM[chain]; U = cfg["unit"]
    tx, rc = await asyncio.gather(eth_rpc_any("eth_getTransactionByHash", [h], 8, chain=chain), eth_rpc_any("eth_getTransactionReceipt", [h], 8, chain=chain))
    if not tx: raise Exception(f"transaction not found on {cfg['name']}")
    ts = await block_ts(chain, int(tx["blockNumber"], 16)) if tx.get("blockNumber") else None
    cs = lambda x: evmcfg.nid(chain, to_checksum(x)) if x else None
    tid = "tx:" + h; nodes = {tid: {"id": tid, "chain": chain, "kind": "tx", "name": f"{cfg['short']} tx {h[:10]}", "tags": [], "risk": 0}}; edges = []
    fr, to = cs(tx.get("from")), cs(tx.get("to") or (rc or {}).get("contractAddress"))
    for x in (fr, to):
        if x: nodes[x] = node(chain, x)
    v = int(tx.get("value") or "0x0", 16) / 1e18
    if fr: edges.append({"source": fr, "target": tid, "amount": v, "unit": U, "tx": h, "time": ts})
    if to: edges.append({"source": tid, "target": to, "amount": v, "unit": U, "tx": h, "time": ts})
    for l in (rc or {}).get("logs") or []:
        tp = l.get("topics") or []
        if not tp: continue
        if tp[0] == T_TRANSFER and len(tp) == 3:
            sym, dec = await swaps.token(l["address"], chain); a_, b_ = cs(_a32(tp[1])), cs(_a32(tp[2]))
            val = int(l.get("data") or "0x0", 16) / 10 ** dec
        elif chain == "polygon" and tp[0] == evmcfg.T_LOGTRANSFER and len(tp) == 4:
            sym = U; a_, b_ = cs(_a32(tp[2])), cs(_a32(tp[3])); val = int((l.get("data") or "0x")[2:66] or "0", 16) / 1e18
            if val == v and a_ == fr and b_ == to: continue   # the top-level value transfer itself
        else: continue
        for x in (a_, b_): nodes.setdefault(x, node(chain, x))
        edges.append({"source": a_, "target": b_, "amount": val, "unit": sym, "tx": h, "time": ts})
    fee = None
    try:
        fee = int(rc["gasUsed"], 16) * int(rc.get("effectiveGasPrice") or tx.get("gasPrice") or "0x0", 16) / 1e18
        if rc.get("l1Fee"): fee += int(rc["l1Fee"], 16) / 1e18   # OP-stack L1 data fee
    except Exception: pass
    sw = None
    try:
        sw = await asyncio.wait_for(swaps.decode(h, None, chain), 9)
        if sw:
            canon = {evmcfg.bare(k).lower(): k for k in nodes}
            sn, se = swaps.graph(sw, canon, tid, chain)
            nodes[tid].update(kind="swap", name=sn[0]["name"], swap=sw)
            for n_ in sn[1:]: nodes.setdefault(n_["id"], n_)
            keys = {(e["source"], e["target"], e["unit"]) for e in se}
            edges = [e for e in edges if (e["source"], e["target"], e["unit"]) not in keys] + se
    except Exception: sw = None
    st = (rc or {}).get("status")
    return {"chain": chain, "chain_name": cfg["name"], "tx": h, "time": ts, "status": "ok" if st in ("0x1", 1) else ("pending" if not rc else "error"),
            "method": (tx.get("input") or "0x")[:10] if (tx.get("input") or "0x") != "0x" else "transfer", "fee": fee, "unit": U,
            "nodes": list(nodes.values()), "edges": edges, "swaps": [sw] if sw else [], "source": f"{cfg['name']} public RPC (tx + receipt logs)"}
_TXCH = {}
async def detect_tx_chains(h, t=6):
    """which EVM chains know this tx hash (raced over each chain's public RPCs)"""
    h = h.lower() if h.startswith("0x") else "0x" + h.lower()
    if h in _TXCH: return _TXCH[h]
    async def one(c):
        try: r = await eth_rpc_any("eth_getTransactionByHash", [h], t, chain=c); return c if r else None
        except Exception: return None
    found = [c for c in await asyncio.gather(*[one(c) for c in EVM_CHAINS]) if c]
    if found: _TXCH[h] = found
    return found
async def evm_scan(a, t=6):
    """balance / outgoing-tx count / contract code per EVM chain (+ explorer counters where reachable): which chains show activity"""
    a = evmcfg.bare(a); await ensure_prices()
    async def one(c):
        cfg = EVM[c]
        bal, nonce, code = await asyncio.gather(eth_rpc_any("eth_getBalance", [a, "latest"], t, chain=c), eth_rpc_any("eth_getTransactionCount", [a, "latest"], t, chain=c),
                                                eth_rpc_any("eth_getCode", [a, "latest"], t, chain=c))
        row = {"chain": c, "name": cfg["name"], "short": cfg["short"], "unit": cfg["unit"], "color": cfg["color"],
               "balance": int(bal, 16) / 1e18 if bal else None, "nonce": int(nonce, 16) if nonce else None,
               "is_contract": (code not in ("0x", "0x0", "")) if code is not None else None, "tx_count": None, "token_transfers": None,
               "q": evmcfg.nid(c, a), "explorer_url": cfg["ad"] + a, "rpc_ok": bal is not None}
        b = _bs_base(c)
        if b:
            d, _ = await _cap(get(f"{b}/addresses/{a}/counters", ttl=600), 4)
            if d: row["tx_count"] = int(d.get("transactions_count") or 0); row["token_transfers"] = int(d.get("token_transfers_count") or 0); row["counts_source"] = "Blockscout"
        elif c == "bsc":
            d, _ = await _cap(get(f"{BINPLORER}/getAddressInfo/{a.lower()}", ttl=600, params={"apiKey": "freekey"}), 5)
            if d and "countTxs" in d: row["tx_count"] = int(d.get("countTxs") or 0); row["counts_source"] = "Binplorer"; row["tokens_held"] = len(d.get("tokens") or [])
        row["balance_usd"] = usd_of(row["balance"], cfg["unit"])
        row["active"] = bool((row["nonce"] or 0) > 0 or (row["balance"] or 0) > 0 or (row["tx_count"] or 0) > 0 or (row["token_transfers"] or 0) > 0 or row.get("tokens_held"))
        return row
    rows = await asyncio.gather(*[one(c) for c in EVM_CHAINS])
    return {"address": a, "chains": rows, "active": [r["chain"] for r in rows if r["active"]],
            "note": "Activity = balance, outgoing transactions (nonce) or explorer counters > 0. An address that only ever received tokens may show no nonce; "
                    "explorer counters cover that where reachable. The same 0x address on two chains is controlled by the same key only if it is an EOA (not a contract)."}
def _mk_addr(c):
    async def f(a, cursor=None, f=None, to=None, pages=1): return await evm_address(a, cursor, f, to, pages, c)
    f.__name__ = f"{c}_address"; return f
def _mk_tx(c):
    async def f(h): return await evm_tx(evmcfg.bare(h).removeprefix("tx:"), c)
    f.__name__ = f"{c}_tx"; return f

# wire paginated fetchers (overrides any earlier ADDR stubs)
ADDR = {"btc": btc_address, "eth": eth_address, "sol": sol_address, "tron": tron_address, "xrp": xrp_address, **{c: _mk_addr(c) for c in EVM_NEW}}
TX = {"btc": btc_tx, "eth": eth_tx, "sol": sol_tx, "tron": tron_tx, "xrp": xrp_tx, **{c: _mk_tx(c) for c in EVM_NEW}}

# ---------------- Litecoin / Dogecoin / Bitcoin Cash (utxo.py sources; same UTXO model as Bitcoin) ----------------
def _mk_utxo_addr(c):
    async def f(a, cursor=None, f=None, to=None, pages=1):
        await ensure_prices(); unit = utxo.UNIT[c]; focus = utxo.nid(c, a)
        e0 = utxo.validate(c, a)
        if e0: raise ValueError(e0)
        out = {"chain": c, "address": focus, "unit": unit}; edges, hist, cluster, warn = [], [], {focus}, []
        for _ in range(max(1, pages)):
            r = await utxo.page(c, a, cursor)
            if r.get("balance") is not None and "balance" not in out: out["balance"] = r["balance"]; out["tx_count"] = r.get("tx_count")
            if r["source"] and not r["source"].startswith("blockbook"): warn.append(f"{utxo.NAME[c]}: primary source unavailable, data from {r['source']}")
            for t in r["txs"]:
                tm = t["time"]
                if not _inrange(tm, f, to): continue
                ins, outs = t["ins"], t["outs"]; sent = ins.get(focus, 0); recv = outs.get(focus, 0)
                if focus in ins:   # common-input-ownership heuristic (lead)
                    cluster |= {x for x in ins if x != "coinbase"}
                    for o, v in outs.items():
                        if o != focus: edges.append({"source": focus, "target": o, "amount": v / 1e8, "unit": unit, "tx": t["txid"], "time": tm})
                else:
                    for i, v in ins.items():
                        edges.append({"source": i, "target": focus, "amount": recv / 1e8 if len(ins) == 1 else v / 1e8, "unit": unit, "tx": t["txid"], "time": tm})
                hist.append({"tx": t["txid"], "time": tm, "delta": (recv - sent) / 1e8, "unit": unit, "fee": t["fee"] / 1e8, "confirmed": t["confirmed"]})
            cursor = r.get("next")
            oldest = min((x["time"] or 9e12 for x in r["txs"]), default=None)
            if not cursor or (f and oldest and oldest < f): cursor = None if (f and oldest and oldest < f) else cursor; break
            if hist: break
        out["nodes"], out["edges"], out["txs"] = _finish_page(c, focus, edges, hist); out["cp"] = CP_LAST[0]
        out["cluster"] = sorted(cluster); out["next"] = cursor
        if warn: out["warnings"] = list(dict.fromkeys(warn))
        return out
    f.__name__ = f"{c}_address"; return f
def _mk_utxo_tx(c):
    async def f(h):
        t = await utxo.tx(c, h); unit = utxo.UNIT[c]; h = t["txid"]; tid = "tx:" + h; bt = t["time"]
        nodes = {tid: {"id": tid, "chain": c, "kind": "tx", "name": f"{unit} tx {h[:10]}", "tags": [], "risk": 0}}; edges = []
        for i, v in t["ins"].items(): edges.append({"source": i, "target": tid, "amount": v / 1e8, "unit": unit, "tx": h, "time": bt})
        for o, v in t["outs"].items(): edges.append({"source": tid, "target": o, "amount": v / 1e8, "unit": unit, "tx": h, "time": bt})
        for e in edges:
            for k in ("source", "target"):
                if e[k] not in nodes: nodes[e[k]] = node(c, e[k]) if e[k] != "coinbase" else {"id": "coinbase", "chain": c, "name": "coinbase (new coins)", "kind": None, "tags": [], "risk": 0}
        return {"chain": c, "tx": h, "fee": t["fee"] / 1e8, "time": bt, "unit": unit, "source": t.get("source"),
                "cluster": sorted(x for x in t["ins"] if x != "coinbase"), "nodes": list(nodes.values()), "edges": edges,
                "inputs": [{"address": k, "value": v / 1e8} for k, v in t["ins"].items()], "outputs": [{"address": k, "value": v / 1e8} for k, v in t["outs"].items()]}
    f.__name__ = f"{c}_tx"; return f
for _c in utxo.CHAINS: ADDR[_c] = _mk_utxo_addr(_c); TX[_c] = _mk_utxo_tx(_c)
UTXO = ("btc",) + utxo.CHAINS   # chains with inputs/outputs (change detection, common-input heuristic)
def validate_address(chain, a): return utxo.validate(chain, a) if chain in utxo.CHAINS else None
def norm_address(chain, a): return utxo.nid(chain, a) if chain in utxo.CHAINS else a

import history   # deep EVM history sources (imports chains back; resolved at call time)
