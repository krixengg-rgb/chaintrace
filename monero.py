"""Monero exit flags (v37).

Flags points where a trace may end because funds were swapped into Monero (XMR). Two tiers, never mixed:
  * confirmed  - a deterministic cross-chain swap (THORChain / Maya via Midgard, Chainflip) whose OUTPUT asset is XMR, as linked by the
                 protocol's own indexer, or a swap memo that names XMR as the destination asset. Label: "trail ends: converted to Monero".
                 Note: THORChain's native XMR swaps were not live on 2026-12-08 (see data/xmr_services.json), so this tier is exercised
                 with synthetic fixtures only.
  * possible   - funds paid into a labelled instant-swapper wallet / inferred per-order swapper deposit address (data/swappers.json, one
                 public source URL per address). The service pays out from pooled hot wallets and the payout asset is only known to the
                 service, so a conversion to Monero is POSSIBLE, not shown. Label: "possible Monero exit (lead)". If the trace shows a
                 later outgoing payment from the swapper deposit address to a labelled swapper wallet (sweep), that is noted; if
                 heuristic payout leads on transparent chains exist, they are listed as competing explanations.
All flags are leads, not evidence. Nothing here is legal advice."""
import json, os, re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
CONFIRMED = "trail ends: converted to Monero"
POSSIBLE = "possible Monero exit (lead)"
LEAD = ("Lead, not evidence. Instant swappers pay out from pooled hot wallets; the chain shows the deposit into the service but not which coin "
        "was paid out or to whom. Only the swap service's own records can confirm whether the payout was Monero.")
NEXT_CONFIRMED = [
    "Record the swap's inbound tx, memo and outbound tx (protocol indexer link) as the last traceable point.",
    "Monero hides sender, recipient and amount on-chain: further tracing on the Monero side is not possible from public data.",
    "Check whether the inbound transaction was made through a front-end / aggregator (SwapKit, wallets) that may hold order records.",
]
NEXT_POSSIBLE = [
    "Request the swap order records from the swap service for this deposit (deposit tx / deposit address): order id, input and output coin, "
    "payout address and tx, time, and any customer / IP / email data held. Use the appropriate legal process for your jurisdiction (legal-basis wording is for the officer to complete).",
    "If the service is an aggregator front-end, also ask the underlying liquidity provider named in the order.",
    "Compare with any heuristic payout leads on transparent chains before treating this as a Monero exit.",
]
_SVC = None
def services():
    global _SVC
    if _SVC is None:
        try: _SVC = json.load(open(os.path.join(D, "xmr_services.json")))
        except Exception: _SVC = {"services": []}
    return _SVC
def xmr_service(name):
    for s in services().get("services", []):
        if s["service"].lower() == (name or "").lower(): return s
    return None

def _t(ts, tz):
    if not ts: return None
    try: return datetime.fromtimestamp(float(ts), tz).strftime("%d/%m/%Y %H:%M:%S ") + ("UTC" if tz == timezone.utc else tz_name(ts))
    except Exception: return None
def tz_name(ts): return "UK " + (datetime.fromtimestamp(float(ts), UK).tzname() or "")
def times(ts): return {"time": ts, "time_utc": _t(ts, timezone.utc), "time_uk": _t(ts, UK)}

_MEMO = re.compile(r"memo\s+'([^']*)'", re.I)
def memo_of(b):
    m = _MEMO.search(str(b.get("evidence") or ""))
    if m: return m.group(1)
    return b.get("memo") or ""
def memo_target_xmr(memo):
    """THORChain/Maya swap memo '=:ASSET:DEST:...': the destination asset is field 2."""
    parts = str(memo or "").split(":")
    if len(parts) < 2 or parts[0].strip().upper() not in ("=", "SWAP", "S"): return False
    a = parts[1].strip().upper()
    return a.startswith("XMR") or a.split(".")[0] == "XMR" or a.split("~")[0] == "XMR"
def _is_xmr(side):
    s = side or {}
    return str(s.get("chain") or "").lower() == "xmr" or str(s.get("unit") or "").upper().replace("⇄", "") == "XMR"

def _bare(nid):
    s = str(nid or "")
    if s.startswith("tx:"): return s
    m = re.match(r"^([a-z0-9]+):(.+)$", s)
    return m.group(2) if m and m.group(1) in ("btc", "sol", "bsc", "tron", "arb", "base", "op", "polygon", "zec") else s
def _chain_of(n):
    c = n.get("chain")
    if c: return c
    m = re.match(r"^([a-z0-9]+):", str(n.get("id") or ""))
    return m.group(1) if m else "eth"

