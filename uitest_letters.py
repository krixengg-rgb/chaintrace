"""v36 DRAFT exchange freeze / preservation request letters (letters.py, /api/letters, static/letters.js). Real public data:
the case graph is the Binance 14 hot wallet lookup (ETH, Etherscan label) - its senders that sweep into it are suspected Binance deposit
addresses; the same graph also yields Bitstamp / MEXC rows, which have no verified LE contact and must get a placeholder.
Checks:
- API: zip with one DOCX + one PDF per exchange + SHA256SUMS; ?exchange= filter; fmt docx/pdf single exchange; bad fmt 400; no exchange -> 404;
- PDF: DRAFT - CHECK BEFORE SENDING on every page, voluntary wording, no claim of compulsion, legal-basis placeholder, Binance's published LE portal
  with source, placeholder contact for unverified exchanges, officer/force used and case ref placeholder, deposit addresses, txids, UTC + UK time,
  coin + GBP amounts, reasons each address is linked, audit-log head hash;
- DOCX: editable, banner in header;
- UI (desktop + phone): toolbar button + deep link ?letters=1, DRAFT banner, preview of exchanges, zip download.
Screenshots screenshot_v36_letters_{desktop,phone,pdf}*.png. Password from env LP (never printed). Usage: LP=... python3 uitest_letters.py (CT_URL, SHOT_TAG=_live, SHOTS=0)"""
import asyncio, hashlib, io, os, re, shutil, subprocess, sys, tempfile, zipfile
import httpx
from playwright.async_api import async_playwright
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H)
U = os.environ.get("CT_URL", "http://localhost:8090").rstrip("/"); AUTH = {"username": os.environ.get("LU", "krixen"), "password": os.environ["LP"]}
SHOTS = os.environ.get("SHOTS", "1") != "0"; TAG = os.environ.get("SHOT_TAG", ""); SHOT = lambda n: os.path.join(H, f"screenshot_v36_letters_{n}{TAG}.png")
BIN14 = "0x28C6c06298d514Db089934071355E5743bf21d60"       # Binance 14 (Etherscan label)
ok, bad = [], []
def check(name, cond, info=""):
    (ok if cond else bad).append(name); print(("PASS " if cond else "FAIL ") + name, str(info)[:240], flush=True)
def pdftext(b):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(b); f.flush(); return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout
def docxinfo(b):
    from docx import Document
    d = Document(io.BytesIO(b)); s = d.sections[0]
    body = "\n".join(p.text for p in d.paragraphs) + "\n" + "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    return body, s.header.paragraphs[0].text

def mk_audit():
    import auditlog
    es = []; prev = "0" * 64
    for i, act in enumerate(["case.create", "lookup", "letters.draft"], 1):
        e = {"seq": i, "t": 1796700000 + i, "actor": "test", "action": act, "target": "", "detail": {}, "prev": prev}
        e["h"] = auditlog.entry_hash(e); prev = e["h"]; es.append(e)
    return es, prev

