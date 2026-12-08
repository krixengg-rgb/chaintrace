from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import asyncio, chains, labels, os, trace, autotrace, deposits, bridges, watch, screen
app = FastAPI(title="ChainTrace")
# ---- auth + rate limiting (public exposure) ----
import secrets, base64, time as _t, collections
from fastapi import Request
from fastapi.responses import JSONResponse, Response
_env = {}
_envf = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(_envf):   # local dev fallback; on Render use env vars
    for _l in open(_envf):
        if "=" in _l: k, v = _l.strip().split("=", 1); _env[k] = v
USER = os.environ.get("CHAINTRACE_USER") or _env.get("CHAINTRACE_USER") or _env.get("CT_USER")
PASS = os.environ.get("CHAINTRACE_PASSWORD") or _env.get("CHAINTRACE_PASSWORD") or _env.get("CT_PASS")
if not USER or not PASS or len(PASS) < 12:
    raise SystemExit("Set CHAINTRACE_USER and CHAINTRACE_PASSWORD (>=12 chars); refusing to start without auth")
RL = collections.defaultdict(collections.deque)   # ip -> request timestamps
LIMITS = {"api": (60, 60), "trace": (6, 60)}         # (requests, seconds)
def _ip(r):
    xff = r.headers.get("x-forwarded-for")   # Render's proxy appends the client IP; first entry is the client
    return (xff.split(",")[0].strip() if xff else None) or r.headers.get("cf-connecting-ip") or (r.client.host if r.client else "?")
@app.middleware("http")
async def guard(request: Request, call_next):
    h = request.headers.get("authorization", "")
    ok = False
    request.state.user = None
    if h.startswith("Basic "):
        try:
            u, _, p = base64.b64decode(h[6:]).decode().partition(":")
            ok = secrets.compare_digest(u, USER) & secrets.compare_digest(p, PASS)
            if ok: request.state.user = {"username": USER, "role": "admin", "bootstrap": True}
            elif u and not secrets.compare_digest(u, USER):   # v39: team users created by an admin (teamdb), never a second bootstrap admin
                import teamdb
                tu = teamdb.get_user(u)
                if tu and not tu["disabled"] and teamdb.verify_password(p, tu["pw_hash"]):
                    ok = True; request.state.user = {"username": tu["username"], "role": tu["role"], "bootstrap": False}
        except Exception: ok = False
    if request.url.path == "/healthz": return await call_next(request)
    if request.url.path in ("/share", "/static/share-view.js", "/static/cytoscape.min.js") and request.method == "GET": return await call_next(request)   # public read-only share viewer (the snapshot travels encrypted in the URL fragment)
    if request.url.path == "/api/share/open" and request.method == "POST":
        q = RL[(_ip(request), "share")]; now = _t.time()
        while q and q[0] < now - 60: q.popleft()
        if len(q) >= 20: return JSONResponse({"detail": "rate limit"}, 429, {"Retry-After": "60"})
        q.append(now); return await call_next(request)
    if request.url.path == "/api/alerts/run":   # scheduler endpoint: bearer token only (ALERTS_TOKEN), never the site password
        tok = os.environ.get("ALERTS_TOKEN") or ""; got = h[7:].strip() if h.startswith("Bearer ") else ""
        q = RL[(_ip(request), "alerts")]; now = _t.time()
        while q and q[0] < now - 60: q.popleft()
        if len(q) >= 10: return JSONResponse({"detail": "rate limit"}, 429, {"Retry-After": "60"})
        q.append(now)
        if not got or len(tok) < 24 or not secrets.compare_digest(got.encode(), tok.encode()):
            return JSONResponse({"detail": "invalid or missing alerts token"}, 401, {"WWW-Authenticate": "Bearer"})
        return await call_next(request)
    if not ok:
        return Response("Authentication required", 401, {"WWW-Authenticate": 'Basic realm="ChainTrace"'})
    path = request.url.path
    if path.startswith("/api/"):
        kind = "trace" if (path in ("/api/trace", "/api/autotrace") and request.method == "POST") else "api"
        n, win = LIMITS[kind]; q = RL[(_ip(request), kind)]; now = _t.time()
        while q and q[0] < now - win: q.popleft()
        if len(q) >= n: return JSONResponse({"detail": f"rate limit: max {n} {kind} requests per {win}s"}, 429, {"Retry-After": str(win)})
        q.append(now)
    return await call_next(request)
MAX_RUNNING_TRACES = 2
LOOKUP_TIMEOUT = float(os.environ.get("CHAINTRACE_LOOKUP_TIMEOUT", "25"))   # stay under proxy timeouts
H = os.path.dirname(__file__)
def finish(d):
    if d.get("tx") and d.get("time"):   # transaction view: give each transfer the block time (reports, timeline and statements need it per flow)
        ts = chains.ts_of(d["time"])
        if ts:
            for e in d.get("edges") or []:
                if not e.get("time") and (not e.get("tx") or str(e.get("tx")).lower() == str(d["tx"]).lower()): e["time"] = ts
    by = {n["id"]: n for n in d["nodes"]}
    focus = d.get("address")
    if focus and focus in by:
        nb = [by[x] for e in d["edges"] for x in (e["source"], e["target"]) if x != focus and x in by]
        d["risk"] = labels.score(by[focus], nb); d["label"] = by[focus]
    else:
        nb = [n for n in d["nodes"] if n.get("kind") != "tx"]
        worst = max(nb, key=lambda n: n["risk"], default=None)
        d["risk"] = labels.score({"risk":0,"kind":None}, nb) if worst else {"score":0,"level":"low","reasons":[]}
    c = d.get("chain")
    if c in deposits.NATIVE:   # suggested (inferred) exchange-deposit labels: display only, never raise risk
        for n in d["nodes"]:
            if not n.get("kind") and not str(n["id"]).startswith("tx:"): deposits.decorate(n, deposits.lookup_batch(c, n["id"]), endpoint_at=9)
        if focus and focus in by and not by[focus].get("kind") and not by[focus].get("suggested") and not d.get("_paged"):
            try: deposits.decorate(by[focus], deposits.suggest(c, focus, d), endpoint_at=9)
            except Exception as ex: print("suggest failed", ex)
        if focus and focus in by and by[focus].get("suggested"): d["suggestion"] = by[focus]["suggested"]
    if c in ("btc", "eth", "sol", "tron", "xrp", "ltc", "doge", "bch"):
        for n in d["nodes"]:
            if not n.get("kind") and not str(n["id"]).startswith("tx:"): bridges.decorate_vault(n, c)   # live THORChain/Maya vaults = bridge
    if c in ("eth", "bsc"):
        import xswap
        for n in d["nodes"]:
            if not str(n["id"]).startswith("tx:"): xswap.decorate(n, c)   # labelled instant swappers (public label sets, cited)
    for n in d["nodes"]: n["flag"] = n.get("kind") in labels.EXPO
    if d.get("cp"): _cp_sugg(c, d["cp"].get("counterparties") or [])
    if d.get("balance") is not None: d["balance_usd"] = chains.usd_of(d["balance"], d.get("unit"))
    d["price_usd"] = chains.PRICE.get((d.get("unit") or "").upper())
    return d
