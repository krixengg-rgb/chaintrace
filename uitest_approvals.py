"""v38 item 4: NFT and token approval / drainer tracing (approvals.py, /api/approvals, AutoTrace 'approvals' field, PDF approvals section,
toolbar 'Approvals' + ?approvals=<address>&chain=). Real mainnet data only.
Documented example: victim 0x40055A8B7aC86ad8d56A5e7bab79984DB581dA4b, 21 Jul 2025, ~$1.23M in two Uniswap V3 position NFTs (#1038161, #1037091).
  sources: CoinTab 'DeFi Trader Loses $1.2M to Phishing Attack on Fake Uniswap Site' (22 Jul 2025, citing Scam Sniffer)
           https://cointab.com/trader-loses-1-2m-to-phishing-attack/
           Publish0x '1.23M Stolen (Vanilla Drainer)' (24 Jul 2025) https://www.publish0x.com/charangobailable/123m-stolen-vanilla-drainer-xgndpkk
  approval tx 0x0109234b... (multicall containing setApprovalForAll, operator 0x000002bd...0000), drain tx 0xf81db530... by drainer contract 0x00000931...0000.
Screenshots screenshot_v38_approvals_{desktop,phone}*.png. Password from env LP (never printed). Usage: LP=... python3 uitest_approvals.py (CT_URL, SHOT_TAG=_live, SHOTS=0)"""
import asyncio, json, os, sys, subprocess, tempfile, time
import httpx
from playwright.async_api import async_playwright
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H)
U = os.environ.get("CT_URL", "http://localhost:8090").rstrip("/"); AUTH = {"username": os.environ.get("LU", "krixen"), "password": os.environ["LP"]}
SHOTS = os.environ.get("SHOTS", "1") != "0"; TAG = os.environ.get("SHOT_TAG", ""); SHOT = lambda n: os.path.join(H, f"screenshot_v38_approvals_{n}{TAG}.png")
V = "0x40055A8B7aC86ad8d56A5e7bab79984DB581dA4b"
DRAINER = "0x0000093161e379aebcf40e7acfd387edb3000000"
ATTACKER = "0x3dc4b980fef45ab22f8a55b025ae9d19001d97b3"
OPERATOR = "0x000002bdd8102702350afed10dc918aa6d300000"
APPR_TX = "0x0109234b59ed2a905c36ced841aee4309200530c7cb5b65e2679e4e1ecb35fbd"
DRAIN_TX = "0xf81db5307fd1d71fce993f1d1c42f04b6240868c8fc06f1abdd58c648aa873ba"
ok, bad = [], []
def check(name, cond, info=""):
    (ok if cond else bad).append(name); print(("PASS " if cond else "FAIL ") + name, str(info)[:260], flush=True)
def pdftext(b):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(b); f.flush(); return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout

def sources():
    d = json.load(open(os.path.join(H, "data", "drainers.json")))
    rows = d.get("entries", []) + d.get("cases", [])
    check("drainer file: every curated drainer address and documented case cites an http source URL", rows and all(str(r.get("url", "")).startswith("http") and r.get("src") for r in rows), len(rows))
    check("drainer file: documented drainer contract + attacker wallet of the Vanilla Drainer case present",
          {e["a"].lower() for e in d["entries"]} >= {DRAINER, ATTACKER})

def get_api(cl):
    for i in range(3):   # public log sources rate-limit bursts: retry while the result says it is incomplete
        r = cl.get(U + "/api/approvals", params={"q": V, "chain": "eth"})
        j = r.json() if r.status_code == 200 else {}
        if r.status_code == 200 and not j.get("incomplete"): return r.status_code, j
        time.sleep(8)
    return r.status_code, j