def api():
    a = (AUTH["username"], AUTH["password"]); cl = httpx.Client(auth=a, timeout=240)
    g = cl.get(U + "/api/lookup", params={"q": BIN14}).json()
    au, head = mk_audit()
    pl = {"nodes": g["nodes"], "edges": g["edges"], "case": {"name": "Letters test", "audit": au},
          "meta": {"letters": {"officer": "DC 0000 Test Officer", "force": "Test Constabulary"}}}
    r = cl.post(U + "/api/letters", json=pl)
    ex = r.headers.get("x-letter-exchanges", "")
    check("api: zip returned, exchanges listed", r.status_code == 200 and "zip" in r.headers.get("content-type", "") and "Binance" in ex, (r.status_code, ex))
    if r.status_code != 200: return
    z = zipfile.ZipFile(io.BytesIO(r.content)); names = [n.split("/", 1)[1] for n in z.namelist()]
    exs = sorted({n.split("_", 1)[1].rsplit("_DRAFT", 1)[0] for n in names if "_DRAFT" in n})
    check("zip: one DOCX + one PDF per exchange + SHA256SUMS", "SHA256SUMS.txt" in names and all(any(n.endswith(f"{e}_DRAFT_preservation_freeze_letter.{x}") for n in names) for e in exs for x in ("docx", "pdf")), names)
    sums = z.read([n for n in z.namelist() if n.endswith("SHA256SUMS.txt")][0]).decode()
    check("zip: SHA256SUMS matches every letter", all(f"{hashlib.sha256(z.read(n)).hexdigest()}  {n.split('/', 1)[1]}" in sums for n in z.namelist() if not n.endswith("SHA256SUMS.txt")))
    check("api: audit head header = head of the case audit chain", r.headers.get("x-audit-head") == head, (r.headers.get("x-audit-head"), head))
    pdf = lambda e: z.read([n for n in z.namelist() if n.endswith(f"{e}_DRAFT_preservation_freeze_letter.pdf")][0])
    pb = pdf("Binance"); t = pdftext(pb)
    with tempfile.NamedTemporaryFile(suffix=".pdf") as _f:
        _f.write(pb); _f.flush(); traw = subprocess.run(["pdftotext", _f.name, "-"], capture_output=True, text=True).stdout   # reading order keeps wrapped hashes contiguous
    tl = re.sub(r"\s+", " ", t); hexs = re.sub(r"\s+", "", traw)
    pages = t.count("\f") + (0 if t.endswith("\f") else 1)
    check("PDF: DRAFT – CHECK BEFORE SENDING on every page", t.count("DRAFT – CHECK BEFORE SENDING") >= pages + 1, (pages, t.count("DRAFT – CHECK BEFORE SENDING")))
    check("PDF: voluntary request, not a court order, not legal advice, no claim of compulsion", "voluntary cooperation" in tl and "not a court order" in tl and "not legal advice" in tl and "makes no claim that the firm is legally required" in tl)
    check("PDF: legal-basis wording left as a placeholder", "[PLACEHOLDER – legal basis" in tl)
    check("PDF: asks to preserve records and consider a voluntary freeze pending a formal production order", "preserve all records" in tl and "voluntary freeze" in tl and "formal production order or other legal process" in tl)
    check("PDF: Binance published LE portal + source cited", "kodexglobal.com/binance" in tl and "binance.com/en/support/law-enforcement" in tl)
    check("PDF: officer / force used; case ref + date placeholders", "DC 0000 Test Officer" in tl and "Test Constabulary" in tl and "[case / crime reference]" in tl and "[date of letter]" in tl)
    check("PDF: schedule has deposit address, txid, UTC + UK time, coin + GBP", "Deposit address" in tl and re.search(r"0x[0-9a-fA-F]{40}", hexs) and re.search(r"0x[0-9a-f]{60}", hexs) and "UTC" in tl and ("GMT" in tl or "BST" in tl) and "ETH" in tl and "£" in tl)
    check("PDF: reason each address is linked (type + reason, leads marked)", "Why this address is linked" in tl and ("suspected deposit address" in tl or "exchange wallet" in tl or "deposit address (label)" in tl))
    check("PDF: audit-log head hash cited", head in hexs and "intact" in tl)
    if "Bitstamp" in exs or "MEXC" in exs:
        o = "Bitstamp" if "Bitstamp" in exs else "MEXC"; to = re.sub(r"\s+", " ", pdftext(pdf(o)))
        check(f"PDF: {o} has no verified LE contact -> placeholder", "[PLACEHOLDER – the firm's published law-enforcement request route" in to and "kodexglobal" not in to)
    sub = tl.find("unpriced tokens, possibly spam (kept separate)")
    main_part = hexs[:hexs.find("unpricedtokens")] if "unpricedtokens" in hexs else hexs
    check("PDF: unpriced likely-spam token rows (XIBI) are in a separate 'unpriced tokens, possibly spam' sub-table, not mixed with the main schedule",
          sub > 0 and "XIBI" in tl[sub:] and "XIBI" not in tl[:sub], (sub, "XIBI" in tl[sub:]))
    body, hdr = docxinfo(z.read([n for n in z.namelist() if n.endswith("Binance_DRAFT_preservation_freeze_letter.docx")][0]))
    check("DOCX: editable Word file, banner in header, same content", hdr == "DRAFT – CHECK BEFORE SENDING" and "[PLACEHOLDER – legal basis" in body and "kodexglobal.com/binance" in body, hdr)
    r2 = cl.post(U + "/api/letters", params={"exchange": "binance", "fmt": "pdf"}, json=pl)
    check("api: ?exchange=binance&fmt=pdf -> single PDF", r2.status_code == 200 and r2.content[:4] == b"%PDF", r2.status_code)
    r3 = cl.post(U + "/api/letters", params={"exchange": "binance", "fmt": "docx"}, json=pl)
    check("api: fmt=docx -> single Word file", r3.status_code == 200 and r3.content[:2] == b"PK", r3.status_code)
    check("api: bad fmt -> 400", cl.post(U + "/api/letters", params={"fmt": "rtf"}, json=pl).status_code == 400)
    check("api: unknown exchange -> 404", cl.post(U + "/api/letters", params={"exchange": "nosuchexchange"}, json=pl).status_code == 404)
    check("api: bad body -> 400", cl.post(U + "/api/letters", json={"nodes": []}).status_code == 400)
    return pdf("Binance")