_WARM = {}
_BOOT = _t.time()
def _start_warm():
    """build the inferred-label store and touch the label DB in worker threads, fetch prices (idempotent)"""
    if _WARM: return
    _WARM["dep"] = asyncio.create_task(asyncio.to_thread(deposits.ensure_store))
    _WARM["lbl"] = asyncio.create_task(asyncio.to_thread(lambda: labels.label("eth", "0x28C6c06298d514Db089934071355E5743bf21d60")))
    asyncio.create_task(chains.ensure_prices())
@app.on_event("startup")
async def _warm_up():
    """off the request path and (v34) a few seconds after boot, so on a 0.1-CPU free instance the first page and its bundle are served
    before the label / deposit stores load; a lookup arriving earlier starts the warm-up at once (_warm_wait)."""
    async def later():
        await asyncio.sleep(float(os.environ.get("CHAINTRACE_WARM_DELAY", "3"))); _start_warm()
    asyncio.create_task(later())
    async def _sanc_refresh():   # stale (>24h) sanctions list: rebuild from the official files in a nice'd subprocess, after the warm-up settles
        await asyncio.sleep(int(os.environ.get("CHAINTRACE_SANCTIONS_DELAY", "90")))
        await screen.refresh_if_stale()
    if os.environ.get("CHAINTRACE_SANCTIONS_REFRESH", "1") != "0": asyncio.create_task(_sanc_refresh())
async def _warm_wait(cap=1.0):
    """give a cold-start warm-up at most ~1s; never hold a lookup hostage to the store build (soft deadline is 4s)"""
    _start_warm()
    pend = [t for t in _WARM.values() if not t.done()]
    if pend:
        try: await asyncio.wait(pend, timeout=cap)
        except Exception: pass
    return not (_WARM.get("dep") and not _WARM["dep"].done())
from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=2000)   # 50-75 KB lookup JSON -> ~8-12 KB (local/tunnel; Render's edge also compresses)
@app.get("/api/lookup")
async def lookup(q: str, chain: str | None = None, cursor: str | None = None, date_from: int | None = None, date_to: int | None = None):
    if _t.time() - bridges._vts[0] > 3600: asyncio.create_task(bridges.refresh_vaults())
    if screen.stale() and not screen.S["refreshing"] and os.environ.get("CHAINTRACE_SANCTIONS_REFRESH", "1") != "0" and _t.time() - _BOOT > 120: asyncio.create_task(screen.refresh_if_stale())
    c, kind = chains.detect(q, chain)
    if chain and chain in chains.ADDR and chain not in chains.EVM:
        if kind == "tx" or (not c):
            c = chain; kind = kind or "address"
        elif kind == "address" and chain != c:
            c = chain
    if not c: raise HTTPException(400, "Unrecognised address / tx hash")
    also = None
    if kind == "tx" and c == "eth" and not chain and chains.evmcfg.split(q)[0] is None:
        # a 0x tx hash could be on any EVM chain: ask each chain's public RPC (cached); Ethereum wins ties
        try: found = await asyncio.wait_for(chains.detect_tx_chains(q.strip().removeprefix("tx:")), 7)
        except Exception: found = []
        if found and "eth" not in found: c = found[0]
        also = found or None
    try:
        if kind == "address":
            tok = chains.FAST.set(True)   # interactive: soft deadline, slow Blockscout streams finish in the background
            try: d = await asyncio.wait_for(chains.ADDR[c](q.strip(), cursor=cursor, f=date_from, to=date_to, pages=6 if (date_from or date_to) else 1), LOOKUP_TIMEOUT)
            finally: chains.FAST.reset(tok)
        else:
            await chains.ensure_prices(); d = await asyncio.wait_for(chains.TX[c](q.strip()), LOOKUP_TIMEOUT)
            for e in d["edges"]: e.setdefault("usd", chains.usd_of(e.get("amount"), e.get("unit") or d.get("unit")))
    except asyncio.TimeoutError: raise HTTPException(504, f"{c} data sources too slow right now (>{LOOKUP_TIMEOUT:.0f}s); please retry")
    except Exception as e: raise HTTPException(502, f"{c} upstream error: {e}")
    d["kind"] = kind; t1 = _t.time(); warm = await _warm_wait(); d = finish(d)
    if also: d["found_on"] = also
    if not warm and d.get("chain") in deposits.NATIVE:   # inferred-label store still building after a cold start: client auto-refreshes
        d["pending"] = (d.get("pending") or []) + ["suggested labels"]; d["partial"] = True
        d["warnings"] = (d.get("warnings") or []) + ["Suggested deposit labels still loading after a restart; this view refreshes automatically"]
    if isinstance(d.get("timing"), dict): d["timing"]["finish"] = round(_t.time() - t1, 3)
    return d
def _cp_sugg(c, cps):
    if c not in deposits.NATIVE: return
    for x in cps:
        if not x.get("kind") and not x.get("suggested"):
            s = deposits.lookup_batch(c, x["id"])
            if s: x["suggested"] = {"label": f"{s['entity']} deposit", "entity": s["entity"], "category": "exchange-deposit", "confidence": s["confidence"], "method": s["method"]}
@app.get("/api/counterparties")
async def counterparties(q: str, pages: int = 1, cursor: str | None = None, date_from: int | None = None, date_to: int | None = None, chain: str | None = None):
    """top inflow/outflow counterparties of an address over 1-5 history pages (bounded by a 20s budget)"""
    c, kind = chains.detect(q, chain); q = chains.evmcfg.nid(c, q.strip()) if c in chains.EVM_NEW else q
    if not c or kind != "address": raise HTTPException(400, "counterparties need an address")
    pages = max(1, min(5, pages)); t0 = _t.time(); res = {"counterparties": [], "series": []}; nxt = cursor; n = 0; partial = []
    while n < pages and _t.time() - t0 < 18:
        try: d = await asyncio.wait_for(chains.ADDR[c](q.strip(), cursor=nxt, f=date_from, to=date_to), max(3, 22 - (_t.time() - t0)))
        except Exception as e:
            if n == 0: raise HTTPException(502, f"{c} upstream error: {e}")
            partial.append(f"stopped after {n} page(s): {type(e).__name__}"); break
        res = chains.merge_cp(res, d.get("cp") or {}); n += 1; nxt = d.get("next"); partial += d.get("warnings") or []
        if not nxt: break
    _cp_sugg(c, res["counterparties"])
    return {"chain": c, "address": q.strip(), "pages": n, "next": nxt, "warnings": partial, **res}