def api():
    cl = httpx.Client(auth=(AUTH["username"], AUTH["password"]), timeout=240)
    st, j = get_api(cl)
    k = j.get("counts") or {}
    check("api: /api/approvals for the documented victim -> 200, complete", st == 200 and not j.get("incomplete"), (st, j.get("notes")))
    kinds = {}
    for a in j.get("approvals") or []: kinds[a["kind"]] = kinds.get(a["kind"], 0) + 1
    check("api: approvals listed incl. ApprovalForAll and Permit2 Permit", kinds.get("ApprovalForAll", 0) >= 1 and kinds.get("Permit2 Permit", 0) >= 1, kinds)
    afa = [a for a in j.get("approvals") or [] if a["kind"] == "ApprovalForAll" and (a.get("tx") or "").lower() == APPR_TX]
    check("api: ApprovalForAll in the documented approval tx 0x0109234b... to operator 0x000002bd...0000", afa and (afa[0].get("spender") or "").lower() == OPERATOR, len(afa))
    dd = [d for d in j.get("drains") or [] if d.get("category") == "documented_drainer"]
    ids = sorted(str(d.get("token_id")) for d in dd)
    check("api: two NFT drains (UNI-V3-POS #1038161, #1037091) to the documented drainer contract, flagged documented_drainer",
          len(dd) == 2 and ids == ["1037091", "1038161"] and all((d.get("to") or "").lower() == DRAINER and (d.get("tx") or "").lower() == DRAIN_TX for d in dd), ids)
    check("api: NFT drains sent by the drainer contract (not the owner) using the ApprovalForAll 12 s earlier",
          bool(dd) and all((d.get("tx_sender") or "").lower() == DRAINER and (d.get("approval") or {}).get("kind") == "ApprovalForAll"
                     and ((d.get("approval") or {}).get("tx") or "").lower() == APPR_TX and d.get("approval_delay_s") == 12 for d in dd),
          [(d.get("approval") or {}).get("kind") for d in dd] + [d.get("approval_delay_s") for d in dd])
    check("api: drainer flag cites a source URL", bool(dd) and all(any(str(f.get("url", "")).startswith("http") for f in d.get("drainer_flags") or []) for d in dd))
    dc = j.get("documented_cases") or []
    check("api: documented public report about the victim shown with source URL", bool(dc) and str(dc[0].get("url", "")).startswith("http") and "CoinTab" in (dc[0].get("src") or ""), [c.get("url") for c in dc])
    cats = k.get("drain_categories") or {}
    zero_main = [d for d in j.get("drains") or [] if d.get("category") == "third_party" and d.get("standard") == "ERC-20" and d.get("amount_raw") is not None and int(d["amount_raw"]) == 0]
    check("api: zero-value ERC-20 transfers sent by others (address poisoning) kept in the spam category, not as third-party drains", not zero_main, (cats, len(zero_main)))
    order = [d.get("category") for d in j.get("drains") or []]
    check("api: documented-drainer drains listed first", order[:2] == ["documented_drainer", "documented_drainer"], order[:4])
    sp = [s for s in j.get("fee_splits") or [] if s.get("unit") == "ETH" and (s.get("from") or "").lower() == DRAINER]
    parts = {p["address"].lower(): p for p in (sp[0]["parts"] if sp else [])}
    pa_, pb_ = parts.get(ATTACKER), parts.get("0x5371a49380c5f84efa95dae434809dc57cd9b15e")
    check("api: ETH outgoing split from the drainer contract: 301.31921 ETH (84.8%) to the documented attacker wallet, 54 ETH (15.2%) to 0x5371a493...",
          bool(pa_ and pb_) and abs(pa_["amount"] - 301.31921) < 1e-6 and abs(pb_["amount"] - 54.0) < 1e-9 and abs(pa_["share"] - 0.8478) < 0.002
          and any(str(f.get("url", "")).startswith("http") for f in pa_.get("drainer_flags") or []), [(p["address"][:10], p["amount"], p["share"]) for p in (sp[0]["parts"][:3] if sp else [])])
    check("api: documented-drainer split listed first", (j.get("fee_splits") or [{}])[0].get("documented_drainer_recipient") is True)
    check("api: lead-not-evidence caveat", "not evidence" in (j.get("lead") or ""))
    g = j.get("graph") or {}
    check("api: graph fragment has drain edges for the two NFTs and approval edges",
          sum(1 for e in g.get("edges", []) if e.get("drain") and (e.get("drain_info") or {}).get("drainer")) == 2 and any(e.get("approval") for e in g.get("edges", [])))
    check("api: non-EVM query -> 400", cl.get(U + "/api/approvals", params={"q": "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"}).status_code == 400)
    try:
        r = cl.post(U + "/api/autotrace", params={"q": V, "direction": "forward", "max_hops": 1, "min_usd": 1000, "topk": 3, "max_secs": 45}).json(); job = r["job"]
        for _ in range(80):
            time.sleep(3); t = cl.get(U + f"/api/trace/{job}").json()
            if t["status"] not in ("queued", "running"): break
        ap = t.get("approvals") or {}
        dnodes = [n for n in t.get("nodes", []) if str(n.get("id", "")).lower() == DRAINER]
        dedges = [e for e in t.get("edges", []) if e.get("drain") and (e.get("drain_info") or {}).get("drainer")]
        check("api: AutoTrace result carries the approvals analysis; documented-drainer drain edges drawn on the graph",
              bool(ap.get("address")) and len(dedges) == 2 and bool(dnodes), (t.get("status"), len(dedges), t.get("errors")))
    except Exception as e: check("api: AutoTrace result carries the approvals analysis", False, e)
