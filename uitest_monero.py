"""v37 Monero exit flags (monero.py, /api/monero, AutoTrace 'monero' field, toolbar '🕵 Monero exits' + ?monero=1). Real mainnet data only, except the
confirmed-XMR tier, which is exercised with a SYNTHETIC fixture built from a real THORChain BTC->ZEC swap (Midgard) with the output asset changed to XMR,
because THORChain native XMR swaps were not live on 2026-12-08 and no real XMR-output swap could be found.
- possible tier: 0.1 ETH (19 Nov 2026) from 0x4323...2824 into the FixedFloat deposit address 0x62a4...a6, swept to the FixedFloat wallet labelled by
  GraphSense (etherscan labelcloud); the deposit -> hot-wallet sweep is not flagged as a second entry;
- negative controls: Binance 14 hot wallet page, THORChain BTC->ZEC swap (Zcash is not Monero);
- every service row in data/xmr_services.json cites a source URL.
Screenshots screenshot_v37_monero_{desktop,phone}*.png. Password from env LP (never printed). Usage: LP=... python3 uitest_monero.py (CT_URL, SHOT_TAG=_live, SHOTS=0)"""
import asyncio, copy, json, os, sys
import httpx
from playwright.async_api import async_playwright
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H)
U = os.environ.get("CT_URL", "http://localhost:8090").rstrip("/"); AUTH = {"username": os.environ.get("LU", "krixen"), "password": os.environ["LP"]}
SHOTS = os.environ.get("SHOTS", "1") != "0"; TAG = os.environ.get("SHOT_TAG", ""); SHOT = lambda n: os.path.join(H, f"screenshot_v37_monero_{n}{TAG}.png")
FF_DEP = "0x62a4d956775B1755764a03316c7250068B1827a6"        # FixedFloat deposit address (inferred), swept to the labelled FixedFloat wallet
FF_SENDER = "0x432327212edb69B719C087c90D350d91D9AB2824"
FF_IN = "0xcddc69c3af130228bd8b85ffdb0608a50652a51c0f360e99558eafea00010331"
FF_WALLET = "0x4E5B2e1dc63F6b91cb6Cd759936495434C7e972F"
BIN14 = "0x28C6c06298d514Db089934071355E5743bf21d60"
THOR_ZEC = "4B1F0E5F61F570EA21B858EB2D8201334A4BB619F4AC28151BFB6C8113868F38"   # THORChain BTC -> ZEC swap (Midgard)
ok, bad = [], []
def check(name, cond, info=""):
    (ok if cond else bad).append(name); print(("PASS " if cond else "FAIL ") + name, str(info)[:260], flush=True)

async def engine():
    import bridges, monero
    svc = json.load(open(os.path.join(H, "data", "xmr_services.json")))
    check("service file: every row cites an http source URL", svc["services"] and all(str(s.get("url", "")).startswith("http") and s.get("src") for s in svc["services"]), len(svc["services"]))
    check("service file: no XMR-only service address invented (list empty, note explains)", svc.get("xmr_only") == [] and "No XMR-only" in (svc.get("xmr_only_note") or ""))
    r = await bridges.match_tx(THOR_ZEC); mm = [x for x in r["matches"] if x["provider"] == "midgard"]
    check("THORChain BTC -> ZEC swap found (Midgard, deterministic)", mm and mm[0]["dst"]["unit"] == "ZEC" and mm[0]["method"] == "deterministic", [x["dst"].get("unit") for x in mm])
    if not mm: return
    ns, es = bridges.fragment(mm[0])
    a = await monero.analyse({"nodes": ns, "edges": es})
    check("negative: a THORChain swap to ZEC is not flagged as Monero", a["counts"] == {"confirmed": 0, "possible": 0}, a["counts"])
    x = copy.deepcopy(mm[0]); x["dst"].update(chain="xmr", unit="XMR"); x["evidence"] = x["evidence"].replace("=:z:", "=:XMR.XMR:")
    ns2, es2 = bridges.fragment(x); a = await monero.analyse({"nodes": ns2, "edges": es2})
    f = a["flags"][0] if a["flags"] else {}
    check("synthetic fixture (real THORChain swap, output asset set to XMR): confirmed flag 'trail ends: converted to Monero'",
          a["counts"]["confirmed"] == 1 and f.get("flag") == "trail ends: converted to Monero" and f.get("method") == "deterministic", a["counts"])
    L = f.get("last_traceable") or {}
    check("confirmed flag: last traceable point = inbound BTC tx, amount, UTC + UK time, USD + GBP",
          (L.get("tx") or "").lower() == THOR_ZEC.lower() and L.get("unit") == "BTC" and str(L.get("time_utc", "")).endswith("UTC") and "UK" in str(L.get("time_uk")) and L.get("usd") and L.get("gbp"), L)
    check("memo parsing: '=:' swap memo with XMR target detected, ':z:' (ZEC) and ':x:' (XRP) not",
          monero.memo_target_xmr("=:XMR.XMR:48abc") and not monero.memo_target_xmr("=:z:t1abc") and not monero.memo_target_xmr("=:x:rabc"))