@app.post("/api/trace")
async def trace_start(q: str, hops: int = 2, direction: str = "forward", topk: int = 3, max_nodes: int = 120, chain: str | None = None):
    c, kind = chains.detect(q, chain); q = chains.evmcfg.nid(c, q.strip()) if c in chains.EVM_NEW else q
    if not c: raise HTTPException(400, "Unrecognised address / tx hash")
    hops = max(1, min(5, hops)); topk = max(1, min(10, topk)); max_nodes = max(10, min(400, max_nodes))
    if direction not in ("forward", "backward", "both"): raise HTTPException(400, "bad direction")
    if sum(1 for j in trace.JOBS.values() if j["status"] in ("queued", "running")) >= MAX_RUNNING_TRACES:
        raise HTTPException(429, "too many traces running, try again shortly")
    return {"job": trace.start(q.strip(), hops, direction, topk, max_nodes)}
@app.post("/api/autotrace")
async def autotrace_start(q: str, direction: str = "forward", max_hops: int = 6, max_nodes: int = 150, max_secs: int = 120,
                          min_usd: float = 100, topk: int = 3, skip_unpriced: bool = True, follow_bridges: bool = False, follow_change: bool = False, chain: str | None = None, stables: bool = False):
    c, kind = chains.detect(q, chain); q = chains.evmcfg.nid(c, q.strip()) if c in chains.EVM_NEW else q
    if not c: raise HTTPException(400, "Unrecognised address / tx hash")
    if direction not in ("forward", "backward"): raise HTTPException(400, "direction must be forward or backward")
    max_hops = max(1, min(8, max_hops)); max_nodes = max(10, min(250, max_nodes)); max_secs = max(15, min(240, max_secs))
    topk = max(1, min(6, topk)); min_usd = max(0.0, min_usd)
    if sum(1 for j in trace.JOBS.values() if j["status"] in ("queued", "running")) >= MAX_RUNNING_TRACES:
        raise HTTPException(429, "too many traces running, try again shortly")
    return {"job": autotrace.start(q.strip(), direction, max_hops, max_nodes, max_secs, min_usd, topk, skip_unpriced, follow_bridges, follow_change, stables)}
@app.get("/api/trace/{job}")
def trace_get(job: str):
    j = trace.JOBS.get(job)
    if not j: raise HTTPException(404, "no such job")
    return j
@app.delete("/api/trace/{job}")
def trace_cancel(job: str):
    if job not in trace.JOBS: raise HTTPException(404, "no such job")
    return {"cancelled": trace.cancel(job)}
@app.get("/api/bridge")
async def bridge(q: str | None = None, tx: str | None = None, chain: str | None = None, anchor: str | None = None, heuristic: str = "auto"):
    """Cross-chain match for a bridge transaction (either side) or an address's bridge activity.
    Deterministic = linked by the bridge's own indexer (message/order id). Heuristic = amount/time/same-address lead only."""
    q = (q or tx or "").strip()
    c, kind = chains.detect(q, chain)
    if not c: raise HTTPException(400, "Give a transaction hash (ETH/BTC/SOL) or an address")
    q = chains.evmcfg.bare(q).removeprefix("tx:")
    try:
        if kind == "tx": d = await asyncio.wait_for(bridges.match_tx(q, c if c in chains.EVM_NEW else None, "always" if heuristic == "always" else heuristic.lower() not in ("false", "0", "off", "no")), LOOKUP_TIMEOUT - 1)
        else: d = await asyncio.wait_for(bridges.match_address(q, c), LOOKUP_TIMEOUT - 1)
    except asyncio.TimeoutError: raise HTTPException(504, f"bridge indexers too slow right now (>{LOOKUP_TIMEOUT - 1:.0f}s); please retry")
    except ValueError as e: raise HTTPException(400, str(e))
    d = dict(d)
    for m in d.get("matches", []) + d.get("heuristic", []):
        nodes, edges = bridges.fragment(m, anchor, "dst" if m.get("side", "src") == "src" else "src")
        for n in nodes: n["flag"] = n.get("kind") in labels.EXPO
        m["graph"] = {"nodes": nodes, "edges": edges}
    d["caveat"] = "Deterministic = linked by the bridge's own indexer. Heuristic = lead only (amount/time/address coincidence), not evidence."
    return d
@app.get("/api/xswap")
async def xswap_api(tx: str, chain: str | None = None, anchor: str | None = None, heuristic: bool = True):
    """Cross-chain swap tracing for one input tx: deterministic protocol matches (THORChain/Maya via Midgard, Chainflip swap API)
    plus heuristic instant-swapper leads (labelled swapper payouts matched by timing + USD value). Heuristic = lead only."""
    import xswap
    q = chains.evmcfg.bare(tx.strip()).removeprefix("tx:")
    c, kind = chains.detect(q, chain)
    if kind != "tx": raise HTTPException(400, "Give the transaction hash of the payment into the swap (BTC/ETH/SOL/TRON/EVM)")
    out = {"query": q, "chain": c, "deterministic": [], "tried": [], "heuristic": None,
           "caveat": "Deterministic = linked by the protocol's own indexer (THORChain/Maya memo, Chainflip swap id). Instant-swapper matches are heuristic leads only, not evidence."}
    async def det():
        if c not in ("eth", "btc", "sol") and c not in chains.EVM_NEW: return
        try: d = await asyncio.wait_for(bridges.match_tx(q, c if c in chains.EVM_NEW else None, heuristic=False), 15)
        except Exception as e: out["tried"].append({"provider": "swap indexers", "ok": False, "error": f"{type(e).__name__}: {e}"[:120]}); return
        out["tried"] += d.get("tried", [])
        for m in d.get("matches", []):
            m = dict(m); m["swap"] = (m["src"].get("unit") or "") != (m["dst"].get("unit") or "") or m["provider"] in ("midgard", "chainflip")
            nodes, edges = bridges.fragment(m, anchor, "dst" if m.get("side", "src") == "src" else "src")
            for e in edges: e.update(swap=m["swap"], method="deterministic")
            for n in nodes: n["flag"] = n.get("kind") in labels.EXPO
            m["graph"] = {"nodes": nodes, "edges": edges}; out["deterministic"].append(m)
    async def heu():
        if not heuristic: return
        try: r = await asyncio.wait_for(xswap.leads(q, lookup, c, budget=26), 36)
        except asyncio.TimeoutError: out["heuristic"] = {"candidates": [], "notes": ["instant-swapper search timed out; retry (results are cached)"], "lead": xswap.LEAD}; return
        except Exception as e: out["heuristic"] = {"candidates": [], "notes": [f"instant-swapper search failed: {type(e).__name__}: {str(e)[:120]}"], "lead": xswap.LEAD}; return
        for x in r.get("candidates", []):
            ns, es = xswap.fragment(r, x)
            for n in ns: n["flag"] = n.get("kind") in labels.EXPO
            x["graph"] = {"nodes": ns, "edges": es}
        out["heuristic"] = r
    await asyncio.gather(det(), heu())
    if out["deterministic"] and out["heuristic"]: out["heuristic"]["notes"] = ["A deterministic protocol match exists: prefer it over the heuristic leads."] + out["heuristic"].get("notes", [])
    return out
