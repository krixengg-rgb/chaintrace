"""ChainTrace v39 item 5: multi-user team cases with logins - storage layer.

DATABASE_URL (postgres:// or postgresql://) -> Postgres (persistent, needs the pure-Python driver pg8000).
Otherwise -> SQLite file (CHAINTRACE_TEAM_DB, default data/team.sqlite). On Render's free tier the disk is ephemeral, so SQLite data is
lost on every restart / redeploy; the UI shows a banner saying so.

Tables: team_users (logins created by an admin; the bootstrap admin from CHAINTRACE_USER / CHAINTRACE_PASSWORD is not stored),
team_cases (server-side copies of cases shared with a team), team_members (case membership + case role), team_audit (append-only,
SHA-256 hash-chained, every entry attributed to the signed-in user).
Passwords are stored only as PBKDF2-HMAC-SHA256 hashes with a random salt. No public sign-up."""
import hashlib, hmac, json, os, secrets, sqlite3, threading, time
from urllib.parse import urlparse, unquote

H = os.path.dirname(os.path.abspath(__file__))
ITER = 240_000
GLOBAL_ROLES = ("admin", "investigator", "viewer")
CASE_ROLES = ("owner", "editor", "viewer")
ZERO = "0" * 64

def _env(name):
    v = os.environ.get(name)
    if v: return v
    f = os.path.join(H, ".env")
    if os.path.exists(f):
        for l in open(f):
            if "=" in l:
                k, val = l.strip().split("=", 1)
                if k == name: return val
    return None

DATABASE_URL = (_env("DATABASE_URL") or "").strip()
KIND = "postgres" if DATABASE_URL.startswith(("postgres://", "postgresql://")) else "sqlite"
SQLITE_PATH = _env("CHAINTRACE_TEAM_DB") or os.path.join(H, "data", "team.sqlite")
_lock = threading.RLock()
_conn = None
_init_error = None

def storage_info():
    return {"storage": KIND, "ephemeral": KIND == "sqlite",
            "note": ("Team data is stored in SQLite on this server's disk. On Render's free tier that disk is wiped on every restart or redeploy: "
                     "team users, team cases and the team audit log will be lost. Set DATABASE_URL to a Postgres database to keep them."
                     if KIND == "sqlite" else "Team data is stored in Postgres (DATABASE_URL)."),
            "error": _init_error}

# ---------------- connection / SQL dialect ----------------
def _connect():
    global _conn, _init_error
    if _conn is not None: return _conn
    if KIND == "postgres":
        try:
            import pg8000.dbapi as pg
        except ImportError:
            _init_error = "DATABASE_URL is set but the Postgres driver (pg8000) is not installed"; raise RuntimeError(_init_error)
        u = urlparse(DATABASE_URL)
        kw = dict(user=unquote(u.username or ""), password=unquote(u.password or ""), host=u.hostname, port=u.port or 5432,
                  database=(u.path or "/").lstrip("/") or None)
        if "sslmode=disable" not in (u.query or "") and u.hostname not in ("localhost", "127.0.0.1"):
            import ssl
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            kw["ssl_context"] = ctx
        _conn = pg.connect(**kw)
    else:
        os.makedirs(os.path.dirname(SQLITE_PATH), exist_ok=True)
        _conn = sqlite3.connect(SQLITE_PATH, check_same_thread=False, timeout=15)
        _conn.execute("PRAGMA journal_mode=WAL")
    _schema(_conn)
    return _conn

def _q(sql):
    return sql.replace("?", "%s") if KIND == "postgres" else sql

def execute(sql, args=()):
    with _lock:
        c = _connect(); cur = c.cursor()
        cur.execute(_q(sql), tuple(args))
        rows = cur.fetchall() if cur.description else []
        cols = [d[0] for d in cur.description] if cur.description else []
        c.commit()
        return [dict(zip(cols, r)) for r in rows]

def _schema(c):
    cur = c.cursor()
    for sql in (
        "CREATE TABLE IF NOT EXISTS team_users (username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL, role TEXT NOT NULL, display_name TEXT, "
        "disabled INTEGER NOT NULL DEFAULT 0, created BIGINT NOT NULL, created_by TEXT)",
        "CREATE TABLE IF NOT EXISTS team_cases (id TEXT PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL, created BIGINT NOT NULL, "
        "updated BIGINT NOT NULL, updated_by TEXT, version INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE IF NOT EXISTS team_members (case_id TEXT NOT NULL, username TEXT NOT NULL, role TEXT NOT NULL, added BIGINT NOT NULL, "
        "added_by TEXT, PRIMARY KEY (case_id, username))",
        "CREATE TABLE IF NOT EXISTS team_audit (seq INTEGER PRIMARY KEY, t BIGINT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, "
        "case_id TEXT, target TEXT, detail TEXT, prev TEXT NOT NULL, h TEXT NOT NULL)",
    ):
        cur.execute(sql)
    c.commit()

# ---------------- passwords ----------------
def hash_password(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER)
    return f"pbkdf2_sha256${ITER}${salt.hex()}${dk.hex()}"

def verify_password(pw, stored):
    try:
        algo, it, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256": return False
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it)).hex(), dk)
    except Exception: return False

# ---------------- users ----------------
def get_user(username):
    r = execute("SELECT username, pw_hash, role, display_name, disabled, created, created_by FROM team_users WHERE username=?", (username,))
    return r[0] if r else None

def list_users():
    return execute("SELECT username, role, display_name, disabled, created, created_by FROM team_users ORDER BY created")

def create_user(username, pw, role, created_by, display_name=None):
    execute("INSERT INTO team_users (username, pw_hash, role, display_name, disabled, created, created_by) VALUES (?,?,?,?,0,?,?)",
            (username, hash_password(pw), role, display_name, int(time.time()), created_by))

