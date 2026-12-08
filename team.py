"""ChainTrace v39 item 5: team API (users, roles, team cases, membership, user-attributed audit). See docs/team.md."""
import json, re, secrets, time
from fastapi import APIRouter, HTTPException, Request
import teamdb

router = APIRouter(prefix="/api/team")
UNAME = re.compile(r"^[A-Za-z0-9._@-]{3,40}$")
MAX_CASE_BYTES = 8 * 1024 * 1024

def me(request: Request):
    u = getattr(request.state, "user", None)
    if not u: raise HTTPException(401, "not signed in")
    return u

def is_admin(u): return u["role"] == "admin"

def _bootstrap_name():
    import app
    return app.USER

def _check_username(username):
    if not isinstance(username, str) or not UNAME.match(username): raise HTTPException(400, "username: 3-40 characters, letters, digits, . _ @ -")
    if username.lower() == (_bootstrap_name() or "").lower(): raise HTTPException(400, "that username is the bootstrap admin (CHAINTRACE_USER)")

def _check_password(pw):
    if not isinstance(pw, str) or len(pw) < 12: raise HTTPException(400, "password must be at least 12 characters")
    import app
    if secrets.compare_digest(pw, app.PASS): raise HTTPException(400, "do not reuse the bootstrap admin password")

def _known_user(username):
    return username == _bootstrap_name() or teamdb.get_user(username) is not None

@router.get("/me")
async def team_me(request: Request):
    u = me(request)
    return {"username": u["username"], "role": u["role"], "bootstrap": u.get("bootstrap", False), **teamdb.storage_info()}

# ---------------- users (admin only) ----------------
@router.get("/users")
async def users_list(request: Request):
    u = me(request)
    if not is_admin(u): raise HTTPException(403, "admin only")
    rows = teamdb.list_users()
    return {"bootstrap_admin": _bootstrap_name(), "users": rows}

@router.post("/users")
async def users_create(request: Request):
    u = me(request)
    if not is_admin(u): raise HTTPException(403, "admin only")
    b = await request.json()
    username = (b.get("username") or "").strip(); pw = b.get("password") or ""; role = b.get("role") or "investigator"
    _check_username(username); _check_password(pw)
    if role not in teamdb.GLOBAL_ROLES: raise HTTPException(400, f"role must be one of {teamdb.GLOBAL_ROLES}")
    if teamdb.get_user(username): raise HTTPException(409, "username already exists")
    teamdb.create_user(username, pw, role, u["username"], (b.get("display_name") or None))
    teamdb.audit(u["username"], "user.create", target=username, detail={"role": role})
    return {"ok": True, "username": username, "role": role}

@router.delete("/users/{username}")
async def users_delete(username: str, request: Request):
    """admin only, and only test logins named uit_* (used by uitest_team to clean up after itself)"""
    u = me(request)
    if not is_admin(u): raise HTTPException(403, "admin only")
    if not username.startswith("uit_"): raise HTTPException(400, "only test logins (username starting with uit_) can be deleted; disable other users instead")
    if not teamdb.get_user(username): raise HTTPException(404, "no such user")
    teamdb.delete_user(username)
    teamdb.audit(u["username"], "user.delete", target=username)
    return {"ok": True}

@router.patch("/users/{username}")
async def users_update(username: str, request: Request):
    u = me(request)
    if not is_admin(u): raise HTTPException(403, "admin only")
    if not teamdb.get_user(username): raise HTTPException(404, "no such user")
    b = await request.json(); changes = {}
    if "role" in b:
        if b["role"] not in teamdb.GLOBAL_ROLES: raise HTTPException(400, "bad role")
        changes["role"] = b["role"]
    if "disabled" in b: changes["disabled"] = bool(b["disabled"])
    if b.get("password"):
        _check_password(b["password"]); changes["pw"] = b["password"]
    teamdb.update_user(username, role=changes.get("role"), disabled=changes.get("disabled"), pw=changes.get("pw"))
    teamdb.audit(u["username"], "user.update", target=username, detail={k: ("(changed)" if k == "pw" else v) for k, v in changes.items()})
    return {"ok": True}

# ---------------- team cases ----------------
def _case_access(case_id, u, need):
    """need: view | edit | own"""
    role = teamdb.case_role(case_id, u["username"], is_admin(u))
    if role is None: raise HTTPException(404, "case not found or not shared with you")
    if need == "edit" and (role == "viewer" or u["role"] == "viewer"): raise HTTPException(403, "read-only access to this case")
    if need == "own" and role != "owner": raise HTTPException(403, "only a case owner or an admin can do this")
    return role