WATCH_MAX = 8                        # addresses per /api/watch/check call (client batches + staggers the rest)
_WATCH_SEM = asyncio.Semaphore(2)    # concurrent watch batches across all clients
@app.post("/api/watch/check")
async def watch_check(request: Request):
    """stateless watchlist check: {items:[{id, address, chain?, name, ref, rules, cursor?, since?}]} -> new events + updated cursors.
    Nothing is stored server-side; the watchlist and cursors live with the caller (browser IndexedDB or watch_check.py)."""
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    items = p.get("items") if isinstance(p, dict) else None
    if not isinstance(items, list) or not items: raise HTTPException(400, "expected {items:[...]}")
    if len(items) > WATCH_MAX: raise HTTPException(413, f"max {WATCH_MAX} addresses per check; send the rest in later batches")
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("address"), str) or len(it["address"]) > 100: raise HTTPException(400, "each item needs an address")
        cur = it.get("cursor")
        if cur is not None and (not isinstance(cur, dict) or len(cur.get("seen") or []) > 400): raise HTTPException(400, "bad cursor")
    t0 = _t.time()
    async with _WATCH_SEM:
        res = await watch.check_many(items, budget=max(6.0, LOOKUP_TIMEOUT - 4 - (_t.time() - t0)))
    return {"checked_at": int(_t.time()), "elapsed": round(_t.time() - t0, 1), "results": res, "rules_help": {"cats": watch.CATS, "default": watch.DEFAULT_RULES}}
_REPORT_SEM = asyncio.Semaphore(1)   # one PDF at a time (512 MB hosts)
@app.post("/api/report")
async def make_report(request: Request):
    """case JSON (graph, notes, labels, trace summary, query log, PNG) -> PDF investigation report"""
    if int(request.headers.get("content-length") or 0) > 20 * 1024 * 1024: raise HTTPException(413, "case payload too large (max 20 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {case, nodes[], edges[], ...}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large for a report (max 3000 nodes / 6000 edges)")
    import report   # lazy: fpdf2/Pillow only loaded when a report is requested
    async with _REPORT_SEM:
        try: pdf, info = await asyncio.wait_for(report.build(p), LOOKUP_TIMEOUT + 20)
        except asyncio.TimeoutError: raise HTTPException(504, "report generation timed out")
    import re as _re
    name = _re.sub(r"[^A-Za-z0-9._-]+", "_", ((p.get("meta") or {}).get("ref") or (p.get("case") or {}).get("name") or "case"))[:60]
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="ChainTrace-report-{name}.pdf"',
        "X-Report-SHA256": info["pdf_sha256"], "X-Case-SHA256": info["case_sha256"], "X-Report-Pages": str(info["pages"]),
        "Access-Control-Expose-Headers": "X-Report-SHA256, X-Case-SHA256, X-Report-Pages"})