async def pdf_check():
    try:
        import report
        cl = httpx.Client(auth=(AUTH["username"], AUTH["password"]), timeout=240)
        st, j = get_api(cl)
        ap_pdf = {kk: vv for kk, vv in j.items() if kk != "graph"}
        p = {"meta": {"ref": "UITEST/APPROVALS", "investigator": "Tester"}, "case": {"name": "approvals", "query": V}, "nodes": [{"id": V.lower(), "chain": "eth"}],
             "edges": [], "approvals": ap_pdf}
        pdf, info = await report.build(p); t = " ".join(pdftext(pdf).split())
        check("pdf: approvals / drainer tracing section present with the NFT drains, ApprovalForAll and drainer source",
              pdf[:5] == b"%PDF-" and "NFT and token approvals / drainer tracing" in t and "1038161" in t and "ApprovalForAll" in t and "Vanilla Drainer" in t and "publish0x.com" in t)
    except Exception as e: check("pdf: approvals / drainer tracing section", False, repr(e))

async def ui(b, w, h, tag):
    ctx = await b.new_context(viewport={"width": w, "height": h}, is_mobile=tag == "phone", has_touch=tag == "phone", http_credentials=AUTH)
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto(U + f"/?approvals={V}&chain=eth")
    try: await pg.wait_for_function("window.CT_LAST_APPROVALS && !window.CT_LAST_APPROVALS.incomplete", timeout=240000)
    except Exception: pass
    await pg.wait_for_timeout(600)
    txt = await pg.evaluate("document.getElementById('apm')?.innerText||''")
    check(f"{tag}: Approvals button + deep link open the panel with results", await pg.query_selector("#approvalsbtn") is not None and await pg.evaluate("document.getElementById('apm')?.classList.contains('on')") and "Assets moved out" in txt)
    check(f"{tag}: documented NFT drains to the Vanilla Drainer contract shown with source link", "1038161" in txt and "1037091" in txt and "Vanilla Drainer: malicious drainer contract" in txt and "ApprovalForAll" in txt)
    check(f"{tag}: documented public report box with source", "Documented public report" in txt and "CoinTab" in txt)
    check(f"{tag}: ETH split to the documented attacker wallet shown", "Vanilla Drainer: attacker wallet" in txt and "301.31921" in txt)
    check(f"{tag}: leads-not-evidence caveat", "Leads, not evidence" in txt)
    if tag == "phone":
        m = await pg.evaluate("(()=>{const c=document.querySelector('#apm>.card').getBoundingClientRect();return {l:c.left,r:c.right,sw:document.documentElement.scrollWidth,iw:innerWidth}})()")
        check("phone: panel within viewport, no page horizontal overflow", m["l"] >= -1 and m["r"] <= m["iw"] + 1 and m["sw"] <= m["iw"] + 2, m)
    if SHOTS: await pg.screenshot(path=SHOT(tag))
    try:
        await pg.evaluate("ctApprovalsAdd()"); await pg.wait_for_timeout(800)
        n = await pg.evaluate("[cy.edges('[?drain]').length, cy.edges('[?appr]').length]")
        check(f"{tag}: '+ Add approvals / drains to graph' draws drain and approval edges", n[0] >= 1 and n[1] >= 1, n)
    except Exception as e: check(f"{tag}: add to graph", False, e)
    has = await pg.evaluate("(()=>{try{return !!ctReportPayload({}).approvals}catch(e){return String(e)}})()")
    check(f"{tag}: UI report payload includes the approvals section", has is True, has)
    check(f"{tag}: no JS errors", not errs, errs[:2]); await ctx.close()

async def main():
    sources(); api(); await pdf_check()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-dev-shm-usage"])
        await ui(b, 1600, 950, "desktop"); await ui(b, 390, 844, "phone")
        await b.close()
if __name__ == "__main__":
    asyncio.run(main())
    print(f"\n{len(ok)} passed, {len(bad)} failed" + ("" if not bad else ": " + "; ".join(bad)))
    sys.exit(1 if bad else 0)
