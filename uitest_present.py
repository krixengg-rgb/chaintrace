"""v40 item 6: court presentation mode (static/present.js).
Checks: toolbar '⚖️ Present' button; entering hides the app chrome (header, controls, sidebar) and shows top bar + caption;
steps = title + one per fund flow (timeline rows, time order) + end; captions show step number, UK + UTC time, from -> to, amount;
current flow's edge + its two nodes highlighted (pr-cur), the rest dimmed, and fitted between the top bar and the caption;
keyboard ->/Space next, <- previous, Home/End, Esc exit; Previous/Next buttons; Steps list + jump; exhibit reference shown in the top bar;
read-only (graph elements unchanged); exit restores the normal layout; deep link ?present=1&exhibit=; desktop + phone.
Screenshots screenshot_v40_present_{desktop,phone}_{title,step}*.png. Password from env LP (never printed).
Usage: LP=... python3 uitest_present.py (CT_URL, SHOT_TAG=_live, SHOTS=0)"""
import asyncio, os, re, sys
from playwright.async_api import async_playwright
H = os.path.dirname(os.path.abspath(__file__))
U = os.environ.get("CT_URL", "http://localhost:8090").rstrip("/"); AUTH = {"username": os.environ.get("LU", "krixen"), "password": os.environ["LP"]}
SHOTS = os.environ.get("SHOTS", "1") != "0"; TAG = os.environ.get("SHOT_TAG", ""); SHOT = lambda n: os.path.join(H, f"screenshot_v40_present_{n}{TAG}.png")
Q = os.environ.get("PQ", "0xd3CCc5Bebc006fF7C4E5f0ddA65831733A571170")
ok, bad = [], []
def check(name, cond, info=""):
    (ok if cond else bad).append(name); print(("PASS " if cond else "FAIL ") + name, str(info)[:240], flush=True)
ST = "JSON.stringify(window.CT_PRESENT||{})"
async def st(pg):
    import json; return json.loads(await pg.evaluate(ST))
VIS = "id=>{const e=document.getElementById(id);if(!e)return 'missing';return e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'?'visible':'hidden'}"

