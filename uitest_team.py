"""v39 item 5: multi-user team cases with logins (teamdb.py, team.py /api/team/*, static/team.js, docs/team.md).
Test users are created at runtime with random passwords that are never printed or saved.
Checks: bootstrap admin (CHAINTRACE_USER/PASSWORD) stays admin; admin creates team logins; team users sign in with their own credentials;
team cases + membership + case roles (owner/editor/viewer); viewer read-only; version conflict (409); user-attributed hash-chained audit;
SQLite 'data lost on restart' banner; Team panel UI desktop + phone.
Screenshots screenshot_v39_team_{desktop,phone}*.png. Password from env LP (never printed). Usage: LP=... python3 uitest_team.py (CT_URL, SHOT_TAG=_live, SHOTS=0)"""
import asyncio, os, secrets, string, sys, time
import httpx
from playwright.async_api import async_playwright
H = os.path.dirname(os.path.abspath(__file__))
U = os.environ.get("CT_URL", "http://localhost:8090").rstrip("/"); ADMIN = (os.environ.get("LU", "krixen"), os.environ["LP"])
SHOTS = os.environ.get("SHOTS", "1") != "0"; TAG = os.environ.get("SHOT_TAG", ""); SHOT = lambda n: os.path.join(H, f"screenshot_v39_team_{n}{TAG}.png")
ok, bad = [], []
def check(name, cond, info=""):
    (ok if cond else bad).append(name); print(("PASS " if cond else "FAIL ") + name, str(info)[:240], flush=True)
def gen_pw(): return "Tm" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(18))

CLEAN = {"users": [], "cases": []}   # created by this run; removed at the end even on failure
def _req(c, method, path):
    for i in range(4):   # retry on the 60/min API rate limit
        r = c.request(method, U + path, auth=ADMIN)
        if r.status_code != 429: return r
        time.sleep(16)
    return r

def cleanup(c=None):
    """delete the uit_* test logins and UITest team cases this run created (admin only; the server only allows deleting uit_* logins)"""
    c = c or httpx.Client(timeout=60)
    gone_c = gone_u = 0
    for cid in list(dict.fromkeys(CLEAN["cases"])):
        try:
            if _req(c, "DELETE", f"/api/team/cases/{cid}").status_code in (200, 404): gone_c += 1
        except Exception: pass
    for n in list(dict.fromkeys(CLEAN["users"])):
        try:
            if _req(c, "DELETE", f"/api/team/users/{n}").status_code in (200, 404): gone_u += 1
        except Exception: pass
    left_u = left_c = None
    try:
        left_u = [u["username"] for u in _req(c, "GET", "/api/team/users").json().get("users", []) if u["username"] in CLEAN["users"]]
        left_c = [x["id"] for x in _req(c, "GET", "/api/team/cases").json().get("cases", []) if x["id"] in CLEAN["cases"]]
    except Exception: pass
    if CLEAN["users"] or CLEAN["cases"]:
        check("cleanup: this run's uit_* users and UITest team cases deleted", left_u == [] and left_c == [], {"users_left": left_u, "cases_left": left_c})

