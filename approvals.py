"""NFT and token approval / drainer tracing (v38).

For one EVM address (the suspected victim) this module lists:
  * approvals the address granted: ERC-20 / ERC-721 Approval, ERC-721 / ERC-1155 ApprovalForAll, and Permit2 Permit events
    (signed off-chain permits show up as Permit2 Permit logs), from event logs;
  * assets moved OUT of the address by a transaction the address did not send (transferFrom / safeTransferFrom drains, using an
    earlier approval) - ERC-20, ERC-721, ERC-1155;
  * NFT transfers out of the address (ERC-721 / ERC-1155), whoever sent them;
  * outgoing splits from the receiving address after a drain (possible drainer fee split, e.g. 80/20 kit/affiliate), lead only;
  * drainer flags on spenders / operators / recipients, only from documented public sources: the label database (ScamSniffer
    blacklist, Etherscan-derived phishing labels) and data/drainers.json (addresses named in public drainer reports), each with a URL.
Coverage: Ethereum uses Blockscout's logs API (full history). BNB Smart Chain, Arbitrum, Base, Polygon and OP use public-RPC log
scans over recent block windows only (archive log queries need a key), so older approvals there can be missed; the result says so.
All flags are leads, not evidence."""
import asyncio, json, os, time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import chains, evmcfg, labels

UK = ZoneInfo("Europe/London")
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
T_APPROVAL = "0x8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925"       # Approval(address,address,uint256) ERC-20 / ERC-721
T_ALL = "0x17307eab39ab6107e8899845ad3d59bd9653f200f220920489ca2b5937696c31"            # ApprovalForAll(address,address,bool)
T_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"       # Transfer(address,address,uint256) ERC-20 / ERC-721
T_SINGLE = "0xc3d58168c5ae7397731d063d5bbf3d657854427343f4c083240f7aacaa2d0f62"         # TransferSingle(address,address,address,uint256,uint256)
T_BATCH = "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb"          # TransferBatch(...)
T_P2_PERMIT = "0xc6a377bfc4eb120024a8ac08eef205be16b817020812c73223e81d1bdb9708ec"      # Permit2 Permit(address,address,address,uint160,uint48,uint48)
PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3"
UNLIMITED = (1 << 160) - 1
BS_LEGACY = {"eth": "https://eth.blockscout.com/api"}
MAXU = (1 << 256) - 1
LEAD = "Lead, not evidence. An approval lets the approved spender move the asset; a transfer sent by someone other than the owner used such an approval. Whether the owner was deceived is not shown on-chain."

def pad(a): return "0x" + "0" * 24 + a.lower().removeprefix("0x")
def a32(t): return ("0x" + t[-40:]).lower() if t else None
def hx(x):
    try: return int(x, 16) if isinstance(x, str) else int(x)
    except Exception: return None