@app.post("/api/loss")
async def victim_loss(request: Request):
    """victim-loss calculator / fund-flow summary over the graph the browser holds.
    Body: {nodes[], edges[], case{labels}, loss:{victims[], victim_txs[], suspect, method: proportional|fifo|lifo}}"""
    if int(request.headers.get("content-length") or 0) > 8 * 1024 * 1024: raise HTTPException(413, "payload too large (max 8 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list) or not isinstance(p.get("loss"), dict): raise HTTPException(400, "expected {nodes[], edges[], loss{...}}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large (max 3000 nodes / 6000 edges)")
    import loss
    try: return await asyncio.wait_for(loss.compute(p, p["loss"]), LOOKUP_TIMEOUT + 10)
    except ValueError as ex: raise HTTPException(400, str(ex))
    except asyncio.TimeoutError: raise HTTPException(504, "loss calculation timed out")
@app.post("/api/prodorder")
async def prod_order(request: Request, format: str = "json"):
    """production-order draft list: likely exchange deposit addresses in the browser's graph, per exchange (draft lead list, not evidence).
    Body: {nodes[], edges[], case{labels}, opts:{check: bool (bounded live check of unlabelled end-points)}}"""
    if int(request.headers.get("content-length") or 0) > 8 * 1024 * 1024: raise HTTPException(413, "payload too large (max 8 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {nodes[], edges[]}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large (max 3000 nodes / 6000 edges)")
    import prodorder
    o = p.get("opts") if isinstance(p.get("opts"), dict) else {}
    o = {"check": bool(o.get("check")), "max_checks": max(1, min(10, int(o.get("max_checks") or 8))), "budget": 18}
    try: r = await asyncio.wait_for(prodorder.draft(p, o), LOOKUP_TIMEOUT + 10)
    except asyncio.TimeoutError: raise HTTPException(504, "production-order list timed out")
    if format == "csv": return Response(prodorder.to_csv(r), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=production_order_draft.csv"})
    return r
@app.get("/api/btc/change")
async def btc_change(tx: str, min_conf: float = 0.6):
    """change-address heuristics for one Bitcoin transaction (heuristic lead, not attribution)"""
    import re as _re, peel
    if not _re.fullmatch(r"[0-9a-fA-F]{64}", tx.strip()): raise HTTPException(400, "give a Bitcoin transaction hash")
    try: return await asyncio.wait_for(peel.change(tx.strip().lower(), max(0.5, min(0.95, min_conf))), LOOKUP_TIMEOUT)
    except asyncio.TimeoutError: raise HTTPException(504, "mempool.space too slow right now; retry")
    except Exception as ex: raise HTTPException(502, f"btc upstream error: {ex}")
@app.get("/api/btc/cluster")
async def btc_cluster(address: str, depth: int = 2, change: bool = False, max_txs: int = 200, max_addrs: int = 150, max_secs: float = 20):
    """'likely same wallet': common-input-ownership clustering with CoinJoin exclusion, optional change heuristic. Bounded. Heuristic lead."""
    import cluster
    a = address.strip()
    if chains.detect(a) != ("btc", "address"): raise HTTPException(400, "give a Bitcoin address")
    secs = max(5.0, min(float(max_secs), LOOKUP_TIMEOUT - 3))
    try: return await asyncio.wait_for(cluster.cluster(a, max(1, min(3, depth)), max(10, min(400, max_txs)), max(5, min(300, max_addrs)), 2, secs, change), secs + 4)
    except asyncio.TimeoutError: raise HTTPException(504, "clustering timed out; retry (results are cached) or lower the caps")
    except Exception as ex: raise HTTPException(502, f"btc upstream error: {ex}")
@app.get("/api/exposure")
async def exposure_api(q: str, chain: str = None, hops: int = 2, k: int = 6):
    """mixer / privacy / no-KYC swap / gambling exposure, direct and n-hop indirect, % of value. Labels from cited public sources. Indicative lead."""
    import exposure
    try: return await asyncio.wait_for(exposure.compute(q.strip(), chain or None, max(1, min(4, hops)), max(2, min(10, k)), LOOKUP_TIMEOUT - 4), LOOKUP_TIMEOUT + 2)
    except ValueError as ex: raise HTTPException(400, str(ex))
    except asyncio.TimeoutError: raise HTTPException(504, "exposure search timed out; retry (lookups are cached) or lower the hops")
    except Exception as ex: raise HTTPException(502, f"upstream error: {type(ex).__name__}: {ex}")
@app.get("/api/risk")
async def risk_api(q: str, chain: str = None, hops: int = 2):
    """per-address risk score 0-100 with a transparent weighted breakdown. Indicative lead, not evidence."""
    import risk
    async def lk(a, c): return await lookup(a, c)
    try: return await asyncio.wait_for(risk.compute(q.strip(), chain or None, lk, max(1, min(3, hops)), LOOKUP_TIMEOUT - 4), LOOKUP_TIMEOUT + 4)
    except ValueError as ex: raise HTTPException(400, str(ex))
    except HTTPException: raise
    except asyncio.TimeoutError: raise HTTPException(504, "risk scoring timed out; retry (lookups are cached)")
    except Exception as ex: raise HTTPException(502, f"upstream error: {type(ex).__name__}: {ex}")
@app.get("/api/scampattern")
async def scampattern_api(q: str, chain: str = None, chainabuse: bool = False):
    """fake-recovery / pig-butchering pattern flags for one address + public scam reports with sources. Heuristic lead, not evidence.
    chainabuse=1 makes one live Chainabuse call when CHAINABUSE_API_KEY is set (cached 7 days); otherwise only cached reports are used."""
    import scampattern
    try: d = await asyncio.wait_for(lookup(q.strip(), chain or None), LOOKUP_TIMEOUT)
    except HTTPException: raise
    except asyncio.TimeoutError: raise HTTPException(504, "lookup timed out; retry (results are cached)")
    if d.get("kind") != "address": raise HTTPException(400, "give an address")
    ca = None
    if d.get("chain") in chains.ADDR:
        try: ca = await screen.chainabuse(d["chain"], d["address"], call=chainabuse)
        except Exception: ca = None
    return scampattern.analyse(d, ca)
@app.get("/api/stable")
async def stable_api(q: str, chain: str = None):
    """USDT / USDC view of an address: issuer blacklist / freeze status (read on-chain) + stablecoin flows per token."""
    import stable
    c, kind = chains.detect(q, chain)
    if kind != "address": raise HTTPException(400, "give an address")
    d, bl = await asyncio.gather(lookup(q, chain), asyncio.wait_for(stable.blacklist(c, q.strip()), 15), return_exceptions=True)
    if isinstance(d, Exception): raise d if isinstance(d, HTTPException) else HTTPException(502, f"upstream error: {d}")
    return {"address": d.get("address"), "chain": d.get("chain"), "blacklist": bl if not isinstance(bl, Exception) else [], "blacklist_error": None if not isinstance(bl, Exception) else f"{type(bl).__name__}: {bl}",
            "flows": stable.summary(d), "official": [{"chain": k[0], "token": k[1], "symbol": v[0], "issuer": v[2], "source": v[3]} for k, v in stable.OFFICIAL.items() if k[0] == d.get("chain")],
            "note": "Blacklist status is read live from the token contracts (deterministic). Flows cover the fetched history only. Cross-chain hops: Circle CCTP matches are deterministic (Circle attestation); other bridge matches marked heuristic are leads only."}
@app.get("/api/cctp")
async def cctp_api(tx: str):
    """Circle CCTP burn -> mint match for a burn or mint transaction (deterministic, Circle attestation + on-chain re-check)."""
    import stable
    try: return {"query": tx.strip(), "matches": await asyncio.wait_for(stable.cctp_tx(tx.strip()), LOOKUP_TIMEOUT)}
    except asyncio.TimeoutError: raise HTTPException(504, "CCTP lookup timed out; retry")
@app.post("/api/share")
async def share_create(request: Request, ttl: str = "7d", notes: bool = False, labels_: bool = False, preview: bool = False):
    """make a signed, expiring, read-only link for the snapshot in the body (case payload). Nothing is stored server-side."""
    import share
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    lab = labels_ or request.query_params.get("labels") in ("1", "true")
    try: r = share.make(p, ttl, notes, lab, preview)
    except share.ShareError as ex: raise HTTPException(ex.code, str(ex))
    if not preview: r["url"] = str(request.base_url).rstrip("/").replace("http://", "https://" if request.headers.get("x-forwarded-proto") == "https" else "http://") + "/share#t=" + r["token"]
    return r
@app.post("/api/share/open")
async def share_open(request: Request):
    """public: decrypt + verify a share token (read-only snapshot). Rate limited."""
    import share
    try: tok = (await request.json()).get("token")
    except Exception: raise HTTPException(400, "body must be JSON")
    try: return share.open_token(tok)
    except share.ShareError as ex: raise HTTPException(ex.code, str(ex))
@app.get("/share")
async def share_page():
    return FileResponse(os.path.join(H, "static", "share.html"), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})
@app.get("/api/btc/peel")
async def btc_peel(q: str, max_hops: int = 12, min_conf: float = 0.6):
    """follow likely change outputs (peel chain) from a BTC tx or address; peeled payments are branches. Heuristic lead."""
    import peel
    try: return await asyncio.wait_for(peel.follow(q.strip(), max(1, min(25, max_hops)), max(0.5, min(0.95, min_conf)), budget=LOOKUP_TIMEOUT - 4), LOOKUP_TIMEOUT + 2)
    except ValueError as ex: raise HTTPException(400, str(ex))
    except asyncio.TimeoutError: raise HTTPException(504, "peel-chain search timed out; retry or start nearer the end")
    except Exception as ex: raise HTTPException(502, f"btc upstream error: {ex}")
@app.post("/api/eth/swaps")
async def eth_swaps(request: Request):
    """decode likely DEX swaps into readable steps. Body {txs:[hash,...<=12], trader:"0x.."}. Free data: public RPC receipts + eth_call."""
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    import re as _re, swaps
    txs = [h for h in (p.get("txs") or []) if isinstance(h, str) and _re.fullmatch(r"0x[0-9a-fA-F]{64}", h)][:12]
    tr0 = p.get("trader") if isinstance(p.get("trader"), str) else ""
    pc, trb = chains.evmcfg.split(tr0)
    chain = p.get("chain") if p.get("chain") in chains.EVM else (pc or "eth")
    tr = trb if _re.fullmatch(r"0x[0-9a-fA-F]{40}", trb or "") else None
    if not txs: return {"swaps": [], "nodes": [], "edges": []}
    await chains.ensure_prices()
    res = await swaps.decode_many(txs, tr, budget=min(22, LOOKUP_TIMEOUT - 3), chain=chain)
    nodes, edges = {}, []
    canon = {tr.lower(): chains.evmcfg.nid(chain, tr0 if pc else tr)} if tr else {}
    for sw in res:
        n_, e_ = swaps.graph(sw, canon, None, chain)
        for x in n_: nodes.setdefault(x["id"], x)
        edges += e_
    return {"swaps": res, "nodes": list(nodes.values()), "edges": edges, "asked": len(txs)}
@app.post("/api/evidence-pack")
async def evidence_pack(request: Request):
    """UK law-enforcement evidence pack: PDF report with investigator-entered Report Fraud/NFIB/officer fields + per-VASP DRAFT records requests (DOCX/TXT),
    VASP schedule CSV, how-to and SHA256SUMS, as one zip. Drafts are not court orders."""
    if int(request.headers.get("content-length") or 0) > 20 * 1024 * 1024: raise HTTPException(413, "case payload too large (max 20 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {case, nodes[], edges[], ...}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large for a report (max 3000 nodes / 6000 edges)")
    import evidence
    async with _REPORT_SEM:
        try: z, info = await asyncio.wait_for(evidence.build_pack(p), LOOKUP_TIMEOUT + 30)
        except asyncio.TimeoutError: raise HTTPException(504, "evidence pack generation timed out")
    import json as _json
    return Response(z, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="ChainTrace-evidence-pack-{info["ref"]}.zip"',
        "X-Pack-SHA256": info["zip_sha256"], "X-Report-SHA256": info["pdf_sha256"], "X-Case-SHA256": info["case_sha256"], "X-Report-Pages": str(info["pages"]),
        "X-Pack-VASPs": _json.dumps(info["vasps"], ensure_ascii=True)[:1800],
        "Access-Control-Expose-Headers": "X-Pack-SHA256, X-Report-SHA256, X-Case-SHA256, X-Report-Pages, X-Pack-VASPs"})