def swapper_service(n):
    import xswap
    try: s = xswap.service_of(n)
    except Exception: s = None
    if s: return s, "labelled swapper wallet" if n.get("swapper") else "inferred swapper deposit address"
    sg = n.get("suggested") or {}
    nm = f"{n.get('name') or ''} {sg.get('entity') or ''}".lower().replace(" ", "")
    for svc in xswap.SERVICES:
        if svc.lower() in nm:
            return svc, "inferred swapper deposit address"
    try:
        c = _chain_of(n); lab = xswap.is_swapper(c, _bare(n.get("id")))
        if lab: return lab["service"], "labelled swapper wallet"
    except Exception: pass
    return None, None

def _label_src(n, svc):
    if n.get("swapper"): return {"name": n["swapper"].get("name"), "src": n["swapper"].get("src"), "url": n["swapper"].get("url")}
    try:
        import xswap
        lab = xswap.is_swapper(_chain_of(n), _bare(n.get("id")))
        if lab: return {"name": lab["name"], "src": lab["src"], "url": lab["url"]}
    except Exception: pass
    sg = n.get("suggested") or {}
    return {"name": n.get("name"), "src": "ChainTrace deposit inference" + (f" ({sg.get('method')})" if sg.get("method") else ""), "url": None,
            "confidence": sg.get("confidence")}

async def _gbp_for(flags, errs):
    import loss as LS
    from collections import defaultdict
    days = {LS.day(f["last_traceable"]["time"]) for f in flags if f["last_traceable"].get("time")}
    gh = {}
    if days:
        try: gh, _ = await LS._gbp(days, errs)
        except Exception as ex: errs.append(f"GBP rates: {type(ex).__name__}")
    need = defaultdict(set)
    for f in flags:
        L = f["last_traceable"]
        if L.get("usd") is None and L.get("amount") is not None and L.get("time"):
            u = str(L.get("unit") or "").upper()
            if u in LS.STABLE: L["usd"] = L["amount"]
            elif LS.PXSYM.get(u): need[LS.PXSYM[u]].add(LS.day(L["time"]))
    hp = {}
    if need:
        try:
            import report as R
            hp = await R.hist_prices(need, errs)
        except Exception as ex: errs.append(f"prices: {type(ex).__name__}")
    for f in flags:
        L = f["last_traceable"]
        if L.get("usd") is None and L.get("amount") is not None and L.get("time"):
            sym = LS.PXSYM.get(str(L.get("unit") or "").upper())
            if sym and (sym, LS.day(L["time"])) in hp: L["usd"] = L["amount"] * hp[(sym, LS.day(L["time"]))]
        g = gh.get(LS.day(L["time"])) if L.get("time") else None
        L["gbp"] = round(L["usd"] * g[0], 2) if L.get("usd") is not None and g else None
        L["gbp_rate_date"] = g[1] if g else None
        if L.get("usd") is not None: L["usd"] = round(L["usd"], 2)

def _edge_key(e): return (e.get("source"), e.get("target"), e.get("unit"))