def api():
    cl = httpx.Client(auth=(AUTH["username"], AUTH["password"]), timeout=180)
    d = cl.get(U + "/api/lookup", params={"q": FF_DEP}).json()
    j = cl.post(U + "/api/monero", json={"nodes": d["nodes"], "edges": d["edges"]}).json()
    P = [f for f in j.get("flags", []) if f["tier"] == "possible"]
    f = P[0] if P else {}; L = f.get("last_traceable") or {}
    check("api: FixedFloat deposit address -> exactly one 'possible Monero exit (lead)' (sweep to hot wallet not double-counted)",
          j.get("counts", {}).get("possible") == 1 and f.get("flag") == "possible Monero exit (lead)" and f.get("service") == "FixedFloat", j.get("counts"))
    check("api: last traceable point = deposit address, payment tx, 0.1 ETH, UTC + UK time, USD + GBP",
          (L.get("address") or "").lower() == FF_DEP.lower() and (L.get("tx") or "").lower() == FF_IN and abs((L.get("amount") or 0) - 0.1) < 1e-9 and L.get("unit") == "ETH"
          and str(L.get("time_utc", "")).endswith("UTC") and "UK" in str(L.get("time_uk")) and L.get("usd") and L.get("gbp"), L)
    check("api: sweep to the labelled FixedFloat wallet recorded", ((f.get("sweep") or {}).get("to") or "").lower() == FF_WALLET.lower(), f.get("sweep"))
    check("api: XMR support of the service cited with a source URL", f.get("xmr_supported") is True and str((f.get("xmr_support_source") or {}).get("url", "")).startswith("http"), f.get("xmr_support_source"))
    check("api: label sources cited (labelled swapper wallet with public URL)", any(str(s.get("url") or "").startswith("http") for s in f.get("sources") or []), f.get("sources"))
    check("api: next steps suggest requesting records from the swap service", any("Request the swap order records" in s for s in f.get("next_steps") or []))
    check("api: lead-not-evidence caveat", "not evidence" in (j.get("caveat") or "") and "not evidence" in (f.get("lead") or ""))
    b = cl.get(U + "/api/lookup", params={"q": BIN14}).json()
    jb = cl.post(U + "/api/monero", json={"nodes": b["nodes"], "edges": b["edges"]}).json()
    check("api: negative control Binance 14 page -> no Monero exit flags", jb.get("counts") == {"confirmed": 0, "possible": 0}, jb.get("counts"))
    check("api: bad body -> 400", cl.post(U + "/api/monero", json={"nodes": []}).status_code == 400)
    try:
        r = cl.post(U + "/api/autotrace", params={"q": FF_SENDER, "max_hops": 3, "follow_bridges": "true", "min_usd": 10}).json(); job = r["job"]
        import time
        for _ in range(50):
            time.sleep(3); t = cl.get(U + f"/api/trace/{job}").json()
            if t["status"] not in ("queued", "running"): break
        m = t.get("monero") or {}
        check("api: AutoTrace result carries Monero exit flags (possible FixedFloat entry from the sender)",
              any(x["tier"] == "possible" and x["service"] == "FixedFloat" for x in m.get("flags", [])), m.get("counts"))
    except Exception as e: check("api: AutoTrace result carries Monero exit flags", False, e)

async def ui(b, w, h, tag):
    ctx = await b.new_context(viewport={"width": w, "height": h}, is_mobile=tag == "phone", has_touch=tag == "phone", http_credentials=AUTH)
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto(U + f"/?q={FF_DEP}&monero=1"); await pg.wait_for_function("cy.nodes().length>=3", timeout=120000)
    await pg.wait_for_selector("#mnm.on", timeout=30000)
    await pg.wait_for_function("/possible Monero exit|No payments/.test(document.getElementById('mn_res').innerText)", timeout=90000)
    txt = await pg.inner_text("#mnm")
    check(f"{tag}: Monero exits button + deep link open the panel; possible FixedFloat exit listed separately from confirmed", await pg.query_selector("#monerobtn") is not None
          and "possible Monero exit (lead)" in txt and "FixedFloat" in txt and "Confirmed: output asset XMR (0)" in txt, txt[:200])
    check(f"{tag}: panel shows leads-not-evidence, next steps and label source", "Leads, not evidence" in txt and "Request the swap order records" in txt and "etherscan" in txt.lower(), "")
    marked = await pg.evaluate("cy.nodes('[?mnposs]').length + cy.edges('[?mnposs]').length")
    check(f"{tag}: flagged node/edge marked on the graph", marked >= 1, marked)
    ov = await pg.evaluate("document.documentElement.scrollWidth>window.innerWidth+2"); check(f"{tag}: no horizontal overflow", not ov)
    if SHOTS: await pg.screenshot(path=SHOT(tag))
    check(f"{tag}: no JS errors", not errs, errs[:2]); await ctx.close()

async def main():
    await engine(); api()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-dev-shm-usage"])
        await ui(b, 1600, 950, "desktop"); await ui(b, 390, 844, "phone")
        await b.close()
if __name__ == "__main__":
    asyncio.run(main())
    print(f"\n{len(ok)} passed, {len(bad)} failed" + ("" if not bad else ": " + "; ".join(bad)))
    sys.exit(1 if bad else 0)