@app.post("/api/letters")
async def letters_api(request: Request, fmt: str = "zip", exchange: str | None = None):
    """DRAFT exchange freeze / preservation request letters (one DOCX + one PDF per exchange) built from the case's exchange-deposit /
    production-order data. Voluntary request only: no legal advice, no claim of legal compulsion, legal-basis wording left as a placeholder.
    The app only generates files and never sends anything. Optional ?exchange= limits the output to one exchange."""
    if fmt not in ("zip", "docx", "pdf"): raise HTTPException(400, "fmt must be zip, docx or pdf")
    if int(request.headers.get("content-length") or 0) > 8 * 1024 * 1024: raise HTTPException(413, "case payload too large (max 8 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {case, nodes[], edges[]}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large (max 3000 nodes / 6000 edges)")
    import letters, hashlib as _h
    async with _REPORT_SEM:
        try: b, name, mt, info = await asyncio.wait_for(letters.build(p, fmt, exchange), LOOKUP_TIMEOUT + 30)
        except asyncio.TimeoutError: raise HTTPException(504, "letter generation timed out")
    if b is None: raise HTTPException(404, "no exchange deposit addresses were found in this case graph" + (f" for {exchange}" if exchange else ""))
    import json as _json
    return Response(b, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Letters-SHA256": _h.sha256(b).hexdigest(),
        "X-Letter-Exchanges": _json.dumps(info["exchanges"], ensure_ascii=True)[:1500], "X-Audit-Head": info["audit_head"] or "",
        "Access-Control-Expose-Headers": "X-Letters-SHA256, X-Letter-Exchanges, X-Audit-Head"})
@app.get("/api/approvals")
async def approvals_api(q: str, chain: str | None = None):
    """NFT and token approval / drainer tracing for one EVM address: approvals granted (ERC-20/721 Approval, ApprovalForAll, Permit2 Permit),
    assets moved out by transactions the owner did not send, NFT transfers out, outgoing splits from recipients, drainer flags from documented
    public sources (label database, data/drainers.json). Leads, not evidence."""
    import approvals
    a = q.strip()
    c, kind = chains.detect(a, chain)
    if chain and chain in chains.evmcfg.EVM: c = chain
    if kind != "address" or c not in chains.evmcfg.EVM: raise HTTPException(400, "Give an EVM address (Ethereum, BNB Smart Chain, Arbitrum, Base, Polygon, OP)")
    try: return await asyncio.wait_for(approvals.analyse(c, a), 120)
    except asyncio.TimeoutError: raise HTTPException(504, "approval tracing timed out; retry (results are cached)")
@app.post("/api/monero")
async def monero_api(request: Request):
    """Monero exit flags for the case graph in the body: deterministic swaps with an XMR output ('trail ends: converted to Monero') and
    payments into labelled instant swappers ('possible Monero exit (lead)'). Leads, not evidence."""
    if int(request.headers.get("content-length") or 0) > 8 * 1024 * 1024: raise HTTPException(413, "case payload too large (max 8 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {nodes[], edges[]}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large (max 3000 nodes / 6000 edges)")
    import monero
    return await asyncio.wait_for(monero.analyse(p), 30)
@app.post("/api/statement")
async def statement_api(request: Request, fmt: str = "zip"):
    """DRAFT investigator witness statement (generic layout, not the official MG11) as DOCX, PDF, or a zip with both + the evidence pack
    whose files it lists as exhibits (SHA-256 each). Same payload as /api/evidence-pack, plus meta.statement {name, role, force, age, experience,
    exhibit_prefix, date, tool_url}. Every page is marked DRAFT, CHECK AND AMEND BEFORE SIGNING."""
    if fmt not in ("zip", "docx", "pdf"): raise HTTPException(400, "fmt must be zip, docx or pdf")
    if int(request.headers.get("content-length") or 0) > 20 * 1024 * 1024: raise HTTPException(413, "case payload too large (max 20 MB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if not isinstance(p, dict) or not isinstance(p.get("nodes"), list) or not isinstance(p.get("edges"), list): raise HTTPException(400, "expected {case, nodes[], edges[], ...}")
    if len(p["nodes"]) > 3000 or len(p["edges"]) > 6000: raise HTTPException(413, "graph too large (max 3000 nodes / 6000 edges)")
    import statement, hashlib as _h
    async with _REPORT_SEM:
        try: b, name, mt, info = await asyncio.wait_for(statement.build(p, fmt), LOOKUP_TIMEOUT + 40)
        except asyncio.TimeoutError: raise HTTPException(504, "statement generation timed out")
    return Response(b, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Pack-SHA256": info["pack_sha256"],
        "X-Statement-SHA256": _h.sha256(b).hexdigest(), "X-Exhibits": str(info["exhibits"]), "Access-Control-Expose-Headers": "X-Pack-SHA256, X-Statement-SHA256, X-Exhibits"})