@router.get("/cases")
async def cases_list(request: Request):
    u = me(request)
    return {"cases": teamdb.list_cases(u["username"], is_admin(u)), **teamdb.storage_info()}

@router.post("/cases")
async def cases_create(request: Request):
    u = me(request)
    if u["role"] == "viewer": raise HTTPException(403, "viewers cannot create team cases")
    raw = await request.body()
    if len(raw) > MAX_CASE_BYTES: raise HTTPException(413, "case too large")
    b = json.loads(raw or b"{}")
    data = b.get("data")
    if not isinstance(data, dict): raise HTTPException(400, "data (the case JSON) required")
    name = str(b.get("name") or data.get("name") or "Untitled case")[:200]
    cid = "tc_" + secrets.token_hex(8)
    teamdb.create_case(cid, name, data, u["username"])
    teamdb.audit(u["username"], "case.create", case_id=cid, target=name)
    return {"ok": True, "id": cid, "version": 1}

@router.get("/cases/{cid}")
async def cases_get(cid: str, request: Request):
    u = me(request)
    role = _case_access(cid, u, "view")
    c = teamdb.get_case(cid)
    if not c: raise HTTPException(404, "case not found")
    teamdb.audit(u["username"], "case.open", case_id=cid)
    return {**c, "my_role": role}

@router.put("/cases/{cid}")
async def cases_put(cid: str, request: Request):
    u = me(request)
    _case_access(cid, u, "edit")
    raw = await request.body()
    if len(raw) > MAX_CASE_BYTES: raise HTTPException(413, "case too large")
    b = json.loads(raw or b"{}")
    data = b.get("data")
    if not isinstance(data, dict): raise HTTPException(400, "data (the case JSON) required")
    cur = teamdb.get_case(cid)
    name = str(b.get("name") or cur["name"])[:200]
    v = teamdb.update_case(cid, name, data, u["username"], b.get("version"))
    if v is None:
        raise HTTPException(409, {"message": "someone else saved this team case since you opened it; reload it before saving", "version": cur["version"],
                                  "updated_by": cur["updated_by"]})
    teamdb.audit(u["username"], "case.update", case_id=cid, target=name, detail={"version": v})
    return {"ok": True, "version": v}

@router.delete("/cases/{cid}")
async def cases_delete(cid: str, request: Request):
    u = me(request)
    _case_access(cid, u, "own")
    teamdb.delete_case(cid)
    teamdb.audit(u["username"], "case.delete", case_id=cid)
    return {"ok": True}

# ---------------- membership ----------------
@router.get("/cases/{cid}/members")
async def members_get(cid: str, request: Request):
    u = me(request)
    _case_access(cid, u, "view")
    return {"members": teamdb.members(cid)}

@router.put("/cases/{cid}/members/{username}")
async def members_set(cid: str, username: str, request: Request):
    u = me(request)
    _case_access(cid, u, "own")
    b = await request.json(); role = b.get("role") or "viewer"
    if role not in teamdb.CASE_ROLES: raise HTTPException(400, f"case role must be one of {teamdb.CASE_ROLES}")
    if not _known_user(username): raise HTTPException(404, "no such user (an admin must create the login first)")
    owners = [m for m in teamdb.members(cid) if m["role"] == "owner"]
    if role != "owner" and len(owners) == 1 and owners[0]["username"] == username: raise HTTPException(400, "a case needs at least one owner")
    teamdb.set_member(cid, username, role, u["username"])
    teamdb.audit(u["username"], "member.set", case_id=cid, target=username, detail={"role": role})
    return {"ok": True, "members": teamdb.members(cid)}

@router.delete("/cases/{cid}/members/{username}")
async def members_remove(cid: str, username: str, request: Request):
    u = me(request)
    _case_access(cid, u, "own")
    owners = [m for m in teamdb.members(cid) if m["role"] == "owner"]
    if len(owners) == 1 and owners[0]["username"] == username: raise HTTPException(400, "a case needs at least one owner")
    teamdb.remove_member(cid, username)
    teamdb.audit(u["username"], "member.remove", case_id=cid, target=username)
    return {"ok": True, "members": teamdb.members(cid)}

# ---------------- audit ----------------
@router.get("/audit")
async def audit_get(request: Request, case_id: str | None = None):
    u = me(request)
    if case_id: _case_access(case_id, u, "view")
    elif not is_admin(u): raise HTTPException(403, "admin only (pass case_id for a case you are a member of)")
    return {"entries": teamdb.audit_list(case_id), "verify": teamdb.audit_verify()}