async def ui(b, w, h, tag, pdf_b):
    ctx = await b.new_context(viewport={"width": w, "height": h}, is_mobile=tag == "phone", has_touch=tag == "phone", http_credentials=AUTH, accept_downloads=True)
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto(U + f"/?q={BIN14}"); await pg.wait_for_function("cy.nodes().length>=3", timeout=120000); await pg.wait_for_timeout(800)
    await pg.evaluate("(async()=>{curCase=blankCase('Letters test · Binance 14');await Store.put(curCase);try{ctAudit('test.note',{why:'uitest'})}catch(e){}})()")
    await pg.goto(U + "/?letters=1"); await pg.wait_for_selector("#ltm.on", timeout=30000)
    txt = await pg.inner_text("#ltm")
    check(f"{tag}: Letters button + deep link open the form with the DRAFT banner and voluntary / not-legal-advice wording", await pg.query_selector("#lettersbtn") is not None and "DRAFT – CHECK BEFORE SENDING" in txt and "voluntary cooperation" in txt and "not legal advice" in txt, txt[:100])
    await pg.evaluate("(async()=>{const l=await Store.list();const c=l.find(x=>x.name==='Letters test · Binance 14');await openCase(c.id)})()"); await pg.wait_for_timeout(800)
    for k, v in (("officer", "DC 0000 Test Officer"), ("force", "Test Constabulary")): await pg.fill(f"#lt_{k}", v)
    await pg.click("text=Preview exchanges found"); await pg.wait_for_function("/Exchanges found|No exchange/.test(document.getElementById('lt_res').innerText)", timeout=120000)
    pv = await pg.inner_text("#lt_res"); check(f"{tag}: preview lists the exchanges found (Binance)", "Binance" in pv, pv[:160])
    ov = await pg.evaluate("document.documentElement.scrollWidth>window.innerWidth+2"); check(f"{tag}: no horizontal overflow", not ov)
    if tag == "desktop":
        async with pg.expect_download(timeout=240000) as dli: await pg.click("#lt_zip")
        zb = open(await (await dli.value).path(), "rb").read(); z = zipfile.ZipFile(io.BytesIO(zb))
        check("ui: zip download has DOCX + PDF letters", any(n.endswith(".docx") for n in z.namelist()) and any(n.endswith(".pdf") for n in z.namelist()), len(z.namelist()))
        await pg.wait_for_function("window.CT_LAST_LETTERS", timeout=10000)
    if SHOTS:
        await pg.evaluate("document.getElementById('lt_res').scrollIntoView()"); await pg.screenshot(path=SHOT(tag))
        if tag == "desktop" and pdf_b:
            with tempfile.TemporaryDirectory() as td:
                f = os.path.join(td, "l.pdf"); open(f, "wb").write(pdf_b)
                subprocess.run(["pdftoppm", "-png", "-r", "70", "-f", "1", "-l", "1", f, os.path.join(td, "p")], check=True)
                pp = [x for x in os.listdir(td) if x.endswith(".png")][0]; shutil.move(os.path.join(td, pp), SHOT("pdf"))
    check(f"{tag}: no JS errors", not errs, errs[:2]); await ctx.close()

async def main():
    pdf_b = api()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-dev-shm-usage"])
        await ui(b, 1600, 950, "desktop", pdf_b); await ui(b, 390, 844, "phone", None)
        await b.close()
if __name__ == "__main__":
    asyncio.run(main())
    print(f"\n{len(ok)} passed, {len(bad)} failed" + ("" if not bad else ": " + "; ".join(bad)))
    sys.exit(1 if bad else 0)