# ---------------- screening: sanctions lists (hard flag) + community reports (unverified leads) ----------------
SCREEN_MAX = 500
def _screen_one(raw, chain=None):
    a = (raw or "").strip().strip(",;'\"")
    c, kind = chains.detect(a)
    if chain in chains.ADDR and kind != "tx": c = chain
    row = {"input": raw, "address": a, "chain": c, "valid": bool(c and kind == "address")}
    if not a: return None
    if c and kind == "address":
        lab = labels.label(c, a)
        row.update(name=lab.get("name"), kind=lab.get("kind"), sanctions=lab.get("sanctions") or [], reports=lab.get("reports"),
                   unlisted_note=lab.get("unlisted_note"))
    else:
        row.update(sanctions=screen.sanctions_any(a), reports=None, kind=None, name=None)   # e.g. LTC / XMR / BCH on the lists
        if row["sanctions"]: row["chain"] = row["sanctions"][0].get("chain"); row["valid"] = True
    if not row["sanctions"] and row["valid"]:
        oth = [h for h in screen.sanctions_any(a) if h.get("chain") != c]   # same string listed under another asset (e.g. a BCH/LTC-listed 1… address)
        for h in oth: h["wording"] = h["wording"].replace(": confirm before action", f"; listed as a {h.get('asset') or h.get('chain', '').upper()} address: confirm before action")
        row["sanctions"] = oth
    row["verdict"] = "sanctioned" if row["sanctions"] else "reported" if (row.get("reports") or {}).get("count") else ("no match" if row["valid"] else "not an address")
    row["wording"] = row["sanctions"][0]["wording"] if row["sanctions"] else ("community reports: unverified leads, not evidence" if row["verdict"] == "reported" else None)
    row["chainabuse_url"] = screen.ca_search_url(a) if row["valid"] else None
    return row
def _lists_meta():
    st = screen.status()
    return {"lists": st["lists"], "generated": st["generated"], "stale": st["stale"], "counts": st["counts"], "chainabuse_api": st["chainabuse"]}
@app.get("/api/screen")
async def screen_one(addr: str, chain: str | None = None, chainabuse: bool = False):
    """screen one address against the OFAC SDN + UK Sanctions List digital-currency addresses and community scam reports.
    chainabuse=1 makes one live Chainabuse API call (cached 7 days; needs CHAINABUSE_API_KEY; free keys allow ~10 calls a month)."""
    if len(addr) > 120: raise HTTPException(400, "address too long")
    row = _screen_one(addr, chain)
    if not row: raise HTTPException(400, "give an address")
    if row["valid"] and row["chain"] in chains.ADDR:
        ca = await screen.chainabuse(row["chain"], row["address"], call=chainabuse)
        row["chainabuse"] = ca
        if ca.get("status") in ("ok", "cached") and ca.get("count"):
            row["reports"] = screen.community(row["chain"], row["address"], labels.db_labels(row["chain"], row["address"]))
            if row["verdict"] == "no match": row["verdict"] = "reported"; row["wording"] = "community reports: unverified leads, not evidence"
    return {**row, **_lists_meta()}
@app.post("/api/screen/batch")
async def screen_batch(request: Request):
    """{"addresses": [...]} or {"text": "pasted list"} -> one row per address (local lists only; no Chainabuse calls)"""
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    import re as _re
    items = p.get("addresses") if isinstance(p, dict) else None
    if not items and isinstance(p, dict) and isinstance(p.get("text"), str): items = [x for x in _re.split(r"[\s,;]+", p["text"]) if x.strip()]
    if not isinstance(items, list) or not items: raise HTTPException(400, 'expected {"addresses": [...]} or {"text": "..."}')
    items = list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))
    if len(items) > SCREEN_MAX: raise HTTPException(413, f"max {SCREEN_MAX} addresses per batch")
    rows = await asyncio.to_thread(lambda: [r for r in (_screen_one(x) for x in items) if r])
    summ = {k: sum(1 for r in rows if r["verdict"] == k) for k in ("sanctioned", "reported", "no match", "not an address")}
    return {"rows": rows, "summary": summ, "screened_at": int(_t.time()), **_lists_meta()}
@app.get("/api/screen/status")
def screen_status(): return screen.status()
@app.get("/api/evm/scan")
async def evm_scan(addr: str):
    """which EVM chains (Ethereum, BNB Smart Chain, Arbitrum One, Base, Polygon PoS, OP Mainnet) show activity for a 0x address"""
    import re as _re
    a = chains.evmcfg.bare(addr.strip())
    if not _re.fullmatch(r"0x[0-9a-fA-F]{40}", a): raise HTTPException(400, "give a 0x address")
    try: return await asyncio.wait_for(chains.evm_scan(a), LOOKUP_TIMEOUT - 5)
    except asyncio.TimeoutError: raise HTTPException(504, "chain RPCs too slow right now; retry")
@app.get("/api/evm/detect")
async def evm_detect(tx: str):
    """which EVM chains know this 0x transaction hash"""
    import re as _re
    h = chains.evmcfg.bare(tx.strip()).removeprefix("tx:")
    if not _re.fullmatch(r"0x[0-9a-fA-F]{64}", h): raise HTTPException(400, "give a 0x transaction hash")
    return {"tx": h, "chains": await chains.detect_tx_chains(h)}
@app.get("/api/evm/chains")
def evm_chains():
    """EVM chain configs + which history source each chain is using right now"""
    out = []
    for c, v in chains.EVM.items():
        b = chains._bs_base(c)
        out.append({"chain": c, "name": v["name"], "short": v["short"], "id": v["id"], "unit": v["unit"], "color": v["color"], "explorer": v["ex"],
                    "history_source": (b.split("/api/v2")[0] if b else {"binplorer": "Binplorer (keyless)", "ethplorer": "Ethplorer (keyless)", "logs": "full history: " + (chains.history.NAMES[chains.history.sources(c)[0]] if chains.history.sources(c) else "public RPC log scan (recent window)")}[v["fallback"]]),
                    "blockscout_refused": [k for k, t in chains.BSDEAD.items() if _t.time() - t < 900 and any(k in x for x in v["bs"])],
                    "rpcs": len(v["rpcs"]), "blockscout_key": bool(chains.evmcfg.BS_KEY),
                    "deep_history": [chains.history.NAMES[x] for x in chains.history.sources(c)], "unlock": chains.history.unlock_note(c)})
    return {"chains": out, "keys": {"ETHERSCAN_API_KEY": bool(chains.history.env("ETHERSCAN_API_KEY")), "ALCHEMY_API_KEY": bool(chains.history.env("ALCHEMY_API_KEY")),
                                    "BLOCKSCOUT_API_KEY": bool(chains.evmcfg.BS_KEY)}}
@app.get("/api/bridges")
def bridges_supported(): return {"supported": bridges.SUPPORTED}
@app.get("/api/prices")
async def prices(): return await chains.ensure_prices()
@app.post("/api/import/parse")
async def import_parse(request: Request):
    """bulk import: CSV or pasted list -> validated, de-duplicated rows with detected chain and per-row errors (nothing is stored)"""
    import importer
    if int(request.headers.get("content-length") or 0) > importer.MAX_BYTES * 2 + 4096: raise HTTPException(413, f"input too large (max {importer.MAX_BYTES // 1024} KB)")
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON {text}")
    t = (p or {}).get("text") if isinstance(p, dict) else None
    if not isinstance(t, str) or not t.strip(): raise HTTPException(400, "nothing to import")
    try: return importer.parse(t)
    except ValueError as e: raise HTTPException(413, str(e))