def t_utc(ts): return datetime.fromtimestamp(ts, timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC") if ts else None
def t_uk(ts): return datetime.fromtimestamp(ts, UK).strftime("%d/%m/%Y %H:%M:%S ") + "UK " + (datetime.fromtimestamp(ts, UK).tzname() or "") if ts else None
def times(ts): return {"time": ts, "time_utc": t_utc(ts), "time_uk": t_uk(ts)}

_DOC = None
def documented():
    global _DOC
    if _DOC is None:
        try: _DOC = json.load(open(os.path.join(D, "drainers.json")))
        except Exception: _DOC = {"entries": [], "cases": []}
    return _DOC

def drainer_flags(chain, a):
    """documented drainer / phishing labels for an address (with source URLs); [] if none"""
    if not a: return []
    out = []; al = a.lower()
    for e in documented().get("entries", []):
        if e["a"].lower() == al and (e.get("c") == chain or chain in evmcfg.EVM):
            out.append({"name": f"{e.get('kit') or 'Drainer'}: {e.get('role') or 'drainer address'}", "src": e["src"], "url": e["url"], "kind": "documented drainer report"})
    try:
        for r in labels.db_labels(chain, al):
            txt = f"{r.get('name') or ''} {r.get('entity') or ''}".lower()
            if r.get("source") == "allowlist": continue
            if any(w in txt for w in ("drainer", "phish", "scam")) and r.get("category") in ("scam", "hack", "phish", "phishing"):
                out.append({"name": r.get("name") or r.get("entity"), "src": r.get("source"), "url": r.get("source_url"), "kind": "label database"})
    except Exception: pass
    seen, res = set(), []
    for x in out:
        k = (x["name"], x["url"])
        if k not in seen: seen.add(k); res.append(x)
    return res

def known_protocol(chain, a):
    """labelled DeFi / bridge / exchange infrastructure (not a drainer)"""
    try:
        for r in labels.db_labels(chain, a.lower()):
            if r.get("category") in ("defi", "bridge", "exchange") and r.get("source") != "scamsniffer":
                return r.get("name")
    except Exception: pass
    return None

# ---------------- log sources ----------------
async def _bs_logs(chain, topics_q, budget):
    base = BS_LEGACY.get(chain)
    if not base: return None
    q = {"module": "logs", "action": "getLogs", "fromBlock": 0, "toBlock": "latest", **topics_q}
    try:
        r = await asyncio.wait_for(chains.client.get(base + "", params=q), budget)
        d = r.json()
        res = d.get("result")
        if isinstance(res, list):
            return [{"tx": l["transactionHash"].lower(), "block": hx(l["blockNumber"]), "time": hx(l.get("timeStamp")) or None, "address": l["address"].lower(),
                     "topics": l.get("topics") or [], "data": l.get("data") or "0x", "logIndex": hx(l.get("logIndex")) or 0} for l in res]
    except Exception:
        return None
    return None

async def _rpc_logs(chain, topics, budget):
    """recent-window public RPC log scan (bounded block windows); returns (logs, coverage_text)"""
    cfg = evmcfg.EVM[chain]; L = cfg.get("logs")
    if not L: return [], "no keyless log source"
    u = L["rpc"]; span = L["span"]
    bn = await chains.eth_rpc_any("eth_blockNumber", [], 6, chain=chain)
    if not bn: return [], "RPC unavailable"
    bn = int(bn, 16); top = bn // span * span
    wins = [(top, bn)] + [(top - (i + 1) * span, top - i * span - 1) for i in range(L["windows"] - 1)]
    async def one(lo, hi):
        try: return await asyncio.wait_for(chains.rpc(u, "eth_getLogs", [{"fromBlock": hex(lo), "toBlock": hex(hi), "topics": topics}], ttl=300), 12)
        except Exception: return None
    res = await asyncio.gather(*[one(lo, hi) for lo, hi in wins])
    logs = []; okn = 0
    for r in res:
        if not isinstance(r, list): continue
        okn += 1
        for l in r:
            logs.append({"tx": l["transactionHash"].lower(), "block": hx(l["blockNumber"]), "time": None, "address": l["address"].lower(),
                         "topics": l.get("topics") or [], "data": l.get("data") or "0x", "logIndex": hx(l.get("logIndex")) or 0})
    blocks = sorted({l["block"] for l in logs}, reverse=True)[:30]
    tsl = await asyncio.gather(*[chains.block_ts(chain, b) for b in blocks], return_exceptions=True)
    bts = {b: t for b, t in zip(blocks, tsl) if isinstance(t, int)}
    for l in logs: l["time"] = bts.get(l["block"])
    bt = {"bsc": 0.75, "arb": 0.25, "base": 2, "polygon": 2, "op": 2}.get(chain, 2)
    days = round(sum(hi - lo + 1 for lo, hi in wins) * bt / 86400, 1)
    return logs, f"recent blocks only: about the last {days} days ({okn}/{len(wins)} windows scanned via public RPC)"

_BS_SEM = asyncio.Semaphore(2)
BS_ETH_RPC = "https://eth.blockscout.com/api/eth-rpc"
def _norm_rpc_log(l):
    return {"tx": l["transactionHash"].lower(), "block": hx(l["blockNumber"]), "time": hx(l.get("blockTimestamp")) or None, "address": l["address"].lower(),
            "topics": l.get("topics") or [], "data": l.get("data") or "0x", "logIndex": hx(l.get("logIndex")) or 0}
async def _bs_rpc_logs(params, budget=12):
    """Ethereum logs through Blockscout's JSON-RPC endpoint (keyless, full history). None on failure (HTTP error, JSON-RPC error, non-JSON)."""
    try:
        r = await asyncio.wait_for(chains.client.post(BS_ETH_RPC, json={"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs",
                                   "params": [{"fromBlock": "0x0", "toBlock": "latest", **params}]}), budget)
        if r.status_code != 200: return None
        d = r.json(); res = d.get("result") if isinstance(d, dict) else None
        if isinstance(res, list): return [_norm_rpc_log(l) for l in res]
    except Exception: pass
    return None
async def get_logs(chain, bs_q, rpc_topics, budget=20):
    if chain == "eth":
        # JSON-RPC first: same data, and its failures come back fast (the legacy API can hang until the timeout)
        if rpc_topics:
            topics = [t for t in rpc_topics]
            params = {"topics": topics}
            if bs_q.get("address"): params["address"] = bs_q["address"]
            async with _BS_SEM:
                for i in range(2):
                    r = await _bs_rpc_logs(params, min(budget, 12))
                    if r is not None: return r, "full history (Blockscout JSON-RPC logs)"
                    await asyncio.sleep(0.8 * (i + 1))
        async with _BS_SEM:
            for i in range(2):   # Blockscout's legacy API rate-limits bursts: retry before giving up
                r = await _bs_logs(chain, bs_q, min(budget, 12))
                if r is not None: return r, "full history (Blockscout logs API)"
                await asyncio.sleep(1.0 * (i + 1))
        return [], "Ethereum log lookup failed (Blockscout logs unavailable after retries)"
    return await _rpc_logs(chain, rpc_topics, budget)
SEL_ALL = "a22cb465"   # setApprovalForAll(address,bool)
async def _owner_tx_approval_logs(a, pa):
    """ApprovalForAll events emitted in transactions the owner sent whose calldata contains setApprovalForAll (directly or inside a multicall /
    execute), read from their receipts (JSON-RPC batches of 5 on Blockscout's eth-rpc endpoint). The owner's transaction list (Blockscout v2,
    with raw_input) is scanned for the selector first, so only a few receipts are fetched instead of dozens (which triggered rate limits).
    Returns (logs, checked, selected, listed)."""
    items = []; params = {"filter": "from"}
    for _ in range(3):
        try:
            r = await asyncio.wait_for(chains.client.get(f"https://eth.blockscout.com/api/v2/addresses/{a}/transactions", params=params), 12)
            d = r.json()
        except Exception: break
        items += d.get("items") or []
        nx = d.get("next_page_params")
        if not nx: break
        params = {"filter": "from", **nx}
    listed = len({x.get("hash") for x in items})
    hs = list(dict.fromkeys(x["hash"].lower() for x in items if x.get("hash") and SEL_ALL in (x.get("raw_input") or "").lower()[2:]))
    logs = []; checked = 0
    for i in range(0, len(hs), 5):
        part = hs[i:i + 5]; d = None
        for attempt in range(3):
            try:
                r = await asyncio.wait_for(chains.client.post(BS_ETH_RPC, json=[{"jsonrpc": "2.0", "id": j, "method": "eth_getTransactionReceipt", "params": [h]} for j, h in enumerate(part)]), 15)
                d = r.json()
            except Exception: d = None
            if isinstance(d, list): break
            await asyncio.sleep(1.5 * (attempt + 1))
        if not isinstance(d, list): continue
        for x in d:
            res = x.get("result") if isinstance(x, dict) else None
            if not isinstance(res, dict): continue
            checked += 1
            for l in res.get("logs") or []:
                tp = [t for t in l.get("topics") or [] if t]
                if tp and tp[0] == T_ALL and len(tp) > 1 and a32(tp[1]) == a: logs.append(_norm_rpc_log(l))
    return logs, checked, len(hs), listed
async def approval_for_all_logs(chain, a, pa, seed_logs):
    """ApprovalForAll events with owner = address. On Ethereum a global ApprovalForAll log query took 15-50 s and often failed, and one query
    per candidate contract triggered rate limits. Instead: receipts of the owner's own transactions whose calldata contains setApprovalForAll,
    plus the ApprovalForAll query restricted to NFT contracts seen in the address's outgoing NFT transfers. Returns (logs, coverage, note)."""
    if chain != "eth":
        lg, c = await get_logs(chain, {"topic0": T_ALL, "topic1": pa, "topic0_1_opr": "and"}, [T_ALL, pa]); return lg, c, None
    logs, checked, selected, listed = await _owner_tx_approval_logs(a, pa)
    nft_tokens = sorted({l["address"] for logs_ in seed_logs for l in logs_ for tp in [[t for t in l.get("topics") or [] if t]]
                         if (len(tp) == 4 and tp[0] == T_TRANSFER) or tp[0] in (T_SINGLE, T_BATCH)})
    nft_ok = 0
    for tok in nft_tokens[:6]:
        r = None
        for i in range(2):
            r = await _bs_rpc_logs({"address": tok, "topics": [T_ALL, pa]}, 10)
            if r is not None: break
            await asyncio.sleep(0.8)
        if r is not None: nft_ok += 1; logs += r
    seen = set(); out = []
    for l in logs:
        k = (l["tx"], l.get("logIndex"))
        if k not in seen: seen.add(k); out.append(l)
    note = (f"ApprovalForAll on Ethereum: {listed} transactions sent by the address were scanned for setApprovalForAll in their calldata; "
            f"receipts checked for {checked} of {selected} such transaction(s)"
            + (f"; ApprovalForAll logs read for {nft_ok} of {len(nft_tokens[:6])} NFT contract(s) from its outgoing NFT transfers" if nft_tokens else "")
            + ". An ApprovalForAll submitted by another address (e.g. a relayer) on a contract with no outgoing NFT transfer could be missed.")
    failed = checked < selected or nft_ok < len(nft_tokens[:6]) or listed == 0
    if failed: note += " Some lookups failed (source rate-limited)."
    cov = "full history (Blockscout)" if not failed else ("partial (some ApprovalForAll lookups failed)" if (checked or nft_ok) else "ApprovalForAll lookup failed")
    return out, cov, note

# ---------------- token metadata / tx senders ----------------
_TOK = {}
async def token_info(chain, tok):
    k = (chain, tok)
    if k in _TOK: return _TOK[k]
    info = {"symbol": None, "name": None, "decimals": None, "type": None, "reputation": None}
    if chain == "eth":
        try:
            r = await asyncio.wait_for(chains.client.get(f"https://eth.blockscout.com/api/v2/tokens/{tok}"), 8)
            d = r.json(); info.update(symbol=d.get("symbol"), name=d.get("name"), type=d.get("type"), reputation=d.get("reputation"),
                                      decimals=int(d["decimals"]) if str(d.get("decimals") or "").isdigit() else None)
        except Exception: pass
    if not info["symbol"]:
        known = evmcfg.TOKENS.get(chain, {}).get(tok)
        if known: info.update(symbol=known[0], decimals=known[1])
    _TOK[k] = info
    return info

_TX = {}
BATCH_RPC = {"eth": "https://ethereum-rpc.publicnode.com"}
async def tx_senders_batch(chain, hs):
    """fill the sender cache for many txs with one JSON-RPC batch (publicnode answered a 79-tx batch in ~1.6 s; per-tx lookups took ~25 s)"""
    u = BATCH_RPC.get(chain); hs = [h for h in dict.fromkeys(hs) if (chain, h) not in _TX]
    if not u or not hs: return
    for i in range(0, len(hs), 100):
        part = hs[i:i + 100]
        try:
            r = await asyncio.wait_for(chains.client.post(u, json=[{"jsonrpc": "2.0", "id": j, "method": "eth_getTransactionByHash", "params": [h]} for j, h in enumerate(part)]), 20)
            d = r.json()
            if not isinstance(d, list): continue
            for x in d:
                j = x.get("id") if isinstance(x, dict) else None
                f = ((x.get("result") or {}) if isinstance(x, dict) else {}).get("from")
                if isinstance(j, int) and 0 <= j < len(part) and f: _TX[(chain, part[j])] = f.lower()
        except Exception: pass
async def tx_sender(chain, h):
    k = (chain, h)
    if k in _TX: return _TX[k]
    frm = None
    for i in range(2):
        if chain == "eth":
            try:
                r = await asyncio.wait_for(chains.client.get(f"https://eth.blockscout.com/api/v2/transactions/{h}"), 10)
                f = (r.json().get("from") or {}).get("hash")
                if f: frm = f.lower(); break
            except Exception: pass
        try:
            t = await chains.eth_rpc_any("eth_getTransactionByHash", [h], 8, chain=chain)
            if t and t.get("from"): frm = t["from"].lower(); break
        except Exception: pass
        await asyncio.sleep(0.8 * (i + 1))
    if frm: _TX[k] = frm
    return frm

def _words(data):
    d = (data or "0x")[2:]
    return [int(d[i:i + 64], 16) for i in range(0, len(d) - len(d) % 64, 64)]

# ---------------- main analysis ----------------
_RES = {}
async def analyse(chain, a, budget=40.0):
    ck = (chain, evmcfg.bare(a).lower())
    hit = _RES.get(ck)
    if hit and time.time() - hit[0] < 900: return {**hit[1], "cached": True}
    r = await _analyse(chain, a, budget)
    if len(_RES) > 200: _RES.clear()
    if not r.get("incomplete"): _RES[ck] = (time.time(), r)   # never cache a partial result
    return r

async def _analyse(chain, a, budget=40.0):
    t0 = time.time(); a = evmcfg.bare(a).lower(); pa = pad(a); notes = []; cov = {}
    if chain not in evmcfg.EVM: raise ValueError("approval tracing supports EVM chains only (Ethereum, BNB Smart Chain, Arbitrum, Base, Polygon, OP)")
    jobs = {
        "appr": get_logs(chain, {"topic0": T_APPROVAL, "topic1": pa, "topic0_1_opr": "and"}, [T_APPROVAL, pa]),
        "p2": get_logs(chain, {"address": PERMIT2, "topic0": T_P2_PERMIT, "topic1": pa, "topic0_1_opr": "and"}, [T_P2_PERMIT, pa]),
        "out": get_logs(chain, {"topic0": T_TRANSFER, "topic1": pa, "topic0_1_opr": "and"}, [T_TRANSFER, pa]),
        "s_out": get_logs(chain, {"topic0": T_SINGLE, "topic2": pa, "topic0_2_opr": "and"}, [T_SINGLE, None, pa]),
        "b_out": get_logs(chain, {"topic0": T_BATCH, "topic2": pa, "topic0_2_opr": "and"}, [T_BATCH, None, pa]),
    }
    _vals = await asyncio.gather(*jobs.values())
    res = dict(zip(jobs, _vals))
    _all, _allc, _allnote = await approval_for_all_logs(chain, a, pa, [v[0] for v in _vals])
    res["all"] = (_all, _allc)
    if _allnote: notes.append(_allnote)
    _lab = {"appr": "Approval", "all": "ApprovalForAll", "p2": "Permit2 Permit", "out": "outgoing token transfers", "s_out": "ERC-1155 TransferSingle", "b_out": "ERC-1155 TransferBatch"}
    _failed = [_lab[k] for k, (lg, c) in res.items() if "failed" in (c or "")]
    if _allnote and "failed" in _allnote: _failed.append("some ApprovalForAll candidates")
    incomplete = bool(_failed)
    if incomplete: notes.append("Incomplete: the log lookup failed for " + ", ".join(_failed) + " (source rate-limited or unavailable); retry in a minute.")
    for k, (lg, c) in res.items(): cov[k] = c
    # JSON-RPC logs carry no block timestamp: fill it for the few approval events (needed for the approval -> drain delay)
    TK = ("appr", "all", "p2", "out", "s_out", "b_out")
    miss = sorted({l["block"] for k in TK for l in res[k][0] if l.get("block") and not l.get("time")}, reverse=True)[:150]
    if miss:
        tsl = await asyncio.gather(*[chains.block_ts(chain, b) for b in miss], return_exceptions=True)
        bts = {b: t for b, t in zip(miss, tsl) if isinstance(t, int)}
        for k in TK:
            for l in res[k][0]:
                if not l.get("time") and l.get("block") in bts: l["time"] = bts[l["block"]]
    approvals = []
    for l in res["appr"][0]:
        tp = [t for t in l["topics"] if t]
        spender = a32(tp[2]) if len(tp) > 2 else None
        if len(tp) == 4:   # ERC-721 Approval(owner, approved, tokenId)
            approvals.append({"kind": "ERC-721 Approval", "standard": "ERC-721", "token": l["address"], "spender": spender, "token_id": str(hx(tp[3])),
                              "revoked": spender == "0x" + "0" * 40, "tx": l["tx"], "block": l["block"], **times(l["time"])})
        else:
            v = (_words(l["data"]) or [0])[0]
            approvals.append({"kind": "ERC-20 Approval", "standard": "ERC-20", "token": l["address"], "spender": spender, "amount_raw": str(v),
                              "unlimited": v >= UNLIMITED, "revoked": v == 0, "tx": l["tx"], "block": l["block"], **times(l["time"])})
    for l in res["all"][0]:
        tp = [t for t in l["topics"] if t]; op = a32(tp[2]) if len(tp) > 2 else None
        ok = bool((_words(l["data"]) or [0])[0])
        approvals.append({"kind": "ApprovalForAll", "standard": "ERC-721/1155", "token": l["address"], "spender": op, "approved": ok, "revoked": not ok,
                          "tx": l["tx"], "block": l["block"], **times(l["time"])})
    for l in res["p2"][0]:
        tp = [t for t in l["topics"] if t]; w = _words(l["data"])
        amt = w[0] if w else 0
        approvals.append({"kind": "Permit2 Permit", "standard": "Permit2", "token": a32(tp[2]) if len(tp) > 2 else None, "spender": a32(tp[3]) if len(tp) > 3 else None,
                          "amount_raw": str(amt), "unlimited": amt >= UNLIMITED, "expiration": w[1] if len(w) > 1 else None, "revoked": amt == 0,
                          "tx": l["tx"], "block": l["block"], **times(l["time"])})
    approvals.sort(key=lambda x: (x["block"] or 0))
    # outgoing transfers
    outs = []
    for l in res["out"][0]:
        tp = [t for t in l["topics"] if t]
        if len(tp) == 4:
            outs.append({"standard": "ERC-721", "token": l["address"], "to": a32(tp[2]), "token_id": str(hx(tp[3])), "amount": 1, "tx": l["tx"], "block": l["block"], "time": l["time"]})
        elif len(tp) == 3:
            outs.append({"standard": "ERC-20", "token": l["address"], "to": a32(tp[2]), "amount_raw": str((_words(l["data"]) or [0])[0]), "tx": l["tx"], "block": l["block"], "time": l["time"]})
    for key, std in (("s_out", "ERC-1155"), ("b_out", "ERC-1155")):
        for l in res[key][0]:
            tp = [t for t in l["topics"] if t]; w = _words(l["data"])
            outs.append({"standard": std, "token": l["address"], "operator": a32(tp[1]) if len(tp) > 1 else None, "to": a32(tp[3]) if len(tp) > 3 else None,
                         "token_id": str(w[0]) if key == "s_out" and w else None, "amount": w[1] if key == "s_out" and len(w) > 1 else None,
                         "tx": l["tx"], "block": l["block"], "time": l["time"]})
    outs = [o for o in outs if o.get("to") and o["to"] != a]
    # check NFT transfers first (the drainer pattern of interest), then ERC-20, newest first; bounded
    order = sorted(outs, key=lambda o: (o["standard"] == "ERC-20", -(o["block"] or 0)))
    txs = list(dict.fromkeys(o["tx"] for o in order))
    sem = asyncio.Semaphore(4)
    async def _snd(h):
        async with sem: return await tx_sender(chain, h)
    await tx_senders_batch(chain, txs[:80])
    senders = dict(zip(txs[:80], await asyncio.gather(*[_snd(h) for h in txs[:80]])))
    toks = sorted({x["token"] for x in approvals + outs if x.get("token")})
    tinfo = dict(zip(toks, await asyncio.gather(*[token_info(chain, t) for t in toks[:40]])))
    for x in approvals + outs:
        ti = tinfo.get(x.get("token")) or {}
        x["token_symbol"] = ti.get("symbol"); x["token_name"] = ti.get("name")
        sym = f"{ti.get('symbol') or ''} {ti.get('name') or ''}"
        spam = (ti.get("reputation") or "ok").lower() not in ("ok", "") or any(ord(ch) > 127 for ch in sym) or bool(chains.SPAMNAME.search(sym))
        x["spam_token"] = bool(spam)
        if x.get("standard") == "ERC-20" and x.get("amount_raw") is not None:
            dec = ti.get("decimals")
            x["amount"] = int(x["amount_raw"]) / 10 ** dec if dec is not None else None
    # approvals granted to a spender: index for matching drains
    def prior_approval(o):
        """approval that was in force for this token when the outgoing transfer happened (latest event per spender/kind before it)"""
        state = {}
        for ap in approvals:
            if (ap["block"] or 0) > (o["block"] or 0) or ((ap["block"] or 0) == (o["block"] or 0) and ap["tx"] == o["tx"]): continue
            if ap.get("token") != o["token"]: continue
            if ap["kind"] == "ERC-721 Approval" and ap.get("token_id") != o.get("token_id"): continue
            state[(ap["kind"] if ap["kind"] != "ERC-721 Approval" else "ERC-721 Approval", ap.get("spender") if ap["kind"] != "ERC-721 Approval" else None)] = ap
        live = [ap for ap in state.values() if not ap.get("revoked")]
        if not live: return None
        # prefer ApprovalForAll / Permit2 / ERC-20 unlimited, then latest
        live.sort(key=lambda ap: (ap["kind"] == "ApprovalForAll", ap.get("block") or 0))
        return live[-1]
    drains, nft_out = [], []
    for o in outs:
        s = senders.get(o["tx"])
        o["tx_sender"] = s
        third = bool(s and s != a)
        o.update(times(o.get("time")))
        if o["standard"] in ("ERC-721", "ERC-1155"): nft_out.append(o)
        if third:
            ap = prior_approval(o)
            d = {**o, "approval": ({k: ap.get(k) for k in ("kind", "spender", "tx", "time_utc", "time_uk", "unlimited", "token_id")} if ap else None),
                 "approval_delay_s": (o["time"] - ap["time"]) if ap and ap.get("time") and o.get("time") else None}
            drains.append(d)
    # flags
    for ap in approvals:
        ap["drainer_flags"] = drainer_flags(chain, ap.get("spender"))
        ap["known_protocol"] = None if ap["drainer_flags"] else known_protocol(chain, ap.get("spender") or "")
    for d in drains:
        fl = drainer_flags(chain, d.get("to")) + [dict(x, role="transaction sender") for x in drainer_flags(chain, d.get("tx_sender")) if x not in drainer_flags(chain, d.get("to"))]
        if d.get("approval"): fl += [dict(x, role="approved spender/operator") for x in drainer_flags(chain, d["approval"].get("spender"))]
        seen = set(); d["drainer_flags"] = [x for x in fl if not ((x["name"], x["url"]) in seen or seen.add((x["name"], x["url"])))]
        base = f"{d['standard']} moved out by a transaction sent by {d.get('tx_sender') or 'an unknown address'} (not the owner)"
        zero = d.get("standard") == "ERC-20" and d.get("amount_raw") is not None and int(d["amount_raw"]) == 0
        if d.get("spam_token") or (zero and not d["drainer_flags"]):
            d["category"] = "spam"
            d["flag"] = base + (" – zero-value transfer of a real token (likely address poisoning)" if zero and not d.get("spam_token") else " – spam / look-alike token (likely address poisoning)")
        elif d["drainer_flags"]:
            d["category"] = "documented_drainer"; d["flag"] = base + (" using an earlier " + d["approval"]["kind"] if d.get("approval") else "") + " – documented drainer address involved"
        else:
            kp = known_protocol(chain, d.get("to") or "") or known_protocol(chain, d.get("tx_sender") or "")
            d["category"] = "third_party"
            d["flag"] = base + (" using an earlier " + d["approval"]["kind"] if d.get("approval") else "") + (f" – involves labelled protocol {kp}" if kp else "")
    # fee splits: outgoing transfers from drain recipients shortly after the drain
    splits = []
    recips = []
    ranked = sorted(drains, key=lambda d: (not d.get("drainer_flags"), d["standard"] == "ERC-20", bool(d.get("spam_token"))))
    for d in ranked:
        if d["to"] not in recips and not d.get("spam_token"): recips.append(d["to"])
    doc_rc = [r for r in recips if drainer_flags(chain, r)]
    for rc in (doc_rc[:2] if doc_rc else recips[:1]):   # documented-drainer recipients first; otherwise only the top recipient (busy addresses are slow)
        pr = pad(rc)
        lg = None
        dblocks0 = [d["block"] for d in drains if d["to"] == rc and d.get("block")]
        if chain == "eth" and dblocks0:   # account tokentx limited to the ~1 day window: fast and reliable (full-history log queries on busy addresses timed out)
            for attempt in range(3):
              try:
                r = await asyncio.wait_for(chains.client.get("https://eth.blockscout.com/api", params={"module": "account", "action": "tokentx", "address": rc,
                                           "startblock": min(dblocks0), "endblock": min(dblocks0) + 7200, "sort": "asc"}), 15)
                res = r.json().get("result")
                if isinstance(res, list): break
              except Exception: res = None
              await asyncio.sleep(1.2 * (attempt + 1))
            try:
                if isinstance(res, list):
                    lg = [{"tx": t["hash"].lower(), "block": int(t["blockNumber"]), "time": int(t["timeStamp"]), "address": t["contractAddress"].lower(),
                           "topics": [T_TRANSFER, pad(t["from"]), pad(t["to"])], "data": hex(int(t.get("value") or 0))}
                          for t in res if (t.get("from") or "").lower() == rc and t.get("to")]
            except Exception: lg = None
        if lg is None:
            lg, _c = await get_logs(chain, {"topic0": T_TRANSFER, "topic1": pr, "topic0_1_opr": "and"}, [T_TRANSFER, pr], budget=15)
        dblocks = [d["block"] for d in drains if d["to"] == rc and d.get("block")]
        b0 = min(dblocks) if dblocks else 0
        t_drain = min([d["time"] for d in drains if d["to"] == rc and d.get("time")] or [0])
        cand = [l for l in lg if l["block"] and b0 <= l["block"] <= b0 + 7200]
        rows = []; spoof = 0
        for l in cand:
            tp = [t for t in l["topics"] if t]
            if len(tp) != 3: continue
            to = a32(tp[2])
            if to == rc: continue
            rows.append({"to": to, "token": l["address"], "amount_raw": str((_words(l["data"]) or [0])[0]), "tx": l["tx"], "block": l["block"], **times(l["time"])})
        # native ETH outgoing from recipient (normal txs) - Ethereum Blockscout only
        if chain == "eth":
            try:
                r = await asyncio.wait_for(chains.client.get("https://eth.blockscout.com/api", params={"module": "account", "action": "txlist", "address": rc,
                                           "startblock": b0, "endblock": b0 + 7200, "sort": "asc"}), 15)
                for t in r.json().get("result") or []:
                    if (t.get("from") or "").lower() == rc and int(t.get("value") or 0) > 0:
                        rows.append({"to": t["to"].lower(), "token": "native", "amount": int(t["value"]) / 1e18, "tx": t["hash"].lower(), "block": int(t["blockNumber"]),
                                     **times(int(t["timeStamp"]))})
            except Exception as ex: notes.append(f"native outgoing lookup for {rc[:10]} failed ({type(ex).__name__})")
        if not rows: continue
        stoks = sorted({r["token"] for r in rows if r["token"] != "native"})
        sinfo = dict(zip(stoks, await asyncio.gather(*[token_info(chain, t) for t in stoks[:20]])))
        for r in rows:
            if r["token"] == "native": r["unit"] = evmcfg.EVM[chain]["unit"]; continue
            ti = sinfo.get(r["token"]) or {}; r["unit"] = ti.get("symbol")
            sym = f"{ti.get('symbol') or ''} {ti.get('name') or ''}"
            fake_native = (ti.get("symbol") or "").upper() in (evmcfg.EVM[chain]["unit"].upper(),) and r["token"] != (evmcfg.EVM[chain].get("wnative") or "").lower()
            if fake_native or (ti.get("reputation") or "ok").lower() not in ("ok", "") or any(ord(ch) > 127 for ch in sym) or chains.SPAMNAME.search(sym):
                r["spam_token"] = True; spoof += 1; continue   # fake tokens imitating ETH/USDT etc. (address-poisoning)
            if ti.get("decimals") is not None: r["amount"] = int(r["amount_raw"]) / 10 ** ti["decimals"]
        rows = [r for r in rows if r.get("amount") and not r.get("spam_token")]
        by_unit = {}
        for r in rows: by_unit.setdefault(r["unit"] or r["token"], []).append(r)
        for unit, rs in by_unit.items():
            tot = sum(r["amount"] for r in rs); per = {}
            for r in rs: per[r["to"]] = per.get(r["to"], 0) + r["amount"]
            if len(per) < 2: continue
            parts = [{"address": k, "amount": round(v, 8), "share": round(v / tot, 4) if tot else None, "drainer_flags": drainer_flags(chain, k),
                      "known_protocol": known_protocol(chain, k)} for k, v in sorted(per.items(), key=lambda kv: -kv[1])]
            splits.append({"from": rc, "unit": unit, "total": round(tot, 8), "parts": parts, "transfers": rs[:20], "spoofed_token_transfers_dropped": spoof,
                           "note": "Outgoing transfers from the address that received the drained assets, within ~1 day of the drain. A split into a few shares can match a drainer kit's fee split, "
                                   "but can also be unrelated payments: lead only."})
    # splits whose recipients include a documented drainer address first; splits into labelled protocol contracts (swaps) are marked
    for sp in splits:
        sp["documented_drainer_recipient"] = any(p.get("drainer_flags") for p in sp["parts"])
        big = [p for p in sp["parts"] if (p.get("share") or 0) >= 0.01]
        sp["swap_like"] = any(p.get("known_protocol") for p in big)
        if sp["swap_like"] and not sp["documented_drainer_recipient"]:
            sp["note"] = ("Includes transfers to labelled protocol contracts (e.g. a DEX pool manager), so this looks like swaps / conversions rather than a "
                          "drainer fee split: lead only.")
    splits.sort(key=lambda sp: (not sp["documented_drainer_recipient"], sp["swap_like"]))
    _rank = {"documented_drainer": 0, "third_party": 1, "spam": 2}
    drains.sort(key=lambda d: (_rank.get(d.get("category"), 3), d.get("standard") == "ERC-20", -(d.get("block") or 0)))
    # graph fragment
    nodes, edges = {}, {}
    def nid(x): return x if chain == "eth" else evmcfg.nid(chain, x)
    def N(x, role=None):
        i = nid(x)
        if i not in nodes:
            n = chains.node(chain, x); 
            if role: n["approval_role"] = role
            nodes[i] = n
        elif role and not nodes[i].get("approval_role"): nodes[i]["approval_role"] = role
        return i
    N(a, "owner (queried address)")
    for ap in approvals:
        if ap.get("revoked") or not ap.get("spender"): continue
        s = N(ap["spender"], "approved spender / operator")
        if ap["drainer_flags"]: nodes[s]["drainer_flags"] = ap["drainer_flags"]
        k = (nid(a), s, "approval:" + ap["kind"] + ":" + str(ap.get("token")))
        edges[k] = {"source": nid(a), "target": s, "amount": 0, "unit": "approval", "tx": ap["tx"], "time": ap.get("time"), "count": 1, "approval": True,
                    "approval_info": {"kind": ap["kind"], "token": ap.get("token"), "token_symbol": ap.get("token_symbol"), "unlimited": ap.get("unlimited"),
                                      "drainer": bool(ap["drainer_flags"])}}
    for d in [d for d in drains if d.get("category") != "spam"]:
        t = N(d["to"], "received assets moved by another address")
        if d["drainer_flags"]: nodes[t]["drainer_flags"] = d["drainer_flags"]
        unit = (d.get("token_symbol") or "NFT") + (f" #{d['token_id']}" if d.get("token_id") else "")
        k = (nid(a), t, "drain:" + d["tx"] + ":" + str(d.get("token_id")))
        edges[k] = {"source": nid(a), "target": t, "amount": d.get("amount") or 0, "unit": unit, "tx": d["tx"], "time": d.get("time"), "count": 1, "drain": True,
                    "drain_info": {"standard": d["standard"], "tx_sender": d.get("tx_sender"), "approval_tx": (d.get("approval") or {}).get("tx"), "drainer": bool(d["drainer_flags"])}}
    for sp in splits:
        for p in sp["parts"]:
            t = N(p["address"], "split recipient")
            k = (nid(sp["from"]), t, "split:" + str(sp["unit"]))
            edges[k] = {"source": nid(sp["from"]), "target": t, "amount": p["amount"], "unit": sp["unit"], "time": None, "count": 1, "split": True,
                        "split_info": {"share": p["share"]}}
    coverage = cov.get("appr")
    if chain != "eth": notes.append("Coverage on this chain is limited to recent blocks (public RPC log windows); older approvals or drains may be missing.")
    if len(txs) > 80: notes.append(f"transaction senders checked for 80 of {len(txs)} outgoing transfers (NFT transfers first, then newest)")
    return {"chain": chain, "address": a, "approvals": approvals, "outgoing": outs, "drains": drains, "nft_out": nft_out, "fee_splits": splits,
            "counts": {"approvals": len(approvals), "drains": len(drains), "nft_out": len(nft_out), "fee_splits": len(splits),
                       "drainer_flagged": sum(1 for x in approvals + drains if x.get("drainer_flags")),
                       "drain_categories": {k: sum(1 for d in drains if d.get("category") == k) for k in ("documented_drainer", "third_party", "spam")}},
            "coverage": coverage, "notes": notes, "lead": LEAD, "documented_cases": [c for c in documented().get("cases", []) if c.get("victim", "").lower() == a],
            "graph": {"nodes": list(nodes.values()), "edges": list(edges.values())}, "incomplete": incomplete, "elapsed": round(time.time() - t0, 1)}