def api():
    c = httpx.Client(timeout=60)
    sfx = secrets.token_hex(3)
    inv, vie, oth = f"uit_inv_{sfx}", f"uit_vie_{sfx}", f"uit_oth_{sfx}"
    p_inv, p_vie, p_oth = gen_pw(), gen_pw(), gen_pw()
    INV, VIE, OTH = (inv, p_inv), (vie, p_vie), (oth, p_oth)
    me = c.get(U + "/api/team/me", auth=ADMIN)
    j = me.json() if me.status_code == 200 else {}
    check("api: bootstrap admin (CHAINTRACE_USER/PASSWORD) is signed in as admin", me.status_code == 200 and j.get("role") == "admin" and j.get("bootstrap") is True, (me.status_code, j.get("role")))
    check("api: storage reported (postgres if DATABASE_URL set, otherwise SQLite flagged ephemeral with the 'lost' note)",
          j.get("storage") in ("sqlite", "postgres") and (j.get("storage") == "postgres" or (j.get("ephemeral") is True and "lost" in (j.get("note") or ""))), (j.get("storage"), j.get("ephemeral")))
    for (n, p), r in ((INV, "investigator"), (VIE, "viewer"), (OTH, "investigator")):
        rr = c.post(U + "/api/team/users", auth=ADMIN, json={"username": n, "password": p, "role": r})
        check(f"api: admin creates team login ({r})", rr.status_code == 200, rr.status_code)
        if rr.status_code == 200: CLEAN["users"].append(n)
    check("api: team investigator signs in with own credentials", c.get(U + "/api/team/me", auth=INV).json().get("role") == "investigator")
    check("api: wrong password -> 401", c.get(U + "/api/team/me", auth=(inv, "wrong-" + gen_pw())).status_code == 401)
    check("api: no credentials -> 401", c.get(U + "/api/team/me").status_code == 401)
    check("api: non-admin cannot list users", c.get(U + "/api/team/users", auth=INV).status_code == 403)
    check("api: short team password rejected", c.post(U + "/api/team/users", auth=ADMIN, json={"username": f"uit_short_{sfx}", "password": "short", "role": "viewer"}).status_code == 400)
    check("api: team user cannot take the bootstrap admin username", c.post(U + "/api/team/users", auth=ADMIN, json={"username": ADMIN[0], "password": gen_pw(), "role": "admin"}).status_code == 400)
    r = c.post(U + "/api/team/cases", auth=INV, json={"name": "UITest team case", "data": {"name": "UITest team case", "graph": {"nodes": [], "edges": []}}})
    cid = r.json().get("id") if r.status_code == 200 else None
    check("api: investigator creates a team case (becomes case owner)", r.status_code == 200 and bool(cid), r.status_code)
    if cid: CLEAN["cases"].append(cid)
    check("api: viewer (global) cannot create team cases", c.post(U + "/api/team/cases", auth=VIE, json={"name": "x", "data": {}}).status_code == 403)
    names = lambda auth: [x["id"] for x in c.get(U + "/api/team/cases", auth=auth).json().get("cases", [])]
    check("api: case not visible to a user who is not a member", cid not in names(OTH) and cid not in names(VIE))
    check("api: non-member cannot open the case", c.get(U + f"/api/team/cases/{cid}", auth=OTH).status_code == 404)
    check("api: owner adds viewer as case viewer", c.put(U + f"/api/team/cases/{cid}/members/{vie}", auth=INV, json={"role": "viewer"}).status_code == 200)
    check("api: owner adds another investigator as case editor", c.put(U + f"/api/team/cases/{cid}/members/{oth}", auth=INV, json={"role": "editor"}).status_code == 200)
    check("api: members see the shared case", cid in names(VIE) and cid in names(OTH))
    check("api: case viewer can open but not save (403)", c.get(U + f"/api/team/cases/{cid}", auth=VIE).status_code == 200
          and c.put(U + f"/api/team/cases/{cid}", auth=VIE, json={"data": {"a": 1}}).status_code == 403)
    check("api: case viewer cannot manage members", c.put(U + f"/api/team/cases/{cid}/members/{oth}", auth=VIE, json={"role": "owner"}).status_code == 403)
    g = c.get(U + f"/api/team/cases/{cid}", auth=OTH).json()
    v0 = g.get("version")
    r = c.put(U + f"/api/team/cases/{cid}", auth=OTH, json={"data": {"name": "edited by editor", "graph": {"nodes": [], "edges": []}}, "version": v0})
    check("api: case editor saves (version increments)", r.status_code == 200 and r.json().get("version") == v0 + 1, (r.status_code, v0))
    r = c.put(U + f"/api/team/cases/{cid}", auth=INV, json={"data": {"name": "stale"}, "version": v0})
    check("api: stale save -> 409 conflict (no silent overwrite)", r.status_code == 409, r.status_code)
    check("api: editor cannot delete the case (owner only)", c.delete(U + f"/api/team/cases/{cid}", auth=OTH).status_code == 403)
    check("api: cannot remove the last owner", c.delete(U + f"/api/team/cases/{cid}/members/{inv}", auth=INV).status_code == 400)
    a = c.get(U + f"/api/team/audit?case_id={cid}", auth=INV).json()
    acts = {(e["actor"], e["action"]) for e in a.get("entries", [])}
    check("api: case audit attributed to the signed-in users (create by owner, save by editor, member changes)",
          (inv, "case.create") in acts and (oth, "case.update") in acts and (inv, "member.set") in acts, sorted(acts)[:6])
    full = c.get(U + "/api/team/audit", auth=ADMIN).json()
    check("api: admin reads full team audit; hash chain verified", full.get("verify", {}).get("ok") is True and any(e["action"] == "user.create" and e["actor"] == ADMIN[0] for e in full.get("entries", [])), full.get("verify"))
    check("api: non-admin cannot read the full audit log", c.get(U + "/api/team/audit", auth=INV).status_code == 403)
    r = c.patch(U + f"/api/team/users/{oth}", auth=ADMIN, json={"disabled": True})
    check("api: disabled user can no longer sign in", r.status_code == 200 and c.get(U + "/api/team/me", auth=OTH).status_code == 401)
    c.patch(U + f"/api/team/users/{oth}", auth=ADMIN, json={"disabled": False})
    return {"inv": INV, "vie": VIE, "cid": cid}