@app.post("/api/audit/anchor")
async def audit_anchor(request: Request):
    """server-signed receipt (HMAC) for a case audit-log head hash; nothing is stored on the server"""
    import auditlog
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    try: return auditlog.anchor((p or {}).get("case_id"), (p or {}).get("seq"), (p or {}).get("head"))
    except ValueError as e: raise HTTPException(400, str(e))
    except RuntimeError as e: raise HTTPException(503, str(e))
@app.post("/api/audit/verify")
async def audit_verify(request: Request):
    """check a receipt (and optionally a whole audit log: {receipt?, entries?})"""
    import auditlog
    try: p = await request.json()
    except Exception: raise HTTPException(400, "body must be JSON")
    if isinstance(p, dict) and "entries" in p:
        r = auditlog.verify(p.get("entries")); rc = p.get("receipt")
        if rc: r["receipt_valid"] = auditlog.check_receipt(rc); r["receipt_matches"] = bool(r["receipt_valid"] and 0 < rc.get("seq", 0) <= r["n"] and (p.get("entries")[rc["seq"] - 1] or {}).get("h") == rc.get("head"))
        return r
    return {"valid": auditlog.check_receipt(p)}
@app.get("/api/import/template")
def import_template():
    import importer
    return Response(importer.TEMPLATE, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="chaintrace-import-template.csv"'})
@app.get("/api/fx")
async def fx():
    """USD->GBP today (ECB reference rate via Frankfurter, Coinbase fallback) for GBP display in the browser"""
    import loss
    errs = []; _, today = await loss._gbp(set(), errs)
    return {"usd_gbp": today[0] if today else None, "date": today[1] if today else None, "source": today[2] if today else None, "errors": errs}
# ---- server-side watchlist email alerts (alerts.py): scheduler endpoint (token) + logged-in management ----
@app.post("/api/alerts/run")
async def alerts_run(request: Request):
    """called by the scheduler (GitHub Actions) with Authorization: Bearer ALERTS_TOKEN. Body {blob?}: encrypted state from the last run.
    Returns counts + the new encrypted state blob only (no addresses / case data in clear: the caller's logs are public)."""
    import alerts
    try: p = await request.json()
    except Exception: p = {}
    blob = p.get("blob") if isinstance(p, dict) and isinstance(p.get("blob"), str) and len(p.get("blob")) < 2_000_000 else None
    r = await alerts.run(blob, min(55.0, float((p or {}).get("budget") or 45)) if isinstance(p, dict) else None)
    if r.get("busy"): raise HTTPException(409, "an alerts run is already in progress")
    return r
@app.get("/api/alerts/status")
def alerts_status():
    import alerts
    return alerts.status()
@app.post("/api/alerts/test")
async def alerts_test():
    import alerts
    try: return await asyncio.to_thread(alerts.send_test)
    except RuntimeError as e: raise HTTPException(400, str(e))
    except Exception as e: raise HTTPException(502, f"email send failed: {type(e).__name__}: {str(e)[:200]}")
@app.post("/api/alerts/mute")
async def alerts_mute(request: Request):
    import alerts
    p = await request.json()
    try: return alerts.set_mute(str(p.get("id")), bool(p.get("muted")))
    except KeyError: raise HTTPException(404, "not in the server watchlist")
@app.post("/api/alerts/seal")
async def alerts_seal(request: Request):
    """encrypt a watchlist (browser export format) with ALERTS_KEY -> value to paste into the Render env var ALERTS_WATCHLIST"""
    import alerts
    if int(request.headers.get("content-length") or 0) > 1_000_000: raise HTTPException(413, "too large")
    p = await request.json()
    items = p if isinstance(p, list) else (p or {}).get("items")
    if not isinstance(items, list) or not items: raise HTTPException(400, "expected a watchlist with items")
    keep = ("id", "address", "chain", "name", "ref", "rules", "muted")
    wl = {"format": alerts.FMT, "version": 1, "items": [{k: it.get(k) for k in keep if it.get(k) is not None} for it in items if isinstance(it, dict) and it.get("address")][:500]}
    try: v = alerts.seal(wl)
    except ValueError as e: raise HTTPException(400, str(e))
    return {"value": v, "items": len(wl["items"]), "chars": len(v)}
@app.get("/healthz")
def healthz():
    """lightweight liveness + warm-up state (no DB queries, no auth): used by Render's health check, the in-page splash and the keep-warm ping"""
    w = bool(_WARM) and all(t.done() for t in _WARM.values())
    return JSONResponse({"ok": True, "labels_db": os.path.exists(labels.LDB), "warm": w, "up_s": round(_t.time() - _BOOT, 1)}, headers={"Cache-Control": "no-store"})
@app.get("/api/cache")
def cache_stats(): return {**chains.STATS, "rows": chains.DB.execute("select count(*) from cache").fetchone()[0]}
@app.get("/api/labels")
def lbl():
    if not os.path.exists(labels.LDB): return {"by_chain_category": [], "sources": [], "warning": "labels.sqlite missing - run update_labels.py"}
    import sqlite3; db = sqlite3.connect(f"file:{labels.LDB}?mode=ro", uri=True)
    return {"by_chain_category": [dict(zip(("chain","category","addresses"), r)) for r in db.execute("select chain,category,count(distinct address) from labels group by 1,2 order by 1,3 desc")],
            "sources": [dict(zip(("id","description","url","licence","included","rows"), r)) for r in db.execute("select * from sources")]}
def _old_lbl(): return {"ofac_counts": {k: len(v) for k, v in labels.OFAC.items()}, "mixers": len(labels.MIXERS_ETH),
                   "exchanges": {k: len(v) for k, v in labels.EXCH.items()}}
import assets   # v34: bundled + minified + pre-compressed front end, content-hashed for long caching
@app.get("/static/b/{name}")
def bundled(name: str, request: Request):
    a = assets.ASSETS.get(name)
    if not a or name == "index.html": raise HTTPException(404, "not found")
    if request.headers.get("if-none-match") == a["etag"]: return Response(status_code=304, headers={"ETag": a["etag"], "Cache-Control": "public, max-age=31536000, immutable"})
    return assets.respond(a, request.headers.get("accept-encoding", ""), "public, max-age=31536000, immutable")
@app.middleware("http")
async def static_cache(request: Request, call_next):
    r = await call_next(request)
    if request.url.path.startswith("/static/") and not request.url.path.startswith("/static/b/") and "cache-control" not in r.headers:
        r.headers["Cache-Control"] = "no-cache"   # un-hashed files: always revalidate (cheap 304 via ETag) so a deploy is never served stale
    return r
app.mount("/static", StaticFiles(directory=os.path.join(H, "static")), name="static")
@app.get("/")
def index(request: Request):
    a = assets.INDEX
    if request.headers.get("if-none-match") == a["etag"]: return Response(status_code=304, headers={"ETag": a["etag"], "Cache-Control": "no-cache"})
    return assets.respond(a, request.headers.get("accept-encoding", ""), "no-cache")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0" if os.environ.get("PORT") else "127.0.0.1", port=int(os.environ.get("PORT", 8090)))

import team   # v39 item 5: multi-user team cases with logins
app.include_router(team.router)