async def run(b, tag, w, h):
    ctx = await b.new_context(viewport={"width": w, "height": h}, is_mobile=tag == "phone", has_touch=tag == "phone", http_credentials=AUTH)
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto(U + "/?q=" + Q); await pg.wait_for_function("typeof cy!=='undefined'&&cy.nodes().length>1", timeout=180000); await pg.wait_for_timeout(2500)
    P = tag + ": "
    check(P + "toolbar Present button", await pg.query_selector("#presentbtn") is not None)
    n0 = await pg.evaluate("[cy.nodes().length,cy.edges().length,JSON.stringify(cy.elements().map(e=>e.id()).sort())]")
    rows = await pg.evaluate("ctTlRows().filter(r=>r.src&&r.dst).map(r=>({id:r.id,t:r.t}))")
    ts = [r["t"] or 9e12 for r in rows]
    check(P + "timeline rows are in time order", ts == sorted(ts), len(rows))
    await pg.click("#presentbtn"); await pg.wait_for_timeout(1500)
    s = await st(pg)
    check(P + "opens on the title step", s.get("on") and s.get("kind") == "title" and s.get("index") == 0, s)
    check(P + "steps = title + flows + end", s.get("steps") == len(rows) + 2 and s.get("flows") == len(rows), {"steps": s.get("steps"), "rows": len(rows)})
    chrome = {i: await pg.evaluate(VIS, i) for i in ("casesbtn", "tracebtn", "side", "drawer")}
    check(P + "app chrome hidden (header, controls, sidebar)", all(v == "hidden" for v in chrome.values()), chrome)
    bars = {i: await pg.evaluate(VIS, i) for i in ("pr-top", "pr-cap")}
    check(P + "presentation top bar + caption visible", all(v == "visible" for v in bars.values()), bars)
    check(P + "'Lead, not evidence' in the top bar", "lead, not evidence" in (await pg.inner_text("#pr-top")).lower())
    g = await pg.evaluate("document.getElementById('cy').getBoundingClientRect().toJSON()")
    check(P + "graph canvas uses the screen", g["width"] >= w - 2 and g["height"] >= h * 0.9, {"w": g["width"], "h": g["height"]})
    if SHOTS: await pg.screenshot(path=SHOT(f"{tag}_title"))
    # step through every flow with the keyboard
    seq = []
    for k in range(len(rows)):
        await pg.keyboard.press("ArrowRight" if k % 2 == 0 else " "); await pg.wait_for_timeout(900)
        s = await st(pg); seq.append(s.get("index"))
        cap = await pg.inner_text("#pr-cap")
        hl = await pg.evaluate("""(()=>{const cur=cy.elements('.pr-cur');const e=cur.filter(x=>x.isEdge());
          const r=e.length?e[0].union(e[0].connectedNodes()):null;const bb=r?r.renderedBoundingBox({includeLabels:true}):null;
          const tb=document.getElementById('pr-top').getBoundingClientRect().bottom,ct=document.getElementById('pr-cap').getBoundingClientRect().top;
          return {edges:e.map(x=>x.id()),nodes:cur.filter(x=>x.isNode()).length,dim:cy.elements('.cy-present-dim').length,
            inband:bb?{top:Math.round(bb.y1-tb),bottom:Math.round(ct-bb.y2),left:Math.round(bb.x1),right:Math.round(cy.width()-bb.x2)}:null}})()""")
        good_cap = f"step {k+1} of {len(rows)}" in cap.lower() and "gmt" in cap.lower() or f"step {k+1} of {len(rows)}" in cap.lower() and "bst" in cap.lower()
        check(P + f"flow {k+1}: caption step number + UK/UTC time", good_cap and "utc" in cap.lower(), cap[:120].replace("\n", " | "))
        check(P + f"flow {k+1}: highlighted edge is timeline row {k+1} (+2 nodes), others dimmed",
              hl["edges"] == [rows[k]["id"]] and hl["nodes"] == 2 and hl["dim"] > 0, {"edges": [x[-14:] for x in hl["edges"]], "nodes": hl["nodes"], "dim": hl["dim"]})
        ib = hl["inband"] or {}
        check(P + f"flow {k+1}: current flow fitted between top bar and caption",
              bool(ib) and ib["top"] >= -4 and ib["bottom"] >= -4 and ib["left"] >= -4 and ib["right"] >= -4, ib)
        if k == 0 and SHOTS: await pg.screenshot(path=SHOT(f"{tag}_step"))
    check(P + "keyboard steps advance one at a time", seq == list(range(1, len(rows) + 1)), seq)
    await pg.keyboard.press("ArrowRight"); await pg.wait_for_timeout(800)
    s = await st(pg); check(P + "end step after the last flow", s.get("kind") == "end", s)
    check(P + "end step repeats the caveat", "lead, not evidence" in (await pg.inner_text("#pr-cap")).lower())
    await pg.keyboard.press("ArrowRight"); await pg.wait_for_timeout(400)
    check(P + "Next at the end stays on the end step", (await st(pg)).get("kind") == "end")
    await pg.keyboard.press("ArrowLeft"); await pg.wait_for_timeout(700)
    check(P + "ArrowLeft goes back one step", (await st(pg)).get("index") == len(rows))
    await pg.keyboard.press("Home"); await pg.wait_for_timeout(700)
    check(P + "Home -> title", (await st(pg)).get("kind") == "title")
    await pg.keyboard.press("End"); await pg.wait_for_timeout(700)
    check(P + "End -> end step", (await st(pg)).get("kind") == "end")
    await pg.click("#pr-cap button:has-text('Previous')"); await pg.wait_for_timeout(700)
    check(P + "Previous button", (await st(pg)).get("index") == len(rows))
    await pg.click("#pr-cap button:has-text('Next')"); await pg.wait_for_timeout(700)
    check(P + "Next button", (await st(pg)).get("kind") == "end")
    await pg.click("#pr-top button:has-text('Steps')"); await pg.wait_for_timeout(500)
    items = await pg.query_selector_all("#pr-list div")
    check(P + "Steps list shows title + flows + end", len(items) == len(rows) + 2 and await pg.evaluate("document.getElementById('pr-list').classList.contains('on')"), len(items))
    if len(items) > 2: await items[2].click(); await pg.wait_for_timeout(700)
    check(P + "Steps list jump to flow 2", (await st(pg)).get("index") == 2)
    await pg.click("#pr-top button:has-text('Steps')"); await pg.wait_for_timeout(300)
    await pg.fill("#pr-exh", "AB/3"); await pg.press("#pr-exh", "Tab"); await pg.wait_for_timeout(500)
    top = await pg.inner_text("#pr-top")
    check(P + "exhibit reference shown in the top bar", "exhibit ab/3" in top.lower(), top[:100].replace("\n", " | "))
    n1 = await pg.evaluate("[cy.nodes().length,cy.edges().length,JSON.stringify(cy.elements().map(e=>e.id()).sort())]")
    check(P + "read-only: graph elements unchanged", n0 == n1)
    await pg.keyboard.press("Escape"); await pg.wait_for_timeout(1200)
    s = await st(pg)
    chrome = {i: await pg.evaluate(VIS, i) for i in ("casesbtn", "tracebtn")}
    check(P + "Esc exits and restores the normal layout", not s.get("on") and all(v == "visible" for v in chrome.values())
          and await pg.evaluate(VIS, "pr-top") == "hidden" and await pg.evaluate("cy.elements('.cy-present-dim,.pr-cur').length") == 0, chrome)
    # graph zoom buttons hidden
    # heuristic leads: mark one existing flow as a heuristic lead (in the browser only)
    await pg.evaluate("""(()=>{const R=ctTlRows().filter(r=>r.src&&r.dst);cy.getElementById(R[2].id).data('heur',1)})()""")
    nrows = await pg.evaluate("ctTlRows().filter(r=>r.src&&r.dst).length")
    await pg.evaluate("ctPresent(true)"); await pg.wait_for_timeout(1500)
    s = await st(pg)
    check(P + "graph zoom/layout buttons hidden in presentation", await pg.evaluate("(()=>{const g=document.querySelector('.gtools');return !g||!g.getClientRects().length})()"))
    lead_id = await pg.evaluate("ctTlRows().filter(r=>r.src&&r.dst)[2].id")
    check(P + "leads hidden by default: lead flow left out of the steps", s.get("flows") == nrows - 1 and s.get("hiddenLeads") == 1, {"flows": s.get("flows"), "rows": nrows, "hidden": s.get("hiddenLeads")})
    check(P + "leads hidden by default: lead edge hidden on the graph", await pg.evaluate("id=>{const e=cy.getElementById(id);return e.hasClass('pr-lead-hidden')&&e.style('display')==='none'}", lead_id))
    check(P + "title says how many leads are hidden", "heuristic-lead flow(s) hidden" in (await pg.inner_text("#pr-cap")))
    check(P + "'Show leads' toggle present and unchecked", await pg.evaluate("(()=>{const c=document.getElementById('pr-leads');return !!c&&!c.checked})()"))
    await pg.check("#pr-leads"); await pg.wait_for_timeout(1200)
    s = await st(pg)
    check(P + "Show leads: lead flow added to the steps", s.get("flows") == nrows and s.get("leadFlows") == 1 and s.get("showLeads"), s)
    check(P + "Show leads: lead edge visible and dashed amber", await pg.evaluate("id=>{const e=cy.getElementById(id);return e.style('display')!=='none'&&e.hasClass('pr-lead-shown')&&e.style('line-style')==='dashed'}", lead_id))
    li = await pg.evaluate("(()=>{const i=CT_PRESENT;return null})()")
    await pg.evaluate("ctPresentList()"); await pg.wait_for_timeout(400)
    lst = await pg.inner_text("#pr-list")
    check(P + "Show leads: Steps list marks the lead as LEAD", "LEAD" in lst, lst[:160].replace("\n", " | "))
    await pg.evaluate("ctPresentList()")
    idx = await pg.evaluate("id=>{let k=-1;return k}", lead_id)
    # jump to the lead step via list order: step index = 1 + position in shown rows
    pos = await pg.evaluate("id=>ctTlRows().filter(r=>r.src&&r.dst).findIndex(r=>r.id===id)", lead_id)
    await pg.evaluate(f"ctPresentJump({pos + 1})"); await pg.wait_for_timeout(1000)
    cap = await pg.inner_text("#pr-cap")
    check(P + "Show leads: lead step caption has 'LEAD · … · not evidence' badge", await pg.evaluate("(()=>{const b=document.getElementById('pr-lead');return !!b&&/^lead/i.test(b.textContent)&&/not evidence/i.test(b.textContent)})()"), cap[:160].replace("\n", " | "))
    # PDF handout (desktop only to save time)
    if tag == "desktop":
        async with pg.expect_download(timeout=180000) as d:
            await pg.click("#pr-pdf")
        dl = await d.value; pdfp = os.path.join("/workspace/scratch", f"uitest_present_handout{TAG}.pdf"); await dl.save_as(pdfp)
        info = await pg.evaluate("JSON.stringify(window.CT_PRESENT_PDF||{})")
        import subprocess, json as _j
        pi = subprocess.run(["pdfinfo", pdfp], capture_output=True, text=True).stdout
        pages = int((re.search(r"Pages:\s+(\d+)", pi) or [0, 0])[1]); land = "841.89 x 595.28" in pi
        imgs = subprocess.run(["pdfimages", "-list", pdfp], capture_output=True, text=True).stdout
        nimg = len([l for l in imgs.splitlines() if " image " in l])
        txt = [subprocess.run(["pdftotext", "-layout", "-f", str(k), "-l", str(k), pdfp, "-"], capture_output=True, text=True).stdout for k in range(1, pages + 1)]
        steps_ok = all(f"Step {k} of {nrows}" in txt[k] for k in range(1, nrows + 1))
        t2 = txt[1] if pages > 1 else ""
        check(P + "PDF handout: one page per step (title + flows incl. lead + end), landscape A4", pages == nrows + 2 and land, {"pages": pages, "rows": nrows, "landscape": land, "info": info})
        check(P + "PDF handout: every page has a graph snapshot image", nimg == pages, {"images": nimg, "pages": pages})
        check(P + "PDF handout: flow pages in step order with UK + UTC times", steps_ok and "GMT" in t2 or steps_ok and "BST" in t2, t2[:200].replace("\n", " | "))
        check(P + "PDF handout: amounts in coin + GBP", "GBP" in t2 and "USDT" in t2)
        check(P + "PDF handout: exhibit reference on every page", all("Exhibit AB/3" in t for t in txt))
        check(P + "PDF handout: 'Lead, not evidence' on every page", all("Lead, not evidence" in t for t in txt))
        leadtxt = "\n".join(txt)
        check(P + "PDF handout: lead step labelled LEAD", "LEAD - heuristic lead" in leadtxt)
        s = await st(pg)
        check(P + "PDF handout: returns to the step shown before export", s.get("index") == pos + 1, {"index": s.get("index"), "lead_step": pos + 1})
        subprocess.run(["pdftoppm", "-r", "80", "-png", "-singlefile", "-f", "2", "-l", "2", pdfp, os.path.join(H, f"screenshot_v40_present_pdf_page2{TAG}_pg")])
    await pg.uncheck("#pr-leads"); await pg.wait_for_timeout(1000)
    s = await st(pg)
    check(P + "unticking Show leads hides the lead again", s.get("flows") == nrows - 1 and s.get("leadEdgesHidden") == 1, s)
    await pg.keyboard.press("Escape"); await pg.wait_for_timeout(1000)
    check(P + "leaving presentation restores hidden lead edges", await pg.evaluate("cy.elements('.pr-lead-hidden,.pr-lead-shown').length") == 0)
    await pg.evaluate("""(()=>{const R=ctTlRows().filter(r=>r.src&&r.dst);cy.getElementById(R[2].id).removeData('heur')})()""")
    # exhibit saved in the case
    await pg.evaluate("ctPresent(true)"); await pg.wait_for_timeout(800)
    await pg.fill("#pr-exh", "EF/5"); await pg.press("#pr-exh", "Tab"); await pg.wait_for_timeout(1500)
    cid = await pg.evaluate("(typeof curCase!=='undefined'&&curCase&&curCase.id)||null")
    saved = await pg.evaluate("(typeof curCase!=='undefined'&&curCase&&curCase.present&&curCase.present.exhibit)||null")
    check(P + "exhibit reference saved in the case", bool(cid) and saved == "EF/5", {"case": bool(cid), "saved": saved})
    await pg.keyboard.press("Escape"); await pg.wait_for_timeout(600)
    if cid:
        await pg.goto(U + "/?case=" + cid); await pg.wait_for_function("typeof cy!=='undefined'&&cy.nodes().length>1", timeout=180000); await pg.wait_for_timeout(2500)
        await pg.evaluate("ctPresent(true)"); await pg.wait_for_timeout(1000)
        s = await st(pg)
        check(P + "exhibit reference restored when the case is reopened", s.get("exhibit") == "EF/5" and "exhibit ef/5" in (await pg.inner_text("#pr-top")).lower(), s)
        await pg.keyboard.press("Escape"); await pg.wait_for_timeout(500)
    # deep link
    await pg.goto(U + "/?q=" + Q + "&present=1&exhibit=CD%2F7"); await pg.wait_for_function("typeof cy!=='undefined'&&cy.nodes().length>1", timeout=180000)
    try: await pg.wait_for_function("window.CT_PRESENT&&window.CT_PRESENT.on", timeout=30000); dl = True
    except Exception: dl = False
    s = await st(pg)
    check(P + "deep link ?present=1 opens presentation with exhibit", dl and s.get("exhibit") == "CD/7" and "exhibit cd/7" in (await pg.inner_text("#pr-top")).lower(), s)
    dli = await pg.evaluate("JSON.stringify(window.CT_PRESENT_DEEPLINK||null)")
    import json as _jj; d = _jj.loads(dli) if dli != "null" else None
    check(P + "deep link waits for the graph to load (no fixed 3.5 s delay)", bool(d) and not d.get("timed_out") and d.get("elements", 0) > 0, d)
    check(P + "no JavaScript errors", not errs, errs[:3])
    await ctx.close()

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-dev-shm-usage"])
        for tag, w, h in (("desktop", 1600, 950), ("phone", 390, 844)):
            await run(b, tag, w, h)
        await b.close()
    print(f"\n{len(ok)} passed, {len(bad)} failed" + (": " + "; ".join(bad) if bad else ""))
    sys.exit(1 if bad else 0)
asyncio.run(main())