async def analyse(p):
    nodes = {n["id"]: n for n in p.get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    edges = [e for e in p.get("edges") or [] if isinstance(e, dict)]
    bridges_ = [b for b in (p.get("bridges") or []) if isinstance(b, dict)]
    tr = p.get("trace")
    if isinstance(tr, dict): bridges_ += [b for b in (tr.get("bridges") or []) if isinstance(b, dict) and b not in bridges_]
    errs = []; flags = []; seen = set()

    # ---- tier 1: deterministic swaps whose output is XMR
    cand = []
    for e in edges:
        b = e.get("bridge")
        if e.get("xchain") and isinstance(b, dict): cand.append((b, e))
    for b in bridges_:
        if not any(b is c[0] for c in cand): cand.append((b, None))
    for b, e in cand:
        if b.get("method") == "heuristic": continue
        dst = b.get("dst") or {}; src = b.get("src") or {}
        memo = memo_of(b)
        out_xmr = _is_xmr(dst); memo_xmr = memo_target_xmr(memo) and not str(dst.get("unit") or "").upper().startswith(("RUNE", "CACAO"))
        if not (out_xmr or memo_xmr): continue
        key = ("c", (src.get("tx") or "").lower(), b.get("bridge"))
        if key in seen: continue
        seen.add(key)
        refund = "refund" in str(b.get("bridge") or "").lower() or "refund" in str(b.get("status") or "").lower()
        node = (e or {}).get("target") or b.get("node")
        basis = ("output asset XMR in the protocol indexer record" if out_xmr else f"swap memo '{memo[:60]}' names XMR as the destination asset")
        flags.append({
            "tier": "confirmed", "flag": CONFIRMED, "service": b.get("bridge"), "method": b.get("method") or "deterministic",
            "basis": basis, "node": node, "edge": list(_edge_key(e)) if e else None,
            "refund": refund,
            "last_traceable": {"chain": src.get("chain"), "address": (e or {}).get("source") or src.get("address"), "tx": src.get("tx"),
                               "amount": src.get("amount"), "unit": src.get("unit"), "usd": src.get("usd"), **times(src.get("time"))},
            "xmr_output": {"chain": "xmr", "address": dst.get("address"), "tx": dst.get("tx"), "amount": dst.get("amount") if out_xmr else None,
                           "note": "Monero output address/tx as reported by the protocol indexer; the Monero ledger itself is opaque"},
            "sources": [{"src": "THORChain / Maya Midgard" if b.get("provider") == "midgard" else (b.get("provider") or "protocol indexer"), "url": b.get("ref")}],
            "next_steps": NEXT_CONFIRMED, "lead": "Deterministic protocol link (indexer), but still corroborate with the explorer records before relying on it in court.",
        })

    # ---- tier 2: payments into instant swappers
    sw_nodes = {}
    for nid, n in nodes.items():
        if str(nid).startswith("tx:"): continue
        svc, how = swapper_service(n)
        if svc: sw_nodes[nid] = (svc, how)
    heur_by_via = {}
    for b in bridges_ + [e.get("bridge") for e in edges if isinstance(e.get("bridge"), dict)]:
        if b.get("method") == "heuristic" and b.get("provider") == "xswap":
            for k in (b.get("via"), (b.get("src") or {}).get("address")):
                if k: heur_by_via.setdefault(str(k).lower(), []).append(b)
    low = {k.lower(): k for k in nodes}
    for e in edges:
        if e.get("xchain"): continue
        t = e.get("target"); s = e.get("source")
        if t not in sw_nodes or s == t: continue
        if s in sw_nodes: continue   # internal sweep between swapper addresses (deposit address -> hot wallet): not a new entry
        if str(s).startswith("tx:"):   # tx view: sender -> tx -> receiver; use the sender
            snd = [x.get("source") for x in edges if x.get("target") == s]
            s = snd[0] if snd else s
        svc, how = sw_nodes[t]
        key = ("p", str(s).lower(), str(t).lower(), (e.get("tx") or "").lower())
        if key in seen: continue
        seen.add(key)
        xs = xmr_service(svc) or {}
        # sweep: outgoing from the deposit address to a labelled swapper wallet
        sweep = None
        for e2 in edges:
            if e2.get("source") == t and e2.get("target") in sw_nodes and sw_nodes[e2.get("target")][1] == "labelled swapper wallet" and e2 is not e:
                sweep = {"to": e2.get("target"), "tx": e2.get("tx"), "amount": e2.get("amount"), "unit": e2.get("unit"), **times(e2.get("time"))}
                break
        comp = []
        for b in heur_by_via.get(str(t).lower(), []) + heur_by_via.get(str(s).lower(), []):
            d = b.get("dst") or {}
            c_ = {"service": b.get("bridge"), "chain": d.get("chain"), "tx": d.get("tx"), "amount": d.get("amount"), "unit": d.get("unit"),
                  "address": d.get("address"), "confidence": b.get("confidence")}
            if c_ not in comp: comp.append(c_)
        tn = nodes[t]
        lab = _label_src(tn, svc)
        srcs = [lab]
        if sweep and sweep["to"] in nodes:
            wl = _label_src(nodes[sweep["to"]], svc)
            if wl.get("url"): srcs.append({**wl, "role": "labelled swapper wallet the deposit was swept to"})
        flags.append({
            "tier": "possible", "flag": POSSIBLE, "service": svc, "service_kind": how, "method": "heuristic",
            "basis": f"payment into {svc} ({how}); the payout coin is not visible on-chain",
            "node": t, "edge": list(_edge_key(e)),
            "xmr_supported": xs.get("xmr"), "xmr_support_source": {"src": xs.get("src"), "url": xs.get("url")} if xs else None,
            "service_closed": xs.get("closed"),
            "last_traceable": {"chain": _chain_of(tn), "address": t, "from": s, "tx": e.get("tx"), "amount": e.get("amount"),
                               "unit": str(e.get("unit") or "").replace("⇄", ""), "usd": e.get("usd"), **times(e.get("time") or e.get("last"))},
            "sweep": sweep, "competing_payout_leads": comp,
            "sources": srcs, "next_steps": NEXT_POSSIBLE, "lead": LEAD,
        })
    await _gbp_for(flags, errs)
    flags.sort(key=lambda f: (f["tier"] != "confirmed", -(f["last_traceable"].get("usd") or 0)))
    return {"flags": flags, "counts": {"confirmed": sum(f["tier"] == "confirmed" for f in flags), "possible": sum(f["tier"] == "possible" for f in flags)},
            "errors": errs, "caveat": "Monero exit flags are leads, not evidence. 'converted to Monero' is used only when a protocol indexer shows an XMR output; "
            "deposits into instant swappers are 'possible Monero exit (lead)' because the payout coin is known only to the service.",
            "xmr_only_services": services().get("xmr_only", []), "xmr_only_note": services().get("xmr_only_note"),
            "thorchain_xmr": services().get("thorchain_xmr")}