def delete_user(username):
    execute("DELETE FROM team_members WHERE username=?", (username,))
    execute("DELETE FROM team_users WHERE username=?", (username,))

def update_user(username, role=None, disabled=None, pw=None):
    if role is not None: execute("UPDATE team_users SET role=? WHERE username=?", (role, username))
    if disabled is not None: execute("UPDATE team_users SET disabled=? WHERE username=?", (1 if disabled else 0, username))
    if pw is not None: execute("UPDATE team_users SET pw_hash=? WHERE username=?", (hash_password(pw), username))

# ---------------- cases + membership ----------------
def case_role(case_id, username, is_admin=False):
    if is_admin: return "owner"
    r = execute("SELECT role FROM team_members WHERE case_id=? AND username=?", (case_id, username))
    return r[0]["role"] if r else None

def list_cases(username, is_admin=False):
    if is_admin:
        rows = execute("SELECT c.id, c.name, c.created, c.updated, c.updated_by, c.version FROM team_cases c ORDER BY c.updated DESC")
    else:
        rows = execute("SELECT c.id, c.name, c.created, c.updated, c.updated_by, c.version FROM team_cases c JOIN team_members m ON m.case_id=c.id "
                       "WHERE m.username=? ORDER BY c.updated DESC", (username,))
    for r in rows:
        r["members"] = members(r["id"])
        r["my_role"] = "owner" if is_admin else next((m["role"] for m in r["members"] if m["username"] == username), None)
    return rows

def get_case(case_id):
    r = execute("SELECT id, name, data, created, updated, updated_by, version FROM team_cases WHERE id=?", (case_id,))
    if not r: return None
    c = r[0]; c["data"] = json.loads(c["data"]); c["members"] = members(case_id)
    return c

def members(case_id):
    return execute("SELECT username, role, added, added_by FROM team_members WHERE case_id=? ORDER BY added", (case_id,))

def create_case(case_id, name, data, owner):
    now = int(time.time())
    execute("INSERT INTO team_cases (id, name, data, created, updated, updated_by, version) VALUES (?,?,?,?,?,?,1)",
            (case_id, name, json.dumps(data, ensure_ascii=False), now, now, owner))
    execute("INSERT INTO team_members (case_id, username, role, added, added_by) VALUES (?,?,?,?,?)", (case_id, owner, "owner", now, owner))

def update_case(case_id, name, data, by, expected_version=None):
    """returns new version, or None on version conflict"""
    with _lock:
        cur = execute("SELECT version FROM team_cases WHERE id=?", (case_id,))
        if not cur: return None
        v = cur[0]["version"]
        if expected_version is not None and int(expected_version) != v: return None
        execute("UPDATE team_cases SET name=?, data=?, updated=?, updated_by=?, version=? WHERE id=?",
                (name, json.dumps(data, ensure_ascii=False), int(time.time()), by, v + 1, case_id))
        return v + 1

def delete_case(case_id):
    execute("DELETE FROM team_members WHERE case_id=?", (case_id,))
    execute("DELETE FROM team_cases WHERE id=?", (case_id,))

def set_member(case_id, username, role, by):
    if execute("SELECT 1 FROM team_members WHERE case_id=? AND username=?", (case_id, username)):
        execute("UPDATE team_members SET role=? WHERE case_id=? AND username=?", (role, case_id, username))
    else:
        execute("INSERT INTO team_members (case_id, username, role, added, added_by) VALUES (?,?,?,?,?)", (case_id, username, role, int(time.time()), by))

def remove_member(case_id, username):
    execute("DELETE FROM team_members WHERE case_id=? AND username=?", (case_id, username))

# ---------------- audit (append-only hash chain, attributed to the signed-in user) ----------------
def _ahash(e):
    s = json.dumps([e["seq"], e["t"], e["actor"], e["action"], e.get("case_id"), e.get("target"), e.get("detail"), e["prev"]],
                   ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()

def audit(actor, action, case_id=None, target=None, detail=None):
    with _lock:
        last = execute("SELECT seq, h FROM team_audit ORDER BY seq DESC LIMIT 1")
        seq = (last[0]["seq"] + 1) if last else 1
        prev = last[0]["h"] if last else ZERO
        e = {"seq": seq, "t": int(time.time()), "actor": actor, "action": action, "case_id": case_id, "target": target,
             "detail": json.dumps(detail, ensure_ascii=False)[:2000] if isinstance(detail, (dict, list)) else (str(detail)[:2000] if detail is not None else None),
             "prev": prev}
        e["h"] = _ahash(e)
        execute("INSERT INTO team_audit (seq, t, actor, action, case_id, target, detail, prev, h) VALUES (?,?,?,?,?,?,?,?,?)",
                (e["seq"], e["t"], e["actor"], e["action"], e["case_id"], e["target"], e["detail"], e["prev"], e["h"]))
        return e

def audit_list(case_id=None, limit=500):
    if case_id:
        return execute("SELECT * FROM team_audit WHERE case_id=? ORDER BY seq DESC LIMIT ?", (case_id, limit))
    return execute("SELECT * FROM team_audit ORDER BY seq DESC LIMIT ?", (limit,))

def audit_verify():
    rows = execute("SELECT * FROM team_audit ORDER BY seq")
    prev = ZERO
    for i, e in enumerate(rows):
        if e["seq"] != i + 1 or e["prev"] != prev: return {"ok": False, "n": len(rows), "at": e["seq"], "why": "sequence/link broken"}
        if _ahash(e) != e["h"]: return {"ok": False, "n": len(rows), "at": e["seq"], "why": "entry altered"}
        prev = e["h"]
    return {"ok": True, "n": len(rows), "head": prev if rows else None}
