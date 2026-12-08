# Team cases with logins (v39, item 5)

ChainTrace can share cases between several investigators on the server, with a login per person.

## Sign-in
- The site still uses HTTP Basic authentication (the browser's sign-in prompt).
- **Bootstrap admin:** `CHAINTRACE_USER` / `CHAINTRACE_PASSWORD` (environment variables, unchanged). The bootstrap admin is always an admin
  and is not stored in the database.
- **Team users:** created by an admin (Team panel → Users, or `POST /api/team/users`). They sign in at the same browser prompt with their
  own username and password. There is no public sign-up.
- Passwords are stored only as PBKDF2-HMAC-SHA256 hashes (random salt, 240,000 iterations). A team user cannot be given the bootstrap
  admin's username, and team passwords must be at least 12 characters and different from the bootstrap password.

## Roles
Global role (per user):
| Role | Can |
|---|---|
| admin | manage users, see and manage every team case, read the whole team audit log |
| investigator | create team cases, edit team cases where they are owner/editor |
| viewer | read team cases shared with them; cannot create or edit |

Case role (per case membership):
| Role | Can |
|---|---|
| owner | edit, share (add/remove members, change case roles), delete the case |
| editor | edit and save the case |
| viewer | open the case read-only |

A global admin counts as owner of every team case. A case always keeps at least one owner.

## Saving and conflicts
Each team case has a `version`. A save sends the version that was opened; if someone else saved in the meantime the server answers
409 and the user is asked to reload before saving, so edits are not silently overwritten.

## Database: how to switch it on
- **Postgres (persistent):** set the environment variable `DATABASE_URL` to a Postgres connection URL
  (`postgresql://user:password@host:5432/dbname`). On Render: create a Render Postgres instance (or use another provider), copy its
  internal connection URL into the web service's environment as `DATABASE_URL`, and redeploy. The driver is `pg8000` (pure Python, in
  `requirements.txt`). Tables are created automatically on first use. TLS is used for non-local hosts.
  **Note:** Render's free Postgres database expires after 30 days (it is then deleted unless upgraded to a paid plan). For a free database that
  does not expire after 30 days, a free-tier hosted Postgres such as **Neon** or **Supabase** is recommended: create a project there, copy its
  Postgres connection string into `DATABASE_URL`, and redeploy. (Nothing has been signed up for; this is only a recommendation.)
- **SQLite (default, not persistent on Render free):** if `DATABASE_URL` is not set, data goes to `data/team.sqlite`
  (override with `CHAINTRACE_TEAM_DB`). On Render's free tier the disk is wiped on every restart or redeploy, so team users, team cases and
  the team audit log are **lost**. The Team panel shows a banner saying this.

## Audit
Every team action (user created/updated, case created/opened/saved/deleted, member added/changed/removed) is appended to `team_audit`
with the signed-in username, time, case and target. Entries are SHA-256 hash-chained; `GET /api/team/audit` returns the entries and a
verification result.

## API
| Method | Path | Who |
|---|---|---|
| GET | /api/team/me | any signed-in user (includes storage type + banner note) |
| GET / POST | /api/team/users | admin |
| PATCH | /api/team/users/{username} | admin (role, disabled, password) |
| GET / POST | /api/team/cases | members / investigators+admins |
| GET / PUT / DELETE | /api/team/cases/{id} | members (PUT: editor+; DELETE: owner) |
| GET | /api/team/cases/{id}/members | members |
| PUT / DELETE | /api/team/cases/{id}/members/{username} | case owner or admin |
| GET | /api/team/audit?case_id= | admin, or members of that case |

## Limitations
- Logins use the browser's Basic-auth prompt; there is no separate login page, password reset email or 2FA. To switch user, sign out of
  the browser's cached credentials (close the browser) or use a private window.
- Local cases in the browser (IndexedDB) are unchanged and private to that browser; "Upload to team" copies a local case to the server.
- SQLite storage is lost on restart on Render free tier (see above).
