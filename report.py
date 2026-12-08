"""ChainTrace PDF investigation report (fpdf2, pure Python: no headless browser, low RAM).
Input: the case JSON the browser sends (graph nodes/edges, case notes/labels, trace summary, API query log, graph PNG).
Output: an A4 PDF with cover, summary, graph, chronological trail, bridge hops, attributions, methodology and appendices.
The canonical case data is embedded in the PDF (case_data.json) so its SHA-256 can be recomputed independently."""
import ast, asyncio, base64, hashlib, io, json, os, re, subprocess, time
from collections import defaultdict, deque
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from fpdf import FPDF, FontFace
from fpdf.enums import XPos, YPos
import chains, labels, bridges, screen

VERSION = "0.11.0"
H = os.path.dirname(os.path.abspath(__file__))
UK = ZoneInfo("Europe/London")
def _commit():
    c = os.environ.get("RENDER_GIT_COMMIT")
    if c: return c[:12]
    try: return subprocess.run(["git", "-C", H, "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, timeout=3).stdout.strip() or "unknown"
    except Exception: return "unknown"
COMMIT = _commit()
LEAD = "Intelligence lead – not evidence; corroborate (e.g. production order to the VASP)"
STABLE = {"USDT", "USDC", "DAI", "USDS", "PYUSD", "FDUSD", "TUSD", "USDE", "USDC.E", "BUSD"}
PXSYM = {"BTC": "BTC", "WBTC": "BTC", "CBBTC": "BTC", "BTCB": "BTC", "ETH": "ETH", "WETH": "ETH", "STETH": "ETH", "SOL": "SOL", "WSOL": "SOL",
         "BNB": "BNB", "WBNB": "BNB", "POL": "POL", "WPOL": "POL", "MATIC": "POL", "WMATIC": "POL"}
ENDPOINT_KINDS = {"exchange", "sanctioned", "terrorism", "darknet", "ransomware", "hack", "scam", "mixer", "blocklisted", "gambling", "bridge"}
MAX_PNG = 12 * 1024 * 1024
NAVY, TEAL, AMBER, RED, GREY, LINE, HEAD, ZEBRA = (22, 38, 74), (0, 110, 130), (165, 90, 0), (170, 20, 40), (92, 100, 116), (205, 210, 220), (229, 234, 242), (247, 248, 251)

# ---------------- small helpers ----------------
def t_uk(ts):
    d = datetime.fromtimestamp(ts, UK); return d.strftime("%d/%m/%Y %H:%M:%S ") + (d.tzname() or "")
def t_utc(ts): return datetime.fromtimestamp(ts, timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC")
def t_both(ts):
    if not ts: return "–"
    a, b = datetime.fromtimestamp(ts, UK), datetime.fromtimestamp(ts, timezone.utc)
    return f"{t_uk(ts)}\n" + (b.strftime("%H:%M:%S UTC") if a.date() == b.date() else t_utc(ts))
def t_line(ts): return f"{t_uk(ts)} ({datetime.fromtimestamp(ts, timezone.utc).strftime('%H:%M:%S UTC')})" if ts else "–"
def code(c): return (c or "?").upper() if c in ("btc", "eth", "sol", "tron", "xrp") else {"bsc": "BSC", "arb": "ARB", "base": "BASE", "polygon": "POL", "op": "OP", "ltc": "LTC", "doge": "DOGE", "bch": "BCH"}.get(c) or chain_name(c)
def num(x, d=8):
    if x is None: return "–"
    try: x = float(x)
    except Exception: return str(x)
    if abs(x) >= 1000: return f"{x:,.2f}"
    s = f"{x:,.{d}f}".rstrip("0").rstrip("."); return s or "0"
def usd(x): return "–" if x is None else f"${x:,.2f}"
def unit_of(e): return (e.get("unit") or "").replace("⇄", "").strip()
def cid(i):   # node id -> (chain, bare address)
    s = str(i)
    if s.startswith("tx:"): s = s[3:]
    if ":" in s and s.split(":", 1)[0] in bridges.CH: c, a = s.split(":", 1); return c, a
    return None, s
def is_tx(i): return str(i).startswith("tx:")
def chain_name(c): return bridges.CH.get(c, (c or "?").upper(),)[0] if c in bridges.CH else (c or "?").upper()
def tx_url(c, h): return (bridges.CH[c][1] + h) if c in bridges.CH and h else None
def addr_url(c, a): return (bridges.CH[c][2] + a) if c in bridges.CH and a else None
def dom(u):
    try: return urlparse(u).netloc.replace("www.", "")
    except Exception: return ""
REDACT = re.compile(r"((?:api[-_]?key|apikey|token|secret|auth)=)[^&'\s]+", re.I)
def redact(u): return REDACT.sub(r"\1[redacted]", u)
def canon(o): return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")

# ---------------- historical prices (Coinbase Exchange daily candles; free, keyless) ----------------
async def hist_prices(need, errs):
    out = {}; now = time.time()
    async def one(sym, days):
        days = sorted(days); i = 0
        while i < len(days):
            start = days[i]; chunk = [d for d in days[i:] if d <= start + 299 * 86400]; i += len(chunk)
            iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
            url = f"https://api.exchange.coinbase.com/products/{sym}-USD/candles?granularity=86400&start={iso(start)}&end={iso(chunk[-1] + 86400)}"
            try:
                rows = await chains.get(url, ttl=chains.LONG if chunk[-1] < now - 2 * 86400 else 3600)
                for r in rows or []: out[(sym, int(r[0]))] = float(r[4])
            except Exception as ex: errs.append(f"historical price {sym}: {type(ex).__name__}")
    try: await asyncio.wait_for(asyncio.gather(*[one(s, d) for s, d in need.items() if d]), 9)
    except asyncio.TimeoutError: errs.append("historical prices: timed out (partial)")
    return out

# ---------------- upstream query log from ChainTrace's HTTP cache ----------------
def cache_sources(ids, limit=500):
    pats = sorted({str(i).lower().removeprefix("tx:").split(":")[-1] for i in ids if len(str(i)) >= 26}, key=len, reverse=True)
    if not pats: return []
    rx = re.compile("|".join(re.escape(p) for p in pats[:600])); out = []
    try: rows = chains.DB.execute("SELECT k, ts FROM cache ORDER BY ts DESC LIMIT 40000").fetchall()
    except Exception: rows = []
    for k, ts in rows:
        if not rx.search(k.lower()): continue
        try: t = ast.literal_eval(k)
        except Exception: continue
        if t and t[0] == "GET": desc = t[1]
        elif len(t) >= 3: desc = f"{t[0]}  JSON-RPC {t[1]} {str(t[2])[:160]}"
        else: continue
        out.append((ts, redact(desc)))
        if len(out) >= limit: break
    try:
        for k, ts in chains.DB.execute("SELECT k, ts FROM bridge ORDER BY ts DESC LIMIT 5000").fetchall():
            if rx.search(k.lower()): out.append((ts, f"bridge-indexer match ({k}) via Wormholescan / DLN / Mayan / Across / Midgard / LayerZero Scan / Relay"))
    except Exception: pass
    return sorted(set(out))

# ---------------- analysis of the case graph ----------------
def analyse(p):
    nodes = {n["id"]: n for n in (p.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
    edges = [e for e in (p.get("edges") or []) if isinstance(e, dict) and e.get("source") and e.get("target")]
    case = p.get("case") or {}; trace = p.get("trace") or {}
    subj = trace.get("root") or case.get("query") or ""
    subj_ids = [i for i in nodes if subj and (i == subj or i == "tx:" + subj or i.lower() == subj.lower())] or ([subj] if subj else [])
    def chain_of(i):
        c, _ = cid(i)
        return c or (nodes.get(i) or {}).get("chain") or chains.detect(cid(i)[1])[0]
    adj = defaultdict(set)
    for e in edges: adj[e["source"]].add(e["target"]); adj[e["target"]].add(e["source"])
    dist = {}; dq = deque()
    for s in subj_ids: dist[s] = 0; dq.append(s)
    while dq:
        x = dq.popleft()
        for y in adj[x]:
            if y not in dist: dist[y] = dist[x] + 1; dq.append(y)
    hops = lambda i: dist.get(i)
    inflow = defaultdict(float)
    for e in edges: inflow[e["target"]] += e.get("usd") or 0
    txs = set()
    for e in edges:
        for h in (e.get("tx"), e.get("dst_tx")):
            if h: txs.add(h)
    for i in nodes:
        if is_tx(i): txs.add(i[3:])
    times = [t for e in edges for t in (e.get("first"), e.get("time"), e.get("last")) if t]
    S = set(subj_ids)
    return dict(nodes=nodes, edges=edges, case=case, trace=trace, subj=subj, subj_ids=subj_ids, chain_of=chain_of, hops=hops, inflow=inflow, txs=txs,
                chains=sorted({chain_of(i) or "?" for i in nodes if not is_tx(i)}),
                t0=min(times) if times else None, t1=max(times) if times else None,
                out_usd=sum(e.get("usd") or 0 for e in edges if e["source"] in S and not e.get("xchain")),
                in_usd=sum(e.get("usd") or 0 for e in edges if e["target"] in S and not e.get("xchain")),
                gross=sum(e.get("usd") or 0 for e in edges if not e.get("xchain")))

def bridge_rows(A):
    seen = {}; out = []
    for e in A["edges"]:
        b = e.get("bridge") if isinstance(e.get("bridge"), dict) else None
        if not (e.get("xchain") and b): continue
        k = ((b.get("src") or {}).get("tx"), (b.get("dst") or {}).get("tx"))
        if k in seen: continue
        seen[k] = 1; out.append(dict(b, heur=bool(e.get("heur")) or b.get("method") != "deterministic"))
    for b in (A["trace"].get("bridges") or []):
        k = ((b.get("src") or {}).get("tx"), (b.get("dst") or {}).get("tx"))
        if k not in seen: seen[k] = 1; out.append(dict(b, heur=b.get("method") != "deterministic"))
    return out

def entity_rows(A, case_labels):
    rows = []
    for i, n in A["nodes"].items():
        if is_tx(i) or n.get("grp") or n.get("meta"): continue
        ul = case_labels.get(i) if isinstance(case_labels, dict) else None
        if not (n.get("kind") or n.get("name") or n.get("suggested") or ul or n.get("sources")): continue
        rows.append((labels.RISK.get(n.get("kind") or "", 0) + (200 if ul else 0), i, n, ul))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return rows

# ---------------- PDF ----------------
class PDF(FPDF):
    def __init__(s, meta, gen_ts):
        super().__init__("P", "mm", "A4")
        s.meta, s.gen_ts = meta, gen_ts
        f = os.path.join(H, "fonts")
        for st in ("", "I"): s.add_font("dv", st, os.path.join(f, "DejaVuSans.ttf"))
        for st in ("B", "BI"): s.add_font("dv", st, os.path.join(f, "DejaVuSans-Bold.ttf"))
        for st in ("", "B", "I", "BI"): s.add_font("mono", st, os.path.join(f, "DejaVuSansMono.ttf"))
        s.set_margins(14, 17, 14); s.set_auto_page_break(True, 16); s.alias_nb_pages()
        s.set_title(f"ChainTrace report – {meta.get('case_name') or ''}"); s.set_author(meta.get("investigator") or ""); s.set_creator(f"ChainTrace {VERSION} ({COMMIT})")
        s.set_subject("Cryptoasset tracing report"); s.set_lang("en-GB")
    def header(s):
        mk = (s.meta.get("marking") or "").strip()
        if mk:
            s.set_xy(s.l_margin, 6); s.set_font("dv", "B", 8); s.set_text_color(*RED); s.cell(s.epw, 4, mk.upper(), align="C")
        if s.page_no() == 1: s.set_y(17); return
        s.set_xy(s.l_margin, 10); s.set_font("dv", "", 7.5); s.set_text_color(*GREY)
        ref = s.meta.get("ref") or "no reference"
        s.cell(s.epw / 2, 4, f"ChainTrace investigation report · {s.meta.get('case_name') or ''}"[:95]); s.cell(s.epw / 2, 4, f"Ref: {ref}"[:60], align="R")
        s.set_draw_color(*LINE); s.line(s.l_margin, 14.6, s.w - s.r_margin, 14.6); s.set_y(17); s.set_text_color(0)
    def footer(s):
        s.set_y(-11); s.set_draw_color(*LINE); s.line(s.l_margin, s.get_y() - 1.5, s.w - s.r_margin, s.get_y() - 1.5)
        s.set_font("dv", "", 7); s.set_text_color(*GREY)
        s.cell(s.epw * 0.72, 4, f"Generated by ChainTrace v{VERSION} (commit {COMMIT}) · {t_utc(s.gen_ts)} · public blockchain data via third-party APIs")
        s.cell(s.epw * 0.28, 4, f"Page {s.page_no()} of {{nb}}", align="R")
        mk = (s.meta.get("marking") or "").strip()
        if mk: s.set_xy(s.l_margin, -7); s.set_font("dv", "B", 7.5); s.set_text_color(*RED); s.cell(s.epw, 4, mk.upper(), align="C")
        s.set_text_color(0)
    # text primitives
    def h1(s, t, landscape=False):
        s.add_page(orientation="L" if landscape else "P"); s.start_section(t)
        s.set_font("dv", "B", 15); s.set_text_color(*NAVY); s.cell(0, 9, t, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        s.set_draw_color(*TEAL); s.set_line_width(0.6); s.line(s.l_margin, s.get_y(), s.l_margin + 22, s.get_y()); s.set_line_width(0.2); s.ln(4); s.set_text_color(0)
    def h2(s, t):
        if s.get_y() > s.h - 40: s.add_page(orientation=s.cur_orientation)
        s.ln(2); s.set_font("dv", "B", 10.5); s.set_text_color(*NAVY); s.cell(0, 6, t, new_x=XPos.LMARGIN, new_y=YPos.NEXT); s.set_text_color(0); s.ln(0.5)
    def para(s, t, size=9, color=(30, 34, 44), style="", h=4.6):
        s.set_font("dv", style, size); s.set_text_color(*color); s.multi_cell(0, h, t, new_x=XPos.LMARGIN, new_y=YPos.NEXT); s.set_text_color(0); s.ln(1)
    def bullets(s, items, size=9):
        s.set_font("dv", "", size)
        for it in items:
            lh = round(size * 0.52, 2); s.set_x(s.l_margin); s.cell(5, lh, "•"); s.multi_cell(s.epw - 5, lh, it, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        s.ln(1)
    def box(s, t, color=AMBER, size=8.5, title=None):
        s.set_draw_color(*color); s.set_fill_color(255, 249, 236) if color == AMBER else s.set_fill_color(240, 246, 250)
        s.set_font("dv", "", size); s.set_text_color(60, 40, 0) if color == AMBER else s.set_text_color(20, 40, 60)
        txt = (title + "\n" if title else "") + t
        s.multi_cell(0, 4.4, txt, border=1, fill=True, padding=2.2, new_x=XPos.LMARGIN, new_y=YPos.NEXT); s.set_text_color(0); s.set_draw_color(*LINE); s.ln(2)
    def tbl(s, widths, size=7.5, lh=3.7, head=True):
        s.set_font("dv", "", size); s.set_draw_color(*LINE); s.set_fill_color(255, 255, 255); s.set_text_color(0)
        return s.table(col_widths=widths, first_row_as_headings=head, width=sum(widths), align="LEFT", text_align="LEFT", line_height=lh, borders_layout="HORIZONTAL_LINES",
                       headings_style=FontFace(emphasis="B", fill_color=HEAD, size_pt=size, color=NAVY), cell_fill_color=ZEBRA, cell_fill_mode="ROWS",
                       padding=(1.1, 1.3, 1.1, 1.3), wrapmode="CHAR" if False else "WORD")

MONO = FontFace(family="mono", size_pt=6.6)
MONOS = FontFace(family="mono", size_pt=6.2)
BOLD = FontFace(emphasis="B")
LEADF = FontFace(emphasis="B", color=AMBER, size_pt=6.8)
DETF = FontFace(emphasis="B", color=TEAL)
def wrap_hex(s, n=34):   # allow long hashes/addresses to break cleanly inside narrow cells
    s = str(s or ""); return "\n".join(s[i:i + n] for i in range(0, len(s), n)) if s else "–"

def kv(pdf, rows, w=(46, None)):
    w2 = w[1] or pdf.epw - w[0]
    with pdf.tbl((w[0], w2), size=8.5, lh=4.4, head=False) as t:
        for k, v, *st in rows:
            r = t.row(); r.cell(k, style=FontFace(emphasis="B", color=NAVY)); r.cell(v if v not in (None, "") else "–", style=st[0] if st else None)

def gbp(x): return "–" if x is None else f"£{x:,.2f}"
def tl_rows(TL, A, loss, case_labels):
    """the Timeline view's rows, filtered exactly like the browser (chain, asset, address/label substring, UK date range)"""
    nodes, edges = A["nodes"], A["edges"]; L = loss if isinstance(loss, dict) else {}
    vs, vt, sus = set(L.get("victims") or []), set(L.get("victim_txs") or []), L.get("suspect") or None
    def kind(i): return ((case_labels.get(i) or {}).get("kind") if isinstance(case_labels.get(i), dict) else None) or (nodes.get(i) or {}).get("kind") or ((nodes.get(i) or {}).get("info") or {}).get("kind")
    def name(i):
        if isinstance(case_labels.get(i), dict) and case_labels[i].get("name"): return case_labels[i]["name"]
        n = nodes.get(i) or {}; inf = n.get("info") or {}
        return n.get("name") or inf.get("name") or ((inf.get("suggested") or {}).get("label") and (inf["suggested"]["label"] + " (suggested)")) or ""
    q = str(TL.get("addr") or "").strip().lower(); fr, to = str(TL.get("from") or ""), str(TL.get("to") or "")
    out = []
    for e in edges:
        t = e.get("time") or e.get("last") or e.get("first")
        ch = A["chain_of"](e["source"]) or A["chain_of"](e["target"]) or ""
        u = unit_of(e)
        if TL.get("chain") and ch != TL["chain"]: continue
        if TL.get("asset") and u != TL["asset"]: continue
        if q and not any(q in str(x or "").lower() for x in (e["source"], e["target"], name(e["source"]), name(e["target"]), e.get("tx"))): continue
        if fr or to:
            if not t: continue
            d = datetime.fromtimestamp(t, UK).strftime("%Y-%m-%d")
            if (fr and d < fr) or (to and d > to): continue
        roles = []
        if e["source"] in vs or e.get("tx") in vt: roles.append("VICTIM PAYMENT" if e.get("tx") in vt else "VICTIM")
        if sus and sus in (e["source"], e["target"]): roles.append("SUSPECT")
        if kind(e["target"]) == "exchange": roles.append("TO EXCHANGE")
        elif kind(e["source"]) == "exchange": roles.append("FROM EXCHANGE")
        if e.get("xchain"): roles.append("BRIDGE")
        if e.get("heuristic") or e.get("lead") or "heuristic" in (e.get("flags") or []): roles.append("LEAD")
        out.append({"e": e, "t": t, "ch": ch, "unit": u, "roles": roles, "sn": name(e["source"]), "tn": name(e["target"])})
    return sorted(out, key=lambda r: r["t"] or 9e12)
async def timeline_section(pdf, TL, A, p, val, who, case_labels, errs):
    import loss as LS
    R = tl_rows(TL, A, p.get("loss"), case_labels)
    days = {int(r["t"] // 86400 * 86400) for r in R if r["t"]}
    hist, today = await LS._gbp(days, errs)
    pdf.h1("3.0 Timeline of fund movements", landscape=True)
    f = [f"chain = {chain_name(TL['chain'])}" if TL.get("chain") else None, f"asset = {TL['asset']}" if TL.get("asset") else None,
         f"address/label contains “{str(TL['addr'])[:60]}”" if TL.get("addr") else None, f"from {TL['from']}" if TL.get("from") else None, f"to {TL['to']}" if TL.get("to") else None]
    f = [x for x in f if x]
    pdf.para(f"{len(R)} of {len(A['edges'])} flow(s) on the graph, oldest first, as filtered in the ChainTrace Timeline view ({'; '.join(f) if f else 'no filter'}). "
             "Roles come from the investigator's marks (victim addresses / payments, suspect) and exchange attributions on the graph. "
             "GBP = the row's USD value (basis as in section 3) × the ECB USD→GBP reference rate for that day (previous working day at weekends); "
             "today's rate where no daily rate was available. Rows marked LEAD rest on a heuristic and are intelligence leads, not evidence.", size=7.6, color=GREY)
    tot = 0.0; n_ = 0
    with pdf.tbl((7, 33, 13, 54, 54, 26, 24, 26, 32), size=6.8, lh=3.2) as t:
        r = t.row(); [r.cell(x) for x in ("#", "Time (UK / UTC)", "Chain", "From", "To", "Amount", "GBP", "USD", "Role")]
        for k, x in enumerate(R[:600], 1):
            e = x["e"]; v, basis = val(e); g = None
            if v is not None:
                d0 = int(x["t"] // 86400 * 86400) if x["t"] else None
                rt = (hist.get(d0) or (None,))[0] if d0 is not None else None
                rt = rt or (today[0] if today else None)
                if rt: g = v * rt; tot += g; n_ += 1
            fl, fa, _ = who(e["source"]); tl_, ta, _ = who(e["target"])
            r = t.row(); r.cell(str(k)); r.cell(t_both(x["t"]) if x["t"] else "–"); r.cell(code(x["ch"]) if x["ch"] else "?")
            r.cell(((fl + "\n") if fl else "") + (wrap_hex(fa, 40) if not is_tx(e["source"]) else "(transaction)"), style=MONOS)
            r.cell(((tl_ + "\n") if tl_ else "") + (wrap_hex(ta, 40) if not is_tx(e["target"]) else "(transaction)"), style=MONOS)
            r.cell(f"{num(e.get('amount'))} {x['unit']}" + (f"\n×{e['count']}" if (e.get("count") or 1) > 1 else ""))
            r.cell(gbp(g)); r.cell((usd(v) + f" {basis}") if v is not None else "–"); r.cell(", ".join(x["roles"]) or "–")
    if len(R) > 600: pdf.para(f"(first 600 of {len(R)} rows shown)", size=7.2, color=GREY)
    pdf.para(f"Total of the priced rows: {gbp(tot)} ({n_} of {len(R)} rows priced). Totals add flows at every hop, so the same funds can be counted more than once; "
             "use the victim-loss section for the loss figure.", size=7.6)
def approvals_section(pdf, AP):
    """NFT / token approval and drainer tracing (v38) for the address checked in the Approvals panel (lead list, not evidence)."""
    pdf.h1("NFT and token approvals / drainer tracing", landscape=True)
    pdf.para(f"Address checked: {code(AP.get('chain'))} {AP.get('address')} · coverage: {AP.get('coverage') or '–'}. " + (AP.get("lead") or ""), size=8, color=GREY)
    for c in AP.get("documented_cases") or []:
        pdf.box(f"{c.get('what')} Source: {c.get('src')} ({c.get('url')})", color=AMBER, title="Documented public report about this address")
    dr = AP.get("drains") or []
    main = [d for d in dr if d.get("category") != "spam"]; spam = [d for d in dr if d.get("category") == "spam"]
    pdf.h2(f"Assets moved out by a transaction the owner did not send ({len(main)})")
    if main:
        with pdf.tbl((22, 30, 44, 44, 40, 40, pdf.epw - 220), size=6.2, lh=2.9) as t:
            r = t.row(); [r.cell(x) for x in ("Asset", "Time (UK / UTC)", "Moved to", "Transaction / sender", "Approval used", "Drainer flags (source)", "Assessment")]
            for d in main[:40]:
                r = t.row()
                r.cell(f"{d.get('standard')}\n{d.get('token_symbol') or ''}" + (f" #{d['token_id']}" if d.get("token_id") else "") + (f"\n{num(d['amount'])}" if d.get("standard") == "ERC-20" and d.get("amount") is not None else ""))
                r.cell(t_both(d["time"]) if d.get("time") else "–")
                r.cell(wrap_hex(d.get("to"), 30), style=MONOS)
                r.cell(wrap_hex(d.get("tx"), 30) + f"\nsender {wrap_hex(d.get('tx_sender'), 30)}", style=MONOS)
                ap = d.get("approval")
                r.cell((f"{ap['kind']}\nspender {wrap_hex(ap.get('spender'), 30)}\n{ap.get('time_utc') or ''}" if ap else "no earlier approval found in coverage"))
                r.cell("\n".join(f"{f['name']} – {f.get('url') or f.get('src')}" for f in d.get("drainer_flags") or []) or "–", style=LEADF if d.get("drainer_flags") else None)
                r.cell(d.get("flag") or "")
    else: pdf.para("None found in the coverage above.", size=8)
    if spam: pdf.para(f"{len(spam)} further zero-value, spam or look-alike token transfer(s) sent by other addresses (likely address poisoning) are kept separate and not listed here.", size=7.4, color=GREY)
    aps = [a for a in AP.get("approvals") or [] if not a.get("revoked")]
    pdf.h2(f"Approvals granted by the address, still in force at their latest event ({len(aps)})")
    if aps:
        with pdf.tbl((30, 40, 48, 34, 40, pdf.epw - 192), size=6.2, lh=2.9) as t:
            r = t.row(); [r.cell(x) for x in ("Type", "Token / NFT contract", "Spender / operator", "Amount", "Time (UK / UTC)", "Spender label (source)")]
            for a in aps[-40:]:
                r = t.row(); r.cell(a["kind"]); r.cell(f"{a.get('token_symbol') or ''}\n{wrap_hex(a.get('token'), 30)}", style=MONOS)
                r.cell(wrap_hex(a.get("spender"), 30), style=MONOS)
                r.cell("unlimited" if a.get("unlimited") else ("approved for all" if a["kind"] == "ApprovalForAll" else (f"token #{a['token_id']}" if a.get("token_id") else "–")))
                r.cell(t_both(a["time"]) if a.get("time") else "–")
                r.cell("\n".join(f"{f['name']} – {f.get('url') or f.get('src')}" for f in a.get("drainer_flags") or []) or (a.get("known_protocol") or "–"), style=LEADF if a.get("drainer_flags") else None)
    for sp in AP.get("fee_splits") or []:
        pdf.h2(f"Outgoing split from {sp['from']} in {sp['unit']} (possible drainer fee split – lead)")
        pdf.para(" · ".join(f"{p['address']}: {num(p['amount'])} {sp['unit']} ({(p['share'] or 0) * 100:.1f}%)" + (" [documented drainer: " + "; ".join(f["name"] for f in p["drainer_flags"]) + "]" if p.get("drainer_flags") else "")
                            + (f" [labelled protocol: {p['known_protocol']}]" if p.get("known_protocol") else "") for p in sp["parts"][:12]), size=7.2)
        pdf.para(sp.get("note") or "", size=7, color=GREY)

def prodorder_section(pdf, P):
    """Production-order draft list (v24): likely exchange deposit addresses per exchange with the incoming transfers (lead list, not evidence)."""
    pdf.h1("Production order draft list – likely exchange deposit addresses")
    pdf.box(P["wording"], color=AMBER, title="DRAFT LEAD LIST – NOT EVIDENCE – NOT LEGAL ADVICE")
    for g in P["groups"]:
        c = g.get("contact") or {}
        pdf.h2(f"{g['exchange']} – {g['addresses']} address(es), {len(g['rows'])} transfer row(s)" + (f", {gbp(g['gbp_then'])} on the day" if g.get("gbp_then") else "") + (" (leads only)" if g["lead_only"] else ""))
        pdf.para(("Published law-enforcement route: " + " · ".join(x for x in (c.get("portal"), c.get("email")) if x) + f" (source: {c.get('source_url')}, checked {c.get('verified')})") if c
                 else "Published law-enforcement route: not recorded – find the current route on the firm's own website.", size=7.6)
        with pdf.tbl((40, 30, 30, 34, 26, 22, pdf.epw - 182), size=6.4, lh=3.0) as t:
            r = t.row(); [r.cell(x) for x in ("Deposit address", "Type / confidence", "Transaction", "Time (UK / UTC)", "Amount", "GBP on the day", "Reason")]
            for x in g["rows"][:60]:
                r = t.row(); r.cell(f"{code(x['chain'])} " + wrap_hex(x["address"], 30), style=MONOS, link=addr_url(x["chain"], x["address"]))
                r.cell(f"{x['type']}\n{int(x['confidence'] * 100)}% ({x['level']})", style=LEADF if x["lead"] else None)
                r.cell(wrap_hex(x["txid"], 28) if x.get("txid") else (x.get("note") or "–"), style=MONOS if x.get("txid") else None, link=tx_url(x["chain"], x["txid"]) if x.get("txid") else None)
                r.cell(t_both(x["time"]) if x.get("time") else "–"); r.cell(f"{num(x['amount'])} {x['asset']}" if x.get("amount") is not None else "–")
                r.cell(gbp(x.get("gbp_then"))); r.cell(x["reason"][:220], style=LEADF if x["lead"] else None)
        if len(g["rows"]) > 60: pdf.para(f"… {len(g['rows']) - 60} more row(s) in production_order_draft.csv.", size=7)
    pdf.para("Method: " + P["method"], size=7.2)

def risk_section(pdf, K):
    """Per-address risk score (v26): transparent factor breakdown. Indicative lead, not evidence."""
    pdf.h1(f"Address risk score – {K['score']} / 100 ({K['level']})")
    pdf.box(K["lead"], color=AMBER, title="INDICATIVE LEAD – NOT EVIDENCE")
    pdf.para(f"{code(K['chain'])} {K['address']}" + (" – on an official sanctions list: score pinned to 100 (factor total " + str(K['raw_score']) + ")" if K.get("pinned") else ""), size=8.5)
    with pdf.tbl((52, 18, 18, pdf.epw - 88), size=7, lh=3.2) as t:
        r = t.row(); [r.cell(x) for x in ("Factor", "Weight", "Points", "Evidence")]
        for f in K["factors"]:
            r = t.row(); r.cell(f["label"]); r.cell(str(f["weight"])); r.cell(str(f["points"])); r.cell("; ".join(f["evidence"])[:400])
    for n in K.get("notes") or []: pdf.para("Note: " + n, size=7.4)
    pdf.para("Method: " + K["method"], size=7.2)

def loss_section(pdf, L):
    """Victim loss and fund-flow summary: totals, destinations, held balances, hop-by-hop table, method (statement-friendly wording)."""
    pdf.h1("Victim loss and fund-flow summary")
    pay = L["payments"]; ts = [x["time"] for x in pay if x.get("time")]
    amt = "; ".join(f"{num(T['amount'])} {T['asset']}" for T in L["totals"])
    s_ = (f"From the transactions on this graph, {sum(T['payments'] for T in L['totals'])} payment(s) were made from the victim address(es) "
          + (f"between {t_line(min(ts))} and {t_line(max(ts))} " if ts and min(ts) != max(ts) else (f"on {t_line(ts[0])} " if ts else ""))
          + f"totalling {amt}.")
    if L.get("total_gbp_then") is not None:
        s_ += f" Valued on the day of each payment this was {gbp(L['total_gbp_then'])} ({usd(L['total_usd_then'])})" + ("" if L["then_complete"] else ", for the payments that have a daily price") + "."
    if L.get("total_gbp_now") is not None:
        g = L.get("gbp_rate_now") or {}
        s_ += f" At today's prices ({L['generated_uk'][:10]}) it is worth {gbp(L['total_gbp_now'])} ({usd(L['total_usd_now'])})."
    pdf.para(s_, size=9)
    held = L.get("held") or []
    if held: pdf.para(f"Of the funds traced, {gbp(L.get('held_gbp_now'))} ({usd(L.get('held_usd_now'))}) at today's prices is attributed to {len(held)} address(es) that still hold at least that amount (see “Still held”).", size=9)
    pdf.box(f"Tracing method: {L['method_name']}. {L['method_text']} The figures attributed to victim funds below depend on this method; FIFO, LIFO and proportional are all "
            "recognised conventions and can give different figures. Quote the method with any figure.", color=TEAL, title="Method")
    pdf.h2("Total lost per asset")
    with pdf.tbl((16, 30, 12, 31, 31, 31, pdf.epw - 151), size=7.4) as t:
        r = t.row(); [r.cell(x) for x in ("Asset", "Amount", "No.", "On the day (GBP)", "On the day (USD)", "Today (GBP)", "Today (USD)")]
        for T in L["totals"]:
            r = t.row(); r.cell(T["asset"], style=BOLD); r.cell(num(T["amount"])); r.cell(str(T["payments"]))
            part = "" if T["then_complete"] or T["usd_then"] is None else "\n(part)"; r.cell(gbp(T["gbp_then"]) + part); r.cell(usd(T["usd_then"]) + part); r.cell(gbp(T["gbp_now"])); r.cell(usd(T["usd_now"]))
    pdf.h2(f"Victim payments ({len(pay)})")
    with pdf.tbl((28, 44, 38, 24, 24, pdf.epw - 158), size=6.6, lh=3.1) as t:
        r = t.row(); [r.cell(x) for x in ("Time (UK / UTC)", "Transaction", "To", "Amount", "On the day", "Today")]
        for x in pay[:60]:
            r = t.row(); r.cell(t_both(x["time"]) if x.get("time") else "no date on graph")
            r.cell(wrap_hex(x.get("tx") or "–", 32), style=MONOS, link=tx_url(x.get("chain"), x.get("tx")))
            r.cell((x.get("to_label") + "\n" if x.get("to_label") else "") + wrap_hex(x["to"], 26), style=MONOS)
            r.cell(f"{num(x['amount'])} {x['asset']}" + (f"\n×{x['count']} merged" if x.get("aggregated") else "")); r.cell(gbp(x["gbp_then"]) + ("\n" + usd(x["usd_then"]) if x["usd_then"] is not None else "")); r.cell(gbp(x["gbp_now"]))
    pdf.h2("Where the funds went")
    with pdf.tbl((44, 42, 30, 14, pdf.epw - 130), size=7.2) as t:
        r = t.row(); [r.cell(x) for x in ("Destination", "Amount (victim funds)", "Today (GBP)", "% of loss", "Notes")]
        for c in L["categories"]:
            r = t.row(); r.cell(c["name"], style=BOLD); r.cell("; ".join(f"{num(a)} {u}" for u, a in c["by_asset"].items()))
            r.cell(gbp(c.get("gbp_now"))); r.cell(f"{c['pct_of_loss']}%" if c.get("pct_of_loss") is not None else "–"); r.cell(("Includes leads. " if c["lead"] else "") + c["wording"], style=LEADF if c["lead"] else None)
    dest = [d for d in L["destinations"] if d["cat"] in ("exchange", "bridge", "mixer", "sanctioned", "returned")]
    if dest:
        pdf.h2("Exchanges, VASPs and other endpoints")
        with pdf.tbl((22, 28, 48, 24, 26, pdf.epw - 148), size=6.6, lh=3.1) as t:
            r = t.row(); [r.cell(x) for x in ("Category", "Entity / label", "Address", "Amount", "Today (GBP)", "Deposit ref / notes")]
            for d in dest[:80]:
                r = t.row(); r.cell(d["cat_name"]); r.cell(d.get("entity") or d.get("label") or "Unlabelled")
                r.cell(f"{code(d.get('chain'))} " + wrap_hex(d["id"], 30), style=MONOS, link=addr_url(d.get("chain"), d["id"])); r.cell(f"{num(d['amount'])} {d['unit']}"); r.cell(gbp(d.get("gbp_now")))
                note = []
                if d.get("destination_tags"): note.append("XRP destination tag(s): " + ", ".join(d["destination_tags"]) + " (identifies the customer at the VASP)")
                if d.get("sanctions"): note += [str(x) for x in d["sanctions"]]
                if d.get("lead"): note.append("; ".join(d["lead"]) + ". " + LEAD)
                r.cell("\n".join(note) or "–", style=LEADF if d.get("lead") else None)
    if held:
        pdf.h2("Still held in identified wallets (restraint / freezing)")
        pdf.para("Victim funds attributed (by the method above) to addresses that still hold at least that amount. Balances move: re-check immediately before any application.", size=7.6, color=GREY)
        with pdf.tbl((50, 28, 28, 30, pdf.epw - 136), size=6.8, lh=3.2) as t:
            r = t.row(); [r.cell(x) for x in ("Address", "Victim funds", "Address balance", "Today (GBP)", "Balance source")]
            for d in held:
                r = t.row(); r.cell(f"{code(d.get('chain'))} " + ((d.get("label") + "\n") if d.get("label") else "") + wrap_hex(d["id"], 34), style=MONOS, link=addr_url(d.get("chain"), d["id"]))
                r.cell(f"{num(d['amount'])} {d['unit']}"); r.cell(f"{num(d.get('balance'))} {d['unit']}"); r.cell(gbp(d.get("gbp_now")))
                r.cell("checked live at " + t_line(d["balance_time"]) if d.get("balance_src") == "live" and d.get("balance_time") else "as recorded on the graph (time of lookup)")
    if L.get("swaps"):
        pdf.h2("Swaps on the route"); pdf.bullets([f"{x.get('text') or ''} ({x.get('venue') or ''}), tx {x.get('tx') or ''}" + ("" if x.get("decoded") else " – partly inferred") for x in L["swaps"]], size=7.6)
    pdf.add_page(orientation="L"); pdf.h2(f"Hop-by-hop table ({len(L['hops'])} flows carrying victim funds)")
    pdf.para("Hop 0 is the victim payment. ‘Victim funds’ is the part of each transfer attributed to the victim under the stated method; ‘%’ is that part as a share of the transfer.", size=7.4, color=GREY)
    with pdf.tbl((8, 30, 50, 40, 40, 24, 24, 10, pdf.epw - 226), size=6.1, lh=2.9) as t:
        r = t.row(); [r.cell(x) for x in ("Hop", "Time (UK / UTC)", "Transaction", "From", "To", "Amount", "Victim funds", "%", "Basis / onward")]
        for h in L["hops"][:250]:
            lead = bool(h["lead"])
            r = t.row(); r.cell(str(h["hop"])); r.cell(t_both(h["time"]) if h.get("time") else "–")
            r.cell(wrap_hex(h.get("tx") or "–", 32), style=MONOS, link=tx_url(h.get("chain"), h.get("tx")))
            r.cell(((h["from_label"] + "\n") if h.get("from_label") else "") + wrap_hex(h["from"], 24), style=MONOS); r.cell(((h["to_label"] + "\n") if h.get("to_label") else "") + wrap_hex(h["to"], 24), style=MONOS)
            r.cell(f"{num(h['amount'])} {h['asset']}" + (f" ×{h['count']}" if h["count"] > 1 else "")); r.cell(f"{num(h['tainted'])} {h['asset']}"); r.cell(f"{h['pct']}" if h.get("pct") is not None else "–")
            r.cell(h["basis"] + " → " + h["onward"] + (("\nLEAD: " + "; ".join(h["lead"])) if lead else "") + (f"\ntag {h['destination_tag']}" if h.get("destination_tag") is not None else ""), style=LEADF if lead else None)
    rc = L.get("reconciliation") or []
    if rc:
        pdf.h2("Reconciliation"); pdf.para("Per asset: amount lost, amount accounted for in the destinations above (plus any converted to another asset by a swap or bridge), and the difference "
                                           "(normally network fees and rounding).", size=7.4, color=GREY)
        with pdf.tbl((26, 39, 39, 39, 39), size=7) as t:
            r = t.row(); [r.cell(x) for x in ("Asset", "Lost", "Accounted for", "Converted out", "Difference")]
            for x in rc: r = t.row(); r.cell(x["asset"]); r.cell(num(x["lost"])); r.cell(num(x["accounted"])); r.cell(num(x["converted_out"])); r.cell(num(x["difference"]))
    if L.get("warnings"): pdf.h2("Notes on this calculation"); pdf.bullets(L["warnings"], size=7.4)
    pdf.box(" ".join(L["caveats"]) + " Prices: " + L["price_sources"], color=AMBER, title="Limits of this summary")

async def build(p):
    """p: case payload from the browser. Returns (pdf_bytes, info)."""
    gen = time.time(); errs = []
    case = p.get("case") or {}; meta_in = p.get("meta") or {}
    meta = {"ref": (meta_in.get("ref") or "").strip()[:80], "investigator": (meta_in.get("investigator") or "").strip()[:120],
            "marking": (meta_in.get("marking") or "").strip()[:60], "notes": (meta_in.get("notes") or "").strip()[:4000],
            "case_name": (case.get("name") or "Untitled case")[:120]}
    import evidence   # lazy (evidence imports this module)
    le = evidence.clean_le(meta_in.get("le")); pack = bool(meta_in.get("evidence_pack"))
    if isinstance(p.get("meta"), dict) and (le or "le" in p["meta"]): p["meta"]["le"] = le   # hashed exactly as printed
    data = {k: p.get(k) for k in ("case", "nodes", "edges", "trace", "meta", "log")}
    if isinstance(p.get("loss"), dict): data["loss"] = p["loss"]   # victim-loss spec (victims, payments, suspect, method)
    data_bytes = canon(data); data_sha = hashlib.sha256(data_bytes).hexdigest()
    png = None; png_sha = None
    if isinstance(p.get("png"), str) and p["png"].startswith("data:image/png;base64,"):
        try:
            png = base64.b64decode(p["png"].split(",", 1)[1], validate=True)
            if len(png) > MAX_PNG or not png.startswith(b"\x89PNG"): png = None; errs.append("graph image rejected (too large or not PNG)")
            else: png_sha = hashlib.sha256(png).hexdigest()
        except Exception: png = None; errs.append("graph image could not be decoded")
    A = analyse(p); nodes, edges = A["nodes"], A["edges"]; case_labels = case.get("labels") or {}
    # historical USD for native assets
    need = defaultdict(set)
    for e in edges:
        sym = PXSYM.get(unit_of(e).upper()); t = e.get("time") or e.get("last")
        if sym and t: need[sym].add(int(t // 86400 * 86400))
    hp = await hist_prices(need, errs) if need else {}
    def val(e):
        u = unit_of(e).upper(); t = e.get("time") or e.get("last"); a = e.get("amount")
        if a is None: return None, "–"
        if u in STABLE: return float(a), "P"
        sym = PXSYM.get(u)
        if sym and t and (sym, int(t // 86400 * 86400)) in hp: return float(a) * hp[(sym, int(t // 86400 * 86400))], "D"
        if e.get("usd") is not None: return float(e["usd"]), "T"
        return None, "–"
    pdf = PDF(meta, gen)
    nm = lambda i: (case_labels.get(i) or {}).get("name") if isinstance(case_labels.get(i), dict) else None
    def who(i):
        n = nodes.get(i) or {}; c, a = cid(i)
        lab = nm(i) or n.get("name")
        return lab, a, A["chain_of"](i)
    B = bridge_rows(A); ents = entity_rows(A, case_labels)
    sugg = [r for r in ents if r[2].get("suggested")]; heur = [b for b in B if b["heur"]]
    trace = A["trace"]; params = case.get("params") or {}
    mode = case.get("mode") or ("auto" if trace.get("type") == "autotrace" else "lookup")
    # ---------- cover ----------
    pdf.add_page(); pdf.start_section("Cover")
    pdf.set_fill_color(*NAVY); pdf.rect(0, 0, pdf.w, 46, style="F")
    pdf.set_xy(14, 13); pdf.set_font("dv", "B", 9); pdf.set_text_color(150, 220, 235); pdf.cell(0, 5, "CHAINTRACE", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(14); pdf.set_font("dv", "B", 21); pdf.set_text_color(255); pdf.cell(0, 11, "Cryptoasset Investigation Report", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(14); pdf.set_font("dv", "", 9.5); pdf.set_text_color(200, 210, 230); pdf.cell(0, 5, "Blockchain tracing summary generated from public ledger data", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_y(54); pdf.set_text_color(*NAVY); pdf.set_font("dv", "B", 15); pdf.multi_cell(0, 7, meta["case_name"], new_x=XPos.LMARGIN, new_y=YPos.NEXT); pdf.ln(3); pdf.set_text_color(0)
    subj_disp = A["subj"] or "–"
    kv(pdf, [
        ("Case reference", meta["ref"] or "(not entered)"),
        ("Investigator", meta["investigator"] or "(not entered)"),
        ("Handling marking", meta["marking"] or "(none entered)"),
        ("Subject", subj_disp, MONO),
        ("Scope", f"{ {'auto': 'AutoTrace', 'trace': 'Multi-hop trace', 'lookup': 'Lookup / manual expansion'}.get(mode, mode)}"
                  + (f" · {trace.get('direction') or params.get('dir') or ''} · max {trace.get('hops') or params.get('amax') or params.get('hops')} hops" if mode != "lookup" else "")
                  + (f" · min ${(trace.get('params') or {}).get('min_usd')}" if (trace.get('params') or {}).get('min_usd') is not None else "")
                  + (" · bridge hops followed" if (trace.get("params") or {}).get("follow_bridges") else "")),
        ("Chains in graph", ", ".join(chain_name(c) for c in A["chains"]) or "–"),
        ("Report generated (UK)", t_uk(gen)), ("Report generated (UTC)", t_utc(gen)),
        ("Case created / updated", (f"{t_uk(case['created'] / 1000)} / {t_uk(case['updated'] / 1000)}" if case.get("created") and case.get("updated") else "–")),
        ("ChainTrace version", f"v{VERSION} · commit {COMMIT}"),
        ("Case data SHA-256", data_sha, MONO),
        ("Graph image SHA-256", png_sha or "(no image)", MONO),
    ])
    if le:
        cov = [(k2, le.get(k)) for k, k2 in (("crime_ref", "Crime reference"), ("rf_ref", "Report Fraud ref"), ("nfib_code", "NFIB code"), ("offence", "Offence(s)")) if le.get(k)]
        if cov: pdf.ln(1); kv(pdf, cov)
    pdf.ln(2)
    if meta["notes"]: pdf.h2("Investigator notes"); pdf.para(meta["notes"], size=8.8)
    pdf.box("The case data SHA-256 is computed over the canonical JSON of the case data exactly as received by ChainTrace "
            "(UTF-8, keys sorted, no whitespace). That JSON is embedded in this PDF as the attachment case_data.json. "
            "Extract it and run sha256sum to confirm the data is unchanged since this report was generated. "
            "The graph image hash covers the embedded PNG.", color=TEAL, title="Integrity")
    pdf.box("This document was generated automatically by ChainTrace, an analysis tool that reads public blockchain records via third-party APIs. "
            "It is not an official form or template of any police force, agency or court. Attributions are only as reliable as their sources (see Sections 5 and 7). "
            "Items marked “Intelligence lead” are not evidence and need independent corroboration.", color=AMBER, title="About this document")
    # ---------- UK case details (investigator-entered; never invented) ----------
    try: V = evidence.vasp_schedule(p)
    except Exception as ex: V = []; errs.append(f"VASP schedule: {type(ex).__name__}")
    if le or pack:
        pdf.h1("UK case details (investigator-entered)")
        pdf.para("These fields were typed by the investigator. ChainTrace does not create, check or look up crime, Report Fraud / Action Fraud (NFRC) or NFIB references. "
                 "Blank fields were not entered. Report Fraud replaced Action Fraud on 4 December 2025; NFIB classification codes are those in the Home Office Counting Rules for fraud.", size=7.8, color=GREY)
        kv(pdf, [(lab, (val or "(not entered)") if k != "facts" else None) for k, (lab, _) in evidence.LE_FIELDS.items() for val in [le.get(k)] if k != "facts"], w=(70, None))
        pdf.h2("Facts of the case (investigator-entered)"); pdf.para(le.get("facts") or "(not entered)", size=8.6)
        if V:
            pdf.h2("Exchanges / VASPs identified in the graph")
            pdf.para("Each firm below has a draft records request in the evidence pack (vasp_drafts/), and the full address schedule is in Appendix C. "
                     "The drafts are not court orders: the officer must complete them and serve them through the proper legal route.", size=8)
            with pdf.tbl((52, 22, 40, 40, pdf.epw - 154), size=7.4) as t:
                r = t.row(); [r.cell(x) for x in ("Firm", "Addresses", "Traced in (USD)", "Traced out (USD)", "Basis")]
                for v in V:
                    r = t.row(); r.cell(v["entity"], style=BOLD); r.cell(str(len(v["addresses"]))); r.cell(usd(v["in_usd"])); r.cell(usd(v["out_usd"]))
                    r.cell("Inferred deposit address only – " + LEAD if v["lead_only"] else "Dataset / explorer / investigator label", style=LEADF if v["lead_only"] else None)
        pdf.box("This report and any draft request produced with it are analysis products. On-chain data and third-party labels are intelligence leads to be corroborated by the "
                "VASP's own records (for example via a production order under POCA 2002 s.345 or PACE 1984 Sch 1, made by a judge on the officer's application, or a voluntary "
                "request). Overseas firms may need mutual legal assistance. Take your own legal advice.", color=AMBER, title="Use of this pack")
    # ---------- 1 executive summary ----------
    pdf.h1("1. Executive summary")
    n_addr = sum(1 for i in nodes if not is_tx(i))
    kv(pdf, [("Subject", subj_disp, MONO), ("Addresses in graph", f"{n_addr} across {len(A['chains'])} chain(s): " + ", ".join(chain_name(c) for c in A["chains"])),
             ("Transactions referenced", f"{len(A['txs'])} unique transaction hashes · {len(edges)} flow edges"),
             ("Activity period", f"{t_uk(A['t0'])} – {t_uk(A['t1'])}" if A["t0"] else "–"),
             ("Subject outflows (graph)", usd(A["out_usd"]) + "  (valued at trace time)"), ("Subject inflows (graph)", usd(A["in_usd"]) + "  (valued at trace time)"),
             ("Gross value of all edges", usd(A["gross"]) + "  (sum over every hop: the same funds may be counted more than once)"),
             ("Cross-chain hops", f"{len(B)} ({len(B) - len(heur)} deterministic, {len(heur)} heuristic lead)"),
             ("Risk score", f"{(case.get('risk') or trace.get('risk') or {}).get('score', '–')} / 100 ({(case.get('risk') or trace.get('risk') or {}).get('level', '–')})  · ChainTrace exposure heuristic, not a legal finding")], w=(50, None))
    # key endpoints
    eps = []
    if trace.get("endpoints"):
        for x in trace["endpoints"]:
            eps.append((x.get("name") or "", x.get("category") or "", x.get("id"), x.get("usd"), x.get("hops"), bool(x.get("suggested")), ", ".join(x.get("sources") or []) if isinstance(x.get("sources"), list) else (x.get("sources") or "")))
    else:
        for _, i, n, ul in ents:
            k = (ul or {}).get("kind") if isinstance(ul, dict) else None
            k = k or n.get("kind")
            if k in ENDPOINT_KINDS or n.get("suggested"):
                eps.append((nm(i) or n.get("name") or "", k or "exchange-deposit (suggested)", i, A["inflow"].get(i) or None, A["hops"](i), bool(n.get("suggested")), ", ".join(sorted({s.get("source") for s in n.get("sources") or [] if isinstance(s, dict)}))))
    for b in B:
        eps.append((b.get("bridge") or "bridge", "bridge hop → " + chain_name((b.get("dst") or {}).get("chain")), (b.get("dst") or {}).get("address"), b.get("usd"), None, b["heur"], b.get("provider") or ""))
    pdf.h2("Key endpoints reached")
    if eps:
        with pdf.tbl((45, 25, 52, 21, 10, 29), size=7.3) as t:
            r = t.row(); [r.cell(x) for x in ("Entity", "Category", "Address", "Flow in (USD)", "Hops", "Basis")]
            for name, cat, i, u, hp_, lead, src in eps[:40]:
                r = t.row(); r.cell(name or "(unnamed)", style=BOLD); r.cell(cat); r.cell(wrap_hex(cid(i)[1] if i else "", 30), style=MONOS); r.cell(usd(u)); r.cell("–" if hp_ is None else str(hp_))
                r.cell("Intelligence lead" if lead else ("Dataset label" + (f" ({src})" if src else "")), style=LEADF if lead else FontFace(size_pt=6.6))
        pdf.para("Flow-in is the value on graph edges into the endpoint, at trace-time prices. For AutoTrace runs it is the total flow the endpoint received from traced branches, "
                 "which is an upper bound on the subject's funds (see Section 7).", size=7.3, color=GREY)
    else: pdf.para("No labelled endpoints (exchange, sanctioned, mixer, bridge, etc.) were reached in this graph.", size=8.5)
    # highest risk exposures
    pdf.h2("Highest risk exposures")
    risk = [r for r in ents if labels.RISK.get(r[2].get("kind") or "", 0) >= 35]
    reasons = list((case.get("risk") or trace.get("risk") or {}).get("reasons") or [])
    if risk:
        with pdf.tbl((54, 24, 62, 14, 28), size=7.3) as t:
            r = t.row(); [r.cell(x) for x in ("Entity", "Category", "Address", "Hops", "Label sources")]
            for _, i, n, ul in risk[:15]:
                r = t.row(); r.cell(n.get("name") or "", style=BOLD); r.cell(n.get("kind") or "", style=FontFace(emphasis="B", color=RED)); r.cell(wrap_hex(cid(i)[1], 34), style=MONOS)
                r.cell("–" if A["hops"](i) is None else str(A["hops"](i))); r.cell(", ".join(sorted({s.get("source") for s in n.get("sources") or [] if isinstance(s, dict)}))[:80])
    else: pdf.para("No high-risk categories (sanctioned, mixer, darknet, hack, scam, ransomware, gambling, blocklisted) appear in the graph.", size=8.5)
    # sanctions + community reports: re-screened server-side against the lists loaded now (not trusting browser-side flags)
    scr_s, scr_r = [], []
    for i in nodes:
        if is_tx(i) or (nodes.get(i) or {}).get("grp"): continue
        c, a = A["chain_of"](i), cid(i)[1]
        if c not in screen.SUPPORTED or not a: continue
        for h in screen.sanctions(c, a): scr_s.append((i, c, a, h))
        if not screen.sanctions(c, a):
            try: rep = screen.community(c, a, labels.db_labels(c, a))
            except Exception: rep = None
            if rep: scr_r.append((i, c, a, rep))
    pdf.h2("Sanctions and community-report screening")
    L = screen.S["lists"]
    pdf.para("Every address in the graph was screened when this report was generated against: " + "; ".join(
        f"{x.get('short')} as of {x.get('as_of') or '?'} ({x.get('addresses')} digital-currency addresses)" for x in L.values()) + ". Sources are listed in Section 7.", size=7.6, color=GREY)
    if scr_s:
        pdf.box(f"{len({x[0] for x in scr_s})} address(es) in this graph exactly match an entry on an official sanctions list. "
                "A match is on the exact address string published by the authority: confirm on the official list before any action.", color=RED, title="Sanctions list matches")
        with pdf.tbl((46, 12, 38, 34, 20, 32), size=7) as t:
            r = t.row(); [r.cell(x) for x in ("Address", "Chain", "List entry", "Programme / regime", "Designated", "Source")]
            for i, c, a, h in scr_s[:60]:
                r = t.row(); r.cell(wrap_hex(a, 30), style=MONOS); r.cell(code(c))
                r.cell(f"{h['short']}: {h['entry']}" + (f" (ID {h['uid']})" if h['list'] == 'ofac' else f" (ref {h['uid']})"), style=FontFace(emphasis="B", color=RED))
                r.cell(", ".join(h.get("programs") or [])[:120] or "–"); r.cell(h.get("designated") or "–"); r.cell(f"list as of {h.get('as_of')}\n{h.get('url') or ''}", style=FontFace(size_pt=6))
        pdf.bullets([f"{cid(i)[1]} {h['wording']}." for i, c, a, h in scr_s[:20]], size=7.6)
    else: pdf.para("No address in the graph matches the OFAC SDN list or the UK Sanctions List digital-currency addresses.", size=8.5)
    if scr_r:
        pdf.box("Community reports: unverified leads. These come from public scam/hack/phishing datasets"
                + (" and Chainabuse" if any((x[3].get("chainabuse") or {}).get("count") for x in scr_r) else "")
                + ". They are not verified by ChainTrace and are not evidence; corroborate before reliance.", color=AMBER, title="Community reports")
        with pdf.tbl((50, 12, 12, 30, 78), size=7) as t:
            r = t.row(); [r.cell(x) for x in ("Address", "Chain", "Reports", "Categories", "Sources")]
            for i, c, a, rep in scr_r[:60]:
                ca = rep.get("chainabuse") or {}
                srcs = "; ".join(f"{d['source']}: {d.get('name') or d['category']}" for d in rep.get("datasets") or [])
                if ca.get("count"): srcs += f"; Chainabuse: {ca['count']} report(s), e.g. " + ", ".join(f"{(x.get('created') or '')[:10]} {x.get('url')}" for x in (ca.get("reports") or [])[:2])
                r = t.row(); r.cell(wrap_hex(a, 32), style=MONOS); r.cell(code(c)); r.cell(str(rep["count"])); r.cell(", ".join(rep.get("categories") or []))
                r.cell(srcs[:300], style=LEADF)
    findings = []
    if scr_s: findings.append(f"SANCTIONS: {len({x[0] for x in scr_s})} graph address(es) match official sanctions list entries: " + "; ".join(sorted({f"{h['short']} {h['entry']}" for _, _, _, h in scr_s}))[:300] + ". Confirm on the official list before any action.")
    if scr_r: findings.append(f"{len(scr_r)} address(es) have community scam/hack reports (unverified leads, not evidence).")
    exch = [e for e in eps if e[1] == "exchange" and not e[5]]
    if exch: findings.append(f"Funds reached {len(exch)} attributed exchange/VASP endpoint(s): " + "; ".join(sorted({e[0] for e in exch if e[0]}))[:300] + ". A production order to the VASP can confirm account ownership.")
    hr = sorted({(r[2].get('kind'), r[2].get('name') or '') for r in risk})
    if hr: findings.append("High-risk counterparties in graph: " + "; ".join(f"{k}: {n}" for k, n in hr)[:400] + ".")
    SW = [n["swap"] for i, n in nodes.items() if n.get("kind") == "swap" and isinstance(n.get("swap"), dict)]
    if SW: findings.append(f"{len(SW)} Ethereum DEX swap(s) shown as readable steps (Section 3.1), e.g. " + "; ".join(str(x.get("text") or "")[:120] for x in SW[:3]) + ".")
    if B: findings.append(f"{len(B)} cross-chain bridge/swap hop(s) identified; {len(B) - len(heur)} linked deterministically by the bridge’s own indexer" + (f", {len(heur)} heuristic (lead only)" if heur else "") + " (Section 4).")
    if sugg: findings.append(f"{len(sugg)} address(es) carry ChainTrace-inferred (AI/model-suggested) exchange-deposit labels. These are intelligence leads only (Section 5).")
    findings += [f"ChainTrace risk note: {x}" for x in reasons[:6]]
    if findings: pdf.h2("Key findings (automatically generated, verify before reliance)"); pdf.bullets(findings, size=8.3)
    # ---------- victim loss / fund-flow summary (v14) ----------
    L = None
    if isinstance(p.get("loss"), dict) and (p["loss"].get("victims") or p["loss"].get("victim_txs")):
        import loss as LS
        try: L = await LS.compute(p, p["loss"])
        except Exception as ex: errs.append(f"victim-loss summary: {type(ex).__name__}: {str(ex)[:120]}")
        if L: loss_section(pdf, L)
    # ---------- production-order draft list (v24) ----------
    PO = None
    if p.get("prodorder") is not False:
        try:
            import prodorder
            PO = await prodorder.draft(p, p.get("prodorder") if isinstance(p.get("prodorder"), dict) else {})
            if PO["groups"]: prodorder_section(pdf, PO)
        except Exception as ex: errs.append(f"production-order list: {type(ex).__name__}: {str(ex)[:120]}")
    # ---------- per-address risk score (v26) ----------
    RK = None
    subj_ = (p.get("trace") or {}).get("root") or (p.get("case") or {}).get("query") or ""
    if p.get("risk") is not False and subj_ and not is_tx(subj_):
        try:
            import risk, sys
            ap = sys.modules.get("app") or sys.modules.get("__main__")
            if ap and hasattr(ap, "lookup"):
                RK = await asyncio.wait_for(risk.compute(subj_.split(":", 1)[-1] if subj_.startswith("tx:") else subj_, None, lambda a, c: ap.lookup(a, c), 2, 18), 24)
                risk_section(pdf, RK)
        except Exception as ex: errs.append(f"risk score: {type(ex).__name__}: {str(ex)[:120]}")
    # ---------- 2 graph ----------
    pdf.h1("2. Transaction graph")
    if png:
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(png)); w, h = im.size
            if max(w, h) > 3200:
                im.thumbnail((3200, 3200)); b = io.BytesIO(); im.save(b, "PNG", optimize=True); png2 = b.getvalue()
            else: png2 = png
            maxw, maxh = pdf.epw, pdf.h - pdf.get_y() - 40
            sc = min(maxw / w, maxh / h); iw, ih = w * sc, h * sc
            x = pdf.l_margin + (pdf.epw - iw) / 2; y = pdf.get_y()
            pdf.set_fill_color(7, 10, 18); pdf.rect(pdf.l_margin, y, pdf.epw, ih + 4, style="F")
            pdf.image(io.BytesIO(png2), x=x, y=y + 2, w=iw, h=ih); pdf.set_y(y + ih + 7)
        except Exception as ex: errs.append(f"graph image: {type(ex).__name__}"); pdf.para("(Graph image could not be embedded.)")
    else: pdf.para("(No graph image was supplied.)")
    pdf.para("The PNG is exported from the ChainTrace graph view. Nodes are addresses (icons show category), and arrows show the direction of value. "
             "Solid edges are on-chain transfers; dashed cyan edges are cross-chain bridge hops linked by a bridge indexer; dotted amber edges are heuristic bridge leads. "
             f"Image SHA-256: {png_sha or '–'}", size=7.6, color=GREY)
    # ---------- 3 trail ----------
    pdf.h1("3. Chronological transaction trail", landscape=True)
    rows = sorted(edges, key=lambda e: (e.get("time") or e.get("last") or e.get("first") or 0))
    pdf.para(f"{len(rows)} flow edge(s), oldest first. Each edge is a transfer between two addresses in one asset. Where ChainTrace aggregated repeated transfers between the same pair, "
             "the row shows the total, the count and the latest transaction hash. Hashes and addresses are given in full; the link column opens the public explorer record.", size=7.6, color=GREY)
    pdf.para("USD basis: D = daily close on the transaction date (UTC day; Coinbase Exchange USD candles). P = stablecoin at par ($1.00). "
             "T = valued at the trace-time price, not historical. – = no reliable price. Valuations are indicative only; obtain an expert valuation for charging or confiscation purposes.", size=7.2, color=GREY)
    with pdf.tbl((7, 35, 13, 47, 44, 44, 14, 23, 20, 20), size=6.8, lh=3.2) as t:
        r = t.row(); [r.cell(x) for x in ("#", "Time (UK / UTC)", "Chain", "Transaction hash", "From", "To", "Asset", "Amount", "USD", "Source")]
        for k, e in enumerate(rows, 1):
            r = t.row(); tm = e.get("time") or e.get("last")
            fl, fa, fc = who(e["source"]); tl, ta, tc = who(e["target"])
            v, basis = val(e)
            if e.get("xchain") and isinstance(e.get("bridge"), dict):
                b = e["bridge"]; sc, dc = (b.get("src") or {}).get("chain"), (b.get("dst") or {}).get("chain")
                ch = f"{code(sc)} → {code(dc)}"
                txt = f"src {wrap_hex((b.get('src') or {}).get('tx'), 32)}\ndst {wrap_hex((b.get('dst') or {}).get('tx'), 32)}"
                link = (b.get("src") or {}).get("tx_url") or tx_url(sc, (b.get("src") or {}).get("tx"))
                amt = f"{num((b.get('src') or {}).get('amount'))} {(b.get('src') or {}).get('unit') or ''}\n→ {num((b.get('dst') or {}).get('amount'))} {(b.get('dst') or {}).get('unit') or ''}"
                asset = "bridge"
            else:
                c = fc if fc else tc; h = e.get("tx") or (e["target"][3:] if is_tx(e["target"]) else e["source"][3:] if is_tx(e["source"]) else None)
                ch = code(c) if c else "?"; txt = wrap_hex(h, 33) + (f"\n(+{e['count'] - 1} more, first {t_utc(e['first'])[:10]})" if (e.get("count") or 1) > 1 and e.get("first") else "")
                link = tx_url(c, h); amt = num(e.get("amount")) + (f"\n×{e['count']}" if (e.get("count") or 1) > 1 else ""); asset = unit_of(e) or "?"
            r.cell(str(k)); r.cell(t_both(tm) if tm else "–")
            r.cell(ch); r.cell(txt, style=MONOS)
            swp = e.get("swap") if isinstance(e.get("swap"), dict) else None
            r.cell(((fl + "\n") if fl else "") + (wrap_hex(fa, 30) if not is_tx(e["source"]) else ("(DEX swap step, see 3.1)" if swp else "(transaction)")), style=MONOS)
            r.cell(((tl + "\n") if tl else "") + (wrap_hex(ta, 30) if not is_tx(e["target"]) else ("(DEX swap step, see 3.1)" if swp else "(transaction)")), style=MONOS)
            r.cell(asset + (f"\nswap: {swp.get('leg')}" if swp else "")); r.cell(amt); r.cell((usd(v) + f" {basis}") if v is not None else "–")
            r.cell(dom(link) if link else "–", link=link, style=FontFace(color=(0, 80, 170), size_pt=6.6))
    # ---------- 3.0 timeline (the browser's Timeline view: filters, roles, GBP) ----------
    TL = p.get("timeline") if isinstance(p.get("timeline"), dict) else None
    if TL and TL.get("include", True):
        try: await timeline_section(pdf, TL, A, p, val, who, case_labels, errs)
        except Exception as ex: errs.append(f"timeline section: {type(ex).__name__}: {str(ex)[:120]}")
    # ---------- 3.1 DEX swaps ----------
    if SW:
        pdf.h2(f"3.1 DEX swaps as readable steps ({len(SW)})")
        pdf.para("Each row is one Ethereum transaction in which the trader exchanged one asset for another on a decentralised exchange (DEX). ChainTrace decoded it from the "
                 "transaction receipt: the DEX's own Swap event logs (Uniswap V2/V3/V4, SushiSwap, PancakeSwap, Balancer V2, Curve) and the trader's ERC-20 transfers, ETH value and "
                 "internal ETH transfers. 'Decoded' means the pair and amounts come from event logs; anything marked 'inferred' was derived from transfers only and should be checked "
                 "on a block explorer. USD values are at trace-time prices (see Section 3 for historical valuations).", size=7.4, color=GREY)
        with pdf.tbl((33, 50, 44, 46, 46, 30, 20), size=6.6, lh=3.0) as t:
            r = t.row(); [r.cell(x) for x in ("Time (UK / UTC)", "Transaction hash / trader", "Readable step", "Sold", "Bought", "Venue / pools", "Basis")]
            for x in sorted(SW, key=lambda x: x.get("time") or 0):
                r = t.row(); r.cell(t_both(x["time"]) if x.get("time") else "–")
                r.cell(f"{wrap_hex(x.get('tx'), 33)}\ntrader {wrap_hex(x.get('trader'), 33)}", style=MONOS, link=tx_url("eth", x.get("tx")))
                r.cell(str(x.get("text") or ""))
                r.cell("\n".join(f"{num(y.get('amount'))} {y.get('symbol')}" + (f" ({usd(y.get('usd'))})" if y.get("usd") is not None else "") for y in x.get("sold") or []))
                r.cell("\n".join(f"{num(y.get('amount'))} {y.get('symbol')}" + (f" ({usd(y.get('usd'))})" if y.get("usd") is not None else "") for y in x.get("bought") or []))
                hops = "; ".join(f"{h.get('dex')}{(' ' + h['fee']) if h.get('fee') else ''} {str(h.get('pool') or '')[:10]}…" for h in (x.get("hops") or [])[:4])
                r.cell(f"{x.get('venue')}\ncalled: {(x.get('router') or {}).get('name') or str((x.get('router') or {}).get('address') or '')[:12]}\n{hops}"[:300])
                r.cell("Decoded (event logs)" if x.get("decoded") else "Partly inferred: " + "; ".join(x.get("inferred") or [x.get("method") or ""])[:160], style=DETF if x.get("decoded") else LEADF)
    # ---------- 4 bridges ----------
    pdf.h1("4. Cross-chain bridge and swap hops")
    if B:
        pdf.para("A deterministic match means the bridge's own indexer (message, order or VAA identifier) links the source transaction to the destination transaction, and ChainTrace "
                 "checked that the record contains the queried hash (THORChain/Maya: inbound tx + memo → outbound tx in Midgard; Chainflip: deposit tx → swap id → egress tx). "
                 "A heuristic match is inferred only from amounts and timing (bridges: same asset and recipient, within 5%; instant swappers such as ChangeNOW or FixedFloat: "
                 "a payout from a publicly labelled swapper wallet within 3 h at 85–102% of the input's USD value) and is a lead, not evidence.", size=8, color=GREY)
        for k, b in enumerate(B, 1):
            s_, d_ = b.get("src") or {}, b.get("dst") or {}
            pdf.h2(f"4.{k}  {b.get('bridge') or 'Bridge'}: {chain_name(s_.get('chain'))} → {chain_name(d_.get('chain'))}")
            kv(pdf, [("Method", "HEURISTIC – " + LEAD if b["heur"] else "DETERMINISTIC – bridge indexer link", LEADF if b["heur"] else DETF),
                     ("Confidence", f"{int(round((b.get('confidence') or 0) * 100))}% · status {b.get('status') or '–'} · provider {b.get('provider') or '–'}"),
                     ("Source tx", f"{s_.get('tx') or '–'}\n{s_.get('tx_url') or tx_url(s_.get('chain'), s_.get('tx')) or ''}", MONOS),
                     ("Source address", s_.get("address") or "–", MONOS),
                     ("Sent", f"{num(s_.get('amount'))} {s_.get('unit') or ''} · {t_uk(s_['time']) + ' / ' + t_utc(s_['time']) if s_.get('time') else '–'}"),
                     ("Destination tx", f"{d_.get('tx') or '–'}\n{d_.get('tx_url') or tx_url(d_.get('chain'), d_.get('tx')) or ''}", MONOS),
                     ("Destination address", d_.get("address") or "–", MONOS),
                     ("Received", f"{num(d_.get('amount'))} {d_.get('unit') or ''} · {t_uk(d_['time']) + ' / ' + t_utc(d_['time']) if d_.get('time') else '–'}"),
                     ("Value (indicative)", usd(b.get("usd"))),
                     ("Evidence / basis", str(b.get("evidence") or "–")[:600] + ("\nBridge explorer: " + b["ref"] if isinstance(b.get("ref"), str) and b["ref"].startswith("http") else "")),
                     ("Times", "As reported by the bridge indexer (may differ by seconds from block times in Section 3)."),
                     ] + ([("Notes", "; ".join(map(str, b.get("notes")))[:400])] if b.get("notes") else []), w=(38, None))
    else: pdf.para("No cross-chain bridge hops are recorded in this case.", size=8.5)
    if isinstance(p.get("approvals"), dict) and p["approvals"].get("address"):
        try: approvals_section(pdf, p["approvals"])
        except Exception as ex: errs.append(f"approvals section: {type(ex).__name__}")
    # ---------- 5 entities ----------
    # ---------- BTC change / peel-chain leads (v15) ----------
    PE = [e for e in edges if isinstance(e.get("peel"), dict) or isinstance(e.get("change"), dict)]
    if PE:
        import peel as PL
        pdf.h1("Change-address and peel-chain leads (Bitcoin)", landscape=True)
        pdf.box("Every row in this section is a HEURISTIC LEAD, not attribution. The ‘change’ output of a Bitcoin transaction is inferred from wallet-behaviour heuristics "
                "that wallets can defeat. Treat links through a likely change output as lines of enquiry and corroborate them (e.g. records from the receiving VASP). " + LEAD + ".", color=AMBER, title="Heuristic lead")
        chains_ = defaultdict(list)
        for e in PE: chains_[((e.get("peel") or {}).get("id")) or "–"].append(e)
        for pid, es in chains_.items():
            es.sort(key=lambda e: (e.get("time") or 0, (e.get("peel") or {}).get("step") or 0))
            pe = [x for x in edges if isinstance(x.get("peeled"), dict) and (x["peeled"].get("id") == pid)]
            isp = any((e.get("peel") or {}).get("is_peel") for e in es)
            pdf.h2(("Peel chain" if isp else "Likely change hops") + f" {pid if pid not in ('–', 'auto') else ''}: {len(es)} hop(s), {len(pe)} peeled payment(s) totalling {num(sum(x.get('amount') or 0 for x in pe))} BTC")
            with pdf.tbl((8, 34, 56, 50, 50, 26, pdf.epw - 224), size=6.2, lh=2.9) as t:
                r = t.row(); [r.cell(x) for x in ("#", "Time (UK / UTC)", "Transaction", "From", "Likely change (to)", "Amount", "Confidence and reasons (lead)")]
                for k, e in enumerate(es, 1):
                    c = e.get("change") or {}; cc, fa = cid(e["source"]); _, ta = cid(e["target"])
                    r = t.row(); r.cell(str((e.get("peel") or {}).get("step") or k)); r.cell(t_both(e.get("time")) if e.get("time") else "–")
                    r.cell(wrap_hex(e.get("tx") or "–", 32), style=MONOS, link=tx_url("btc", e.get("tx"))); r.cell(wrap_hex(fa, 26), style=MONOS); r.cell(wrap_hex(ta, 26), style=MONOS)
                    r.cell(f"{num(e.get('amount'))} BTC")
                    r.cell(f"{round((c.get('confidence') or 0) * 100)}% ({c.get('level') or '?'}) – " + "; ".join(c.get("reasons") or []) + (("; against: " + "; ".join(c.get("against"))) if c.get("against") else ""), style=LEADF)
            if pe:
                with pdf.tbl((40, 70, 60, 30, pdf.epw - 200), size=6.2, lh=2.9) as t:
                    r = t.row(); [r.cell(x) for x in ("Time (UK / UTC)", "Transaction", "Peeled payment to", "Amount", "Label")]
                    for x in sorted(pe, key=lambda x: x.get("time") or 0)[:80]:
                        n_ = nodes.get(x["target"]) or {}
                        r = t.row(); r.cell(t_both(x.get("time")) if x.get("time") else "–"); r.cell(wrap_hex(x.get("tx") or "–", 32), style=MONOS, link=tx_url("btc", x.get("tx")))
                        r.cell(wrap_hex(cid(x["target"])[1], 34), style=MONOS); r.cell(f"{num(x.get('amount'))} BTC"); r.cell(n_.get("name") or "–")
        pdf.h2("Method"); pdf.para(PL.METHOD_NOTE, size=7.6)
    pdf.h1("5. Entities and attributions", landscape=True)
    pdf.para("Attributions come from the open label datasets listed in Section 7, the explorer's public tags, bridge vault lists, and labels the investigator added to the case. "
             "A dataset label is a third-party assertion. Confirm it with the VASP or another primary source before relying on it in evidence.", size=7.6, color=GREY)
    if ents:
        with pdf.tbl((52, 52, 26, 64, 46, 28), size=6.9, lh=3.3) as t:
            r = t.row(); [r.cell(x) for x in ("Address (chain)", "Label", "Category", "Source dataset", "Licence", "Confidence")]
            for _, i, n, ul in ents:
                c = A["chain_of"](i); r = t.row()
                r.cell(f"{chain_name(c)}\n{wrap_hex(cid(i)[1], 30)}", style=MONOS)
                srcs = [s for s in (n.get("sources") or []) if isinstance(s, dict)][:6]
                if ul and isinstance(ul, dict):
                    r.cell(f"{ul.get('name')}\n(investigator label)" + (f"\ndataset: {n.get('name')}" if n.get("name") and n.get("name") != ul.get("name") else ""), style=BOLD)
                    r.cell(ul.get("kind") or n.get("kind") or "–")
                    r.cell("\n".join(["Investigator (case label)"] + [f"{s.get('source')}: {str(s.get('name') or '')[:40]}" for s in srcs]))
                    r.cell("\n".join(["–"] + [str(s.get("licence") or "–")[:40] for s in srcs])); r.cell("\n".join(["–"] + [f"{s.get('confidence', '–')}" for s in srcs]))
                elif n.get("suggested"):
                    sg = n["suggested"]
                    r.cell(f"{sg.get('label') or n.get('name')}\n{LEAD}", style=LEADF); r.cell("exchange-deposit (suggested)")
                    ev = sg.get("evidence") or {}
                    evs = ", ".join(f"{k}={v}" for k, v in list(ev.items())[:5]) if isinstance(ev, dict) else str(ev)[:120]
                    r.cell(f"ChainTrace deposit-address inference ({sg.get('method') or 'model'})\n{evs}"[:300]); r.cell("own work (inferred, behavioural model)")
                    r.cell(f"{int((sg.get('confidence') or 0) * 100)}% (model)", style=LEADF)
                else:
                    r.cell(n.get("name") or "–", style=BOLD); r.cell(n.get("kind") or "–", style=FontFace(emphasis="B", color=RED) if labels.RISK.get(n.get("kind") or "", 0) >= 35 else None)
                    r.cell("\n".join(f"{s.get('source')}: {str(s.get('name') or '')[:44]}" for s in srcs) or "–")
                    r.cell("\n".join(str(s.get("licence") or "–")[:44] for s in srcs) or "–"); r.cell("\n".join(f"{s.get('confidence', '–')}" for s in srcs) or (str(n.get("confidence")) if n.get("confidence") else "–"))
    else: pdf.para("No labelled entities in this graph.", size=8.5)
    if heur or sugg: pdf.box(f"{len(sugg)} inferred deposit label(s) and {len(heur)} heuristic bridge match(es) are marked “{LEAD}”.", title="Intelligence leads")
    # ---------- 6 notes ----------
    cn = case.get("notes") or {}
    jr = [e for e in (case.get("journal") or []) if isinstance(e, dict) and e.get("text")]
    if (cn.get("case") or cn.get("nodes") or cn.get("edges") or jr):
        pdf.h1("6. Case notes")
        if cn.get("case"): pdf.h2("Case summary note"); pdf.para(str(cn["case"])[:6000], size=8.6)
        if jr:
            import auditlog
            pdf.h2(f"Notes journal ({sum(not e.get('deleted') for e in jr)} current, {sum(bool(e.get('deleted')) for e in jr)} deleted)")
            pdf.para("Timestamped, attributed notes in the order written. Edited notes show the current text; earlier versions are listed underneath. "
                     "Deleted notes are kept and marked. Every add / edit / delete is also recorded in the hash-chained audit log (Appendix A.6).", size=7.4, color=GREY)
            with pdf.tbl((40, 26, 44, pdf.epw - 110), size=7.0) as t:
                r = t.row(); [r.cell(x) for x in ("Written (UK / UTC)", "By", "On", "Note")]
                for e in sorted(jr, key=lambda x: x.get("t") or 0)[:400]:
                    on = "Case" if e.get("kind") == "case" else wrap_hex(cid(str(e.get("target")))[1] if e.get("kind") == "nodes" else str(e.get("target")), 30)
                    txt = str(e.get("text"))[:1800]
                    if e.get("tags"): txt += "\n[tags: " + ", ".join(map(str, e["tags"]))[:200] + "]"
                    if e.get("deleted"): txt = "[DELETED " + auditlog.t_both((e["deleted"] or {}).get("t")) + " by " + str((e["deleted"] or {}).get("author")) + "] " + txt
                    for rv in (e.get("rev") or [])[-5:]:
                        if isinstance(rv, dict): txt += "\n  earlier version (" + auditlog.t_both(rv.get("t")) + ", " + str(rv.get("author")) + "): " + str(rv.get("text"))[:600]
                    r = t.row(); r.cell(auditlog.t_both(e.get("t"))); r.cell(str(e.get("author") or "")[:60]); r.cell(on, style=None if e.get("kind") == "case" else MONOS); r.cell(txt)
        elif cn.get("nodes"):
            pdf.h2("Address notes")
            with pdf.tbl((70, pdf.epw - 70), size=7.4) as t:
                r = t.row(); r.cell("Address"); r.cell("Note")
                for i, v in list(cn["nodes"].items())[:200]: r = t.row(); r.cell(wrap_hex(cid(i)[1], 40), style=MONOS); r.cell(str(v)[:1500])
        if cn.get("edges") and not jr:
            pdf.h2("Flow notes")
            with pdf.tbl((70, pdf.epw - 70), size=7.4) as t:
                r = t.row(); r.cell("Flow"); r.cell("Note")
                for i, v in list(cn["edges"].items())[:200]: r = t.row(); r.cell(wrap_hex(i, 40), style=MONOS); r.cell(str(v)[:1500])
    # ---------- 7 methodology ----------
    pdf.h1(("7" if (cn.get("case") or cn.get("nodes") or cn.get("edges") or jr) else "6") + ". Methodology and limitations")
    pdf.h2("Data sources")
    pdf.bullets([
        "All transaction data comes from public blockchain records, retrieved through third-party APIs. ChainTrace does not run its own nodes, so results depend on those services being available and accurate.",
        "Bitcoin: mempool.space REST API (address and transaction history, inputs and outputs, block times), with Blockstream (blockstream.info, same Esplora API) as a fallback.",
        "Ethereum: Blockscout public API (eth.blockscout.com) for transfers, token transfers and public tags. Public JSON-RPC endpoints (e.g. publicnode, drpc, Cloudflare) for balances. Ethplorer as a fallback.",
        "TRON: TronGrid (api.trongrid.io) for account info, native TRX TransferContract history and TRC-20 transfers (notably USDT-TRC20), with TronStack as a fallback. Addresses validated as base58check (T…) or hex 41….",
        "Litecoin, Dogecoin and Bitcoin Cash: public Blockbook indexers (Zelcore / Atomic Wallet), with litecoinspace.org (Esplora), BlockCypher and the Blockchain.com Haskoin store as fallbacks. Bitcoin Cash addresses are shown in CashAddr form.",
        "XRP Ledger: public rippled JSON-RPC (xrplcluster.com, s1/s2.ripple.com) account_info and account_tx. Payments include destination tags (used by VASPs) and issued currencies with issuer.",
        "Solana: the public Solana JSON-RPC (getSignaturesForAddress / getTransaction), parsing native SOL and SPL token balance changes.",
        "Cross-chain: bridge indexers, all public and keyless: Wormholescan, deBridge DLN stats API, Mayan explorer API, Across API, THORChain/Maya Midgard, LayerZero Scan and Relay. THORChain/Maya inbound vault lists come from THORNode/MayaNode. EVM L2 public RPCs (Arbitrum, Optimism, Base, Polygon) are used for heuristic matching.",
        "Attribution datasets: OFAC SDN digital-currency addresses, GraphSense TagPacks, dawsbot/eth-labels, etherscan-labels, Forta labelled datasets, openlabels and Solana label aggregates, plus a ChainTrace curated seed list and allowlist. Each label records its dataset, licence and confidence (Section 5 and Appendix A).",
        "Sanctions screening: digital-currency addresses from the US Treasury OFAC SDN list (official Advanced XML: entry name, programmes, designation date) and the UK Sanctions List (FCDO CSV; wallets parsed from the free-text field and kept only if they pass the chain checksum). A match is an exact-string match on the published address. "
        + "; ".join(f"{x.get('short')} as of {x.get('as_of')}" for x in screen.S["lists"].values()) + ".",
        "Community reports: scam / hack / phishing labels from public datasets (GraphSense, Forta, dawsbot, etherscan-labels, ScamSniffer) and, where an API key is configured, Chainabuse. These are unverified leads.",
        "Prices: CoinGecko (with Coinbase as fallback) for trace-time valuation, and Coinbase Exchange daily candles for historical USD in this report. Stablecoins are valued at par.",
    ], size=7.8)
    pdf.h2("How flows are derived")
    pdf.bullets([
        "Account chains (Ethereum, Solana, TRON, XRP Ledger): each edge is a native or token transfer from one address to another, with the transaction hash, time, asset and amount as decoded from the chain. On XRP, destination tags are recorded as edge metadata when present.",
        "Bitcoin (UTXO): Bitcoin does not record which input paid which output. When the subject spends, ChainTrace draws edges from the subject to every output. When the subject receives, each input address is drawn as a sender. Per-edge amounts are therefore an attribution model, not a ledger fact. ChainTrace also applies the common-input-ownership heuristic (addresses co-spending in one transaction are probably controlled by the same entity), which can be wrong, e.g. for CoinJoin and PayJoin transactions.",
        "Aggregation: repeated transfers between the same pair of addresses in the same asset are merged into one edge (count, first/last time). The trail table gives the latest hash, and the full set can be listed from the explorer.",
        "AutoTrace follows the largest outflows hop by hop (top-K per address, minimum USD value) until it reaches labelled endpoints, dead ends or its limits. It filters noise (dust, spam tokens, approvals). Endpoint “flow in” is an upper bound, because tracing does not apply FIFO/LIFO or proportional taint allocation.",
        "Bridge hops: deterministic matches come from the bridge's own indexer. Heuristic matches (ETH mainnet ERC-20 → Arbitrum, Optimism, Base or Polygon only) use asset, amount within 5%, a 3-hour window and the same recipient. Confidence is capped at 60%.",
        "Cross-chain swaps: THORChain/Maya (Midgard) and Chainflip (chainflip-swap.chainflip.io) link input and output deterministically. Instant custodial swappers (ChangeNOW, FixedFloat, Changelly, eXch) pay out from pooled hot wallets, so ChainTrace only lists heuristic leads: payouts from swapper wallets labelled in public datasets (source cited per wallet) within 3 hours whose USD value (hourly price) is 85–102% of the input. Confidence is capped at 60% and falls with the number of candidates; confirm with the service.",
        "Inferred exchange-deposit labels: a transparent behavioural model (several unrelated senders, sweeps of near-full balances to one exchange hot wallet, gas top-ups from the exchange). It outputs a confidence score and never raises risk above exchange level. These are intelligence leads only.",
        "The risk score is ChainTrace's exposure heuristic based on the categories of nearby counterparties. It is not a legal or regulatory finding.",
    ], size=7.8)
    pdf.h2("Known gaps and limitations")
    pdf.bullets([
        "DEX swaps (Ethereum): decoded from public receipt logs for Uniswap V2/V3/V4, SushiSwap, PancakeSwap, Balancer V2 and Curve, with aggregator routers (1inch, 0x, CoW, ParaSwap, Uniswap Universal Router) named from the called contract. Uniswap V4 pool tokens are not resolved and other DEXes are inferred from transfers only. Swaps are decoded for the most recent likely-swap transactions of each looked-up address, not every historical swap.",
        "Bitcoin change detection and peel chains: heuristic (address type, round payment, fresh vs reused address, unnecessary input, optimal change, known service, peel pattern). They are leads, never attribution, and are drawn as dotted amber edges.",
        "Coverage: Bitcoin, Ethereum, Solana, TRON and the XRP Ledger are traced natively. EVM L2s and other chains appear as bridge destinations for context. Privacy coins, Lightning, custodial (off-chain) transfers inside exchanges, and OTC desks are not visible.",
        "Labels can be incomplete, out of date or wrong. The absence of a label does not mean an address is unattributed in commercial datasets. Historical rotated THORChain vaults may be unlabelled.",
        "Bridges not covered: Circle CCTP direct, native L2 canonical bridges, and other bridges without a free public indexer. The Relay public API is rate-limited. deBridge and Across cannot be looked up from the destination transaction.",
        "APIs can rate-limit, time out or return partial pages. ChainTrace caps queries per request, so graphs may be partial; see the errors noted in Appendix A.",
        "USD values are indicative. Times are block times from the chain, shown in UK local time (Europe/London, BST/GMT) and UTC.",
        "All findings should be reproduced independently (e.g. on a second explorer) and attributions confirmed with the relevant VASP before evidential use.",
    ], size=7.8)
    # ---------- appendix A ----------
    pdf.h1("Appendix A. Data sources and queries", landscape=True)
    log = [x for x in (p.get("log") or []) if isinstance(x, dict) and x.get("url")][-400:]
    pdf.h2(f"A.1 ChainTrace queries made while building this case ({len(log)})")
    if log:
        with pdf.tbl((58, pdf.epw - 58), size=6.6, lh=3.0) as t:
            r = t.row(); r.cell("Query time (UK / UTC)"); r.cell("ChainTrace API request")
            for x in log:
                ts = (x.get("t") or 0) / 1000; r = t.row(); r.cell(t_line(ts)); r.cell(redact(str(x["url"]))[:400], style=MONOS)
    else: pdf.para("No query log was recorded for this case. Cases saved before v0.8 do not include one.", size=8)
    ids = [i for i in nodes] + list(A["txs"])
    up = cache_sources(ids)
    pdf.h2(f"A.2 Upstream API requests on record for these addresses and transactions ({len(up)})")
    pdf.para("These come from ChainTrace's server-side HTTP cache, and the time shown is when the data was last fetched. On hosted deployments the cache is temporary, so this list may be incomplete.", size=7.3, color=GREY)
    if up:
        with pdf.tbl((58, pdf.epw - 58), size=6.4, lh=2.9) as t:
            r = t.row(); r.cell("Retrieved (UK / UTC)"); r.cell("URL / RPC call")
            for ts, d in up: r = t.row(); r.cell(t_line(ts)); r.cell(d[:420], style=MONOS)
    pdf.h2("A.3 Public explorer records (for independent verification)")
    ex = []
    for i in nodes:
        if is_tx(i): continue
        c = A["chain_of"](i); u = addr_url(c, cid(i)[1])
        if u: ex.append(("address", u))
    for e in edges:
        for c, h in ((A["chain_of"](e["source"]) or A["chain_of"](e["target"]), e.get("tx")),):
            if h and not e.get("xchain"): u = tx_url(c, h); ex.append(("tx", u)) if u else None
    for b in B:
        for s_ in (b.get("src") or {}, b.get("dst") or {}):
            u = s_.get("tx_url") or tx_url(s_.get("chain"), s_.get("tx"))
            if u: ex.append(("tx (bridge)", u))
        if isinstance(b.get("ref"), str) and b["ref"].startswith("http"): ex.append(("bridge explorer", b["ref"]))
    ex = list(dict.fromkeys(ex))
    with pdf.tbl((26, pdf.epw - 26), size=6.4, lh=2.9) as t:
        r = t.row(); r.cell("Type"); r.cell("URL")
        for k, u in ex[:600]: r = t.row(); r.cell(k); r.cell(u, style=MONOS, link=u)
    pdf.h2("A.4 Label datasets")
    try:
        import update_labels
        used = {s.get("source") for n in nodes.values() for s in (n.get("sources") or []) if isinstance(s, dict)}
        with pdf.tbl((30, 90, pdf.epw - 30 - 90 - 50, 50), size=6.6, lh=3.0) as t:
            r = t.row(); [r.cell(x) for x in ("Dataset", "Description", "URL", "Licence")]
            for k, (d, u, l, _, _) in update_labels.SOURCES.items():
                r = t.row(); r.cell(k + (" (used)" if k in used else ""), style=BOLD if k in used else None); r.cell(d); r.cell(u, style=MONOS, link=u if u.startswith("http") else None); r.cell(l)
    except Exception as ex2: errs.append(f"label dataset list: {type(ex2).__name__}")
    if errs: pdf.h2("A.5 Report generation notes"); pdf.bullets(errs, size=7.6)
    au = [e for e in (case.get("audit") or []) if isinstance(e, dict)]
    if au:
        import auditlog
        v = auditlog.verify(au); anc = [a for a in (case.get("anchors") or []) if isinstance(a, dict)]
        pdf.h2(f"A.6 Case audit log ({len(au)} entries)")
        rc = []
        for a in anc[-5:]:
            ok_sig = auditlog.check_receipt(a); ok_m = ok_sig and 0 < int(a.get("seq") or 0) <= len(au) and au[int(a["seq"]) - 1].get("h") == a.get("head")
            rc.append(f"entry {a.get('seq')} anchored {t_uk(a.get('t') or 0)}: " + ("receipt valid and matches this log" if ok_m else "receipt signature valid but does NOT match this log" if ok_sig else "receipt could not be verified by this server"))
        kv(pdf, [("Hash chain", ("Intact: all " + str(v["n"]) + " entries verified") if v["ok"] else f"BROKEN at entry {v.get('at')} ({v.get('why')})"),
                 ("Head SHA-256", v.get("head") or "–", MONO), ("Anchor receipts", "; ".join(rc) if rc else "none (the log was not anchored with the server)")])
        pdf.para("Append-only record kept with the case in the investigator's browser. Each entry's SHA-256 covers the previous entry's hash, so any edit or deletion "
                 "breaks the chain from that point. Anchor receipts are HMAC signatures from the ChainTrace server over a head hash and time, which also makes a rewrite of the "
                 "whole chain detectable. Formula: sha256(JSON [seq, time_ms, actor, action, target, detail, prev]).", size=7.0, color=GREY)
        with pdf.tbl((9, 46, 24, 30, 46, pdf.epw - 9 - 46 - 24 - 30 - 46 - 30, 30), size=6.4, lh=2.9) as t:
            r = t.row(); [r.cell(x) for x in ("#", "Time (UK / UTC)", "By", "Action", "Target", "Detail", "SHA-256")]
            for e in au[-600:]:
                r = t.row(); r.cell(str(e.get("seq"))); r.cell(auditlog.t_both(e.get("t"))); r.cell(str(e.get("actor") or "")[:40]); r.cell(str(e.get("action") or ""))
                r.cell(wrap_hex(str(e.get("target") or ""), 34), style=MONOS); r.cell(auditlog.detail_txt(e.get("detail"))[:400]); r.cell(str(e.get("h") or "")[:16] + "…", style=MONOS)
    # ---------- appendix B ----------
    pdf.h1("Appendix B. Integrity and reproducibility")
    kv(pdf, [("Case data SHA-256", data_sha, MONO), ("Case data size", f"{len(data_bytes):,} bytes (canonical JSON, UTF-8)"),
             ("Embedded attachment", "case_data.json (the exact bytes hashed above)"), ("Graph image SHA-256", png_sha or "–", MONO),
             ("Generated", f"{t_uk(gen)}  /  {t_utc(gen)}"), ("Software", f"ChainTrace v{VERSION}, commit {COMMIT} (fpdf2 {__import__('fpdf').__version__})"),
             ("Trace parameters", json.dumps(trace.get("params") or params or {}, sort_keys=True)[:500], MONOS)], w=(42, None))
    pdf.para("To verify: open the PDF's attachments panel (or use a tool such as pdfdetach), save case_data.json, then run “sha256sum case_data.json”. The result should equal the value above. "
             "Changing any address, amount, label or note in the case data gives a different hash. The SHA-256 of the PDF file itself is reported separately when the report is generated, "
             "because a file cannot contain its own hash.", size=8.2)
    # ---------- appendix C: VASP production-order schedule ----------
    if V:
        pdf.h1("Appendix C. Exchange / VASP schedule (for records requests)", landscape=True)
        pdf.para("Every address in the graph attributed to an exchange or other cryptoasset service provider (VASP), grouped by firm, with destination tags, memos, the flows "
                 "visible in this graph, transaction hashes and first/last seen times. Labels were re-checked against ChainTrace's label datasets when this report was generated. "
                 "This is draft material for the officer: it is not a production order and has no legal effect. " + LEAD + ".", size=7.6, color=GREY)
        for v in V:
            pdf.h2(f"{v['entity']}  ·  {len(v['addresses'])} address(es)" + ("  ·  INFERRED LEAD ONLY" if v["lead_only"] else ""))
            with pdf.tbl((12, 62, 26, 22, 50, 50, 47), size=6.6, lh=3.0) as t:
                r = t.row(); [r.cell(x) for x in ("Chain", "Address", "Dest. tag(s) / memo(s)", "Txs", "Traced amounts", "First / last seen (UK, UTC)", "Role / basis")]
                for a_ in v["addresses"]:
                    r = t.row(); r.cell(code(a_["chain"])); r.cell(a_["address"], style=MONOS)
                    r.cell(("tags " + ", ".join(a_["dtags"]) if a_["dtags"] else "–") + (("\nmemo " + ", ".join(a_["memos"])) if a_["memos"] else ""))
                    r.cell(f"in {a_['n_in']}\nout {a_['n_out']}")
                    r.cell(f"in: {evidence.amounts(a_['in'])}\nout: {evidence.amounts(a_['out'])}")
                    r.cell(f"{t_line(a_['first'])}\n{t_line(a_['last'])}" if a_["first"] else "–")
                    r.cell(a_["role"] + ("\nSANCTIONS: " + "; ".join(a_["sanctioned"]) if a_["sanctioned"] else "") + ("\n" + LEAD if a_["lead"] else ""), style=LEADF if a_["lead"] else None)
            txs = [(a_, t_) for a_ in v["addresses"] for t_ in a_["txs"]][:60]
            if txs:
                with pdf.tbl((12, 84, 22, 36, 52, 63), size=6.3, lh=2.9) as t:
                    r = t.row(); [r.cell(x) for x in ("Chain", "Transaction hash", "Direction", "Amount", "Time (UK / UTC)", "Counterparty")]
                    for a_, t_ in txs:
                        r = t.row(); r.cell(code(a_["chain"])); r.cell(t_["tx"], style=MONOS, link=t_.get("url")); r.cell("into firm" if t_["dir"] == "in" else "out of firm")
                        r.cell(f"{num(t_['amount'])} {t_['unit']}" + (f" ×{t_['count']}" if t_["count"] > 1 else "") + (f"\ntag {t_['dtag']}" if t_.get("dtag") is not None else ""))
                        r.cell(t_line(t_["time"]) if t_["time"] else "–"); r.cell(t_["cp"] or "–", style=MONOS)
        pdf.para("What to request (adapt to what is necessary and proportionate): " + "; ".join(f"{t_}" for t_, _ in evidence.REQUEST_ITEMS) + ". "
                 "UK-registered cryptoasset firms can be checked on the FCA register. Firms outside the UK may need mutual legal assistance.", size=7.6)
    pdf.embed_file(bytes=data_bytes, basename="case_data.json", desc="ChainTrace canonical case data (hashed on the cover)", modification_date=datetime.fromtimestamp(gen, timezone.utc))
    out = bytes(pdf.output())
    return out, {"case_sha256": data_sha, "png_sha256": png_sha, "pdf_sha256": hashlib.sha256(out).hexdigest(), "pages": pdf.page_no(), "notes": errs, "loss": L, "prodorder": PO, "risk": RK}