async def ui(b, w, h, tag, ctxinfo):
    ctx = await b.new_context(viewport={"width": w, "height": h}, is_mobile=tag == "phone", has_touch=tag == "phone", http_credentials={"username": ADMIN[0], "password": ADMIN[1]})
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    await pg.goto(U + "/"); await pg.wait_for_timeout(3500)
    check(f"{tag}: Team button in the toolbar", await pg.query_selector("#teambtn") is not None)
    txt = ""
    for i in range(4):
        await pg.evaluate("ctTeam(true)"); await pg.wait_for_selector("#tmm.on"); await pg.wait_for_timeout(2000)
        txt = (await pg.inner_text("#tmm")).lower()
        if "rate limit" not in txt: break
        await pg.evaluate("ctTeam(false)"); await pg.wait_for_timeout(20000)
    check(f"{tag}: panel shows the signed-in user and role", "bootstrap admin" in txt, "")
    eph = await pg.evaluate("window.CT_TEAM?.me?.ephemeral")
    check(f"{tag}: 'Data lost on restart' banner shown when team storage is SQLite", (not eph) or ("data lost on restart" in txt and "database_url" in txt), eph)
    check(f"{tag}: team case from the API listed", "uitest team case" in txt)
    if SHOTS: await pg.screenshot(path=SHOT(tag))
    await pg.click("#tmm .tabs button[data-tab=audit]"); await pg.wait_for_timeout(1200)
    at = await pg.inner_text("#tm_body")
    check(f"{tag}: audit tab shows user-attributed entries and verified hash chain", "hash chain verified" in at and "case.create" in at)
    if tag == "phone":
        m = await pg.evaluate("(()=>{const c=document.querySelector('#tmm>.card').getBoundingClientRect();return {l:c.left,r:c.right,sw:document.documentElement.scrollWidth,iw:innerWidth}})()")
        check("phone: panel within viewport, no page horizontal overflow", m["l"] >= -1 and m["r"] <= m["iw"] + 1 and m["sw"] <= m["iw"] + 2, m)
    check(f"{tag}: no JS errors", not errs, errs[:2]); await ctx.close()
    # team user signs in with own credentials (Basic) and sees only shared cases
    inv = ctxinfo["inv"]
    ctx = await b.new_context(viewport={"width": w, "height": h}, http_credentials={"username": inv[0], "password": inv[1]})
    pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    r = await pg.goto(U + "/"); await pg.wait_for_timeout(1500)
    t2 = ""
    for i in range(4):   # the API rate limit (60 requests/min per IP) can hit when suites run back to back
        await pg.evaluate("ctTeam(true)"); await pg.wait_for_timeout(1500)
        t2 = (await pg.inner_text("#tmm")).lower()
        if "rate limit" not in t2: break
        await pg.evaluate("ctTeam(false)"); await pg.wait_for_timeout(20000)
    check(f"{tag}: team user (own login) opens the app and the Team panel shows their username", r.status == 200 and f"signed in as {inv[0]}" in t2 and "Users" not in (await pg.evaluate("[...document.querySelectorAll('#tmm .tabs button')].filter(b=>b.style.display!=='none').map(b=>b.textContent).join()")))
    await ctx.close()

async def main():
    try:
        info = api()
        async with async_playwright() as pw:
            b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-dev-shm-usage"])
            await ui(b, 1600, 950, "desktop", info); await ui(b, 390, 844, "phone", info)
            await b.close()
    finally:
        cleanup()
if __name__ == "__main__":
    asyncio.run(main())
    print(f"\n{len(ok)} passed, {len(bad)} failed" + ("" if not bad else ": " + "; ".join(bad)))
    sys.exit(1 if bad else 0)
