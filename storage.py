"""
Storage backends for Potluck Block.

Both classes expose the same methods and return the same shapes:

    create_potluck(p, host)                    -> None
    view(pid, token, admin_token)              -> dict | None
    join(pid, att)                             -> {"id"} | {"error": "not_found"|"guest_limit"}
    update_me(pid, token, fields)              -> {"ok"} | {"error": "forbidden"}
    leave(pid, token)                          -> {"ok"} | {"error": "forbidden"}
    rate(key, limit, seconds)                  -> True if allowed (and counted), False if over the limit
    delete_potluck(pid, admin)                 -> {"ok"} | {"error": "not_found"|"forbidden"}
    remove_attendee(pid, admin, attendee_id)   -> {"ok"} | {"error": "not_found"|"forbidden"|"gone"}
    add_dish(pid, token, dish)                 -> {"id"} | {"error": "not_found"|"forbidden"|"full"|"dish_limit"|"bad_category", "limit"?}
    delete_dish(pid, dish_id, token, admin)    -> {"ok"} | {"error": "not_found"|"forbidden"}
    update_potluck(pid, admin, fields)         -> {"ok"} | {"error": "not_found"|"forbidden"}

* SupabaseStore is used when SUPABASE_URL and SUPABASE_KEY are set (Vercel).
  It calls the bp_* Postgres functions in supabase/schema.sql over HTTPS.
* SQLiteStore is used otherwise (your laptop) and needs no setup.

Everything uses the Python standard library only.
"""

import json
import os
import secrets
import sqlite3
import urllib.error
import urllib.request


class StorageError(Exception):
    pass


GUEST_LIMIT = 150          # attendees per potluck
PARTY_MAX = 12             # people per household
DISH_LIMIT = 3             # dishes per attendee


# --------------------------------------------------------------------------
# Supabase (Postgres via the REST API)
# --------------------------------------------------------------------------

class SupabaseStore:
    name = "supabase"

    def __init__(self, url, key):
        self.base = url.rstrip("/") + "/rest/v1/rpc/"
        self.headers = {"apikey": key, "Content-Type": "application/json",
                        "Accept": "application/json"}
        if key.startswith("eyJ"):            # legacy JWT-style anon key
            self.headers["Authorization"] = "Bearer " + key

    def _rpc(self, fn, **args):
        req = urllib.request.Request(self.base + fn, data=json.dumps(args).encode(),
                                     headers=self.headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            raise StorageError(f"Supabase {fn} failed ({e.code}): {detail}")
        except urllib.error.URLError as e:
            raise StorageError(f"Can't reach Supabase: {e.reason}")
        return json.loads(raw) if raw.strip() else None

    def create_potluck(self, p, host):
        self._rpc("bp_create_potluck", p=p, host=host)

    def view(self, pid, token, admin_token):
        return self._rpc("bp_view", pid=pid, tok=token or "", adm=admin_token or "")

    def rate(self, key, limit, seconds):
        return bool(self._rpc("bp_rate", k=key, lim=limit, secs=seconds))

    def delete_potluck(self, pid, admin_token):
        return self._rpc("bp_delete_potluck", pid=pid, adm=admin_token or "")

    def join(self, pid, att):
        return self._rpc("bp_join", pid=pid, att=att)

    def update_me(self, pid, token, fields):
        return self._rpc("bp_update_me", pid=pid, tok=token or "", f=fields)

    def leave(self, pid, token):
        return self._rpc("bp_leave", pid=pid, tok=token or "")

    def remove_attendee(self, pid, admin_token, attendee_id):
        return self._rpc("bp_remove_attendee", pid=pid, adm=admin_token or "", aid=attendee_id)

    def add_dish(self, pid, token, dish):
        return self._rpc("bp_add_dish", pid=pid, tok=token or "", d=dish)

    def delete_dish(self, pid, dish_id, token, admin_token):
        return self._rpc("bp_delete_dish", pid=pid, did=dish_id, tok=token or "",
                         adm=admin_token or "")

    def update_potluck(self, pid, admin_token, fields):
        return self._rpc("bp_update_potluck", pid=pid, adm=admin_token or "", f=fields)


# --------------------------------------------------------------------------
# SQLite (local development)
# --------------------------------------------------------------------------

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS potlucks (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, date TEXT, time TEXT, location TEXT,
    description TEXT, host_name TEXT, admin_token TEXT NOT NULL, slots TEXT NOT NULL, tz TEXT,
    created_at REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE TABLE IF NOT EXISTS attendees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    potluck_id TEXT NOT NULL REFERENCES potlucks(id) ON DELETE CASCADE,
    name TEXT NOT NULL, unit TEXT, party_size INTEGER NOT NULL DEFAULT 1,
    needs TEXT NOT NULL DEFAULT '[]', token TEXT NOT NULL UNIQUE,
    is_host INTEGER NOT NULL DEFAULT 0,
    needs_private INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE TABLE IF NOT EXISTS dishes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    potluck_id TEXT NOT NULL REFERENCES potlucks(id) ON DELETE CASCADE,
    attendee_id INTEGER NOT NULL REFERENCES attendees(id) ON DELETE CASCADE,
    name TEXT NOT NULL, category TEXT NOT NULL, diet TEXT NOT NULL DEFAULT '[]',
    contains TEXT, serves INTEGER,
    created_at REAL NOT NULL DEFAULT (strftime('%s','now'))
);
CREATE INDEX IF NOT EXISTS idx_att_potluck ON attendees(potluck_id);
CREATE TABLE IF NOT EXISTS rate_hits (key TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_rate ON rate_hits(key, at);
CREATE INDEX IF NOT EXISTS idx_dish_potluck ON dishes(potluck_id);
"""


def _eq(a, b):
    return bool(a) and bool(b) and secrets.compare_digest(str(a), str(b))


class SQLiteStore:
    name = "sqlite"

    def __init__(self, path):
        self.path = path
        conn = self._conn()
        conn.executescript(SQLITE_SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(attendees)")}
        if "is_host" not in cols:   # databases made by older versions
            conn.execute("ALTER TABLE attendees ADD COLUMN is_host INTEGER NOT NULL DEFAULT 0")
        if "needs_private" not in cols:
            conn.execute("ALTER TABLE attendees ADD COLUMN needs_private INTEGER NOT NULL DEFAULT 0")
        pcols = {r[1] for r in conn.execute("PRAGMA table_info(potlucks)")}
        if "tz" not in pcols:
            conn.execute("ALTER TABLE potlucks ADD COLUMN tz TEXT")
        conn.close()

    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @staticmethod
    def _name_taken(conn, pid, name, except_id=None):
        rows = conn.execute("SELECT id, name FROM attendees WHERE potluck_id = ?", (pid,)).fetchall()
        return any(r["name"].casefold() == name.casefold() and r["id"] != except_id for r in rows)

    def rate(self, key, limit, seconds):
        import time as _t
        now = _t.time()
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM rate_hits WHERE key = ? AND at < ?", (key, now - seconds))
            n = conn.execute("SELECT COUNT(*) FROM rate_hits WHERE key = ?", (key,)).fetchone()[0]
            if n >= limit:
                conn.execute("COMMIT")
                return False
            conn.execute("INSERT INTO rate_hits (key, at) VALUES (?, ?)", (key, now))
            conn.execute("COMMIT")
            return True
        finally:
            conn.close()

    def delete_potluck(self, pid, admin_token):
        conn = self._conn()
        try:
            pl = conn.execute("SELECT admin_token FROM potlucks WHERE id = ?", (pid,)).fetchone()
            if not pl:
                return {"error": "not_found"}
            if not _eq(admin_token, pl["admin_token"]):
                return {"error": "forbidden"}
            conn.execute("DELETE FROM potlucks WHERE id = ?", (pid,))
            return {"ok": True}
        finally:
            conn.close()

    def _me(self, conn, pid, token):
        if not token:
            return None
        return conn.execute("SELECT * FROM attendees WHERE potluck_id = ? AND token = ?",
                            (pid, token)).fetchone()

    def create_potluck(self, p, host):
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO potlucks (id, title, date, time, location, description, host_name,"
                " admin_token, slots, tz) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (p["id"], p["title"], p["date"], p["time"], p["location"], p["description"],
                 p["host_name"], p["admin_token"], json.dumps(p["slots"]), p.get("tz") or ""))
            conn.execute(
                "INSERT INTO attendees (potluck_id, name, unit, party_size, needs, token, is_host,"
                " needs_private) VALUES (?,?,?,?,?,?,1,?)",
                (p["id"], host["name"], host["unit"], host["party_size"],
                 json.dumps(host["needs"]), host["token"], int(bool(host.get("needs_private")))))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def view(self, pid, token, admin_token):
        conn = self._conn()
        try:
            pl = conn.execute("SELECT * FROM potlucks WHERE id = ?", (pid,)).fetchone()
            if not pl:
                return None
            me = self._me(conn, pid, token)
            atts = conn.execute("SELECT * FROM attendees WHERE potluck_id = ? ORDER BY id",
                                (pid,)).fetchall()
            dishes = conn.execute("SELECT * FROM dishes WHERE potluck_id = ? ORDER BY id",
                                  (pid,)).fetchall()
            needs = sorted(
                ({"party_size": a["party_size"], "needs": json.loads(a["needs"]),
                  "private": bool(a["needs_private"])}
                 for a in atts if json.loads(a["needs"])),
                key=lambda n: (json.dumps(n["needs"]), n["party_size"]))
            return {
                "potluck": {k: pl[k] for k in ("id", "title", "date", "time", "location",
                                               "description", "host_name", "created_at", "tz")}
                           | {"slots": json.loads(pl["slots"])},
                "is_admin": _eq(admin_token, pl["admin_token"]),
                "me": ({"id": me["id"], "name": me["name"], "unit": me["unit"],
                        "party_size": me["party_size"], "needs": json.loads(me["needs"]),
                        "needs_private": bool(me["needs_private"])}
                       if me else None),
                "attendees": [{"id": a["id"], "name": a["name"], "unit": a["unit"],
                               "party_size": a["party_size"], "is_host": bool(a["is_host"])}
                              for a in atts],
                "needs": needs,
                "dishes": [{"id": d["id"], "attendee_id": d["attendee_id"], "name": d["name"],
                            "category": d["category"], "diet": json.loads(d["diet"]),
                            "contains": d["contains"], "serves": d["serves"]} for d in dishes],
            }
        finally:
            conn.close()

    def join(self, pid, att):
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM potlucks WHERE id = ?", (pid,)).fetchone():
                conn.execute("ROLLBACK")
                return {"error": "not_found"}
            n = conn.execute("SELECT COUNT(*) FROM attendees WHERE potluck_id = ?", (pid,)).fetchone()[0]
            if n >= GUEST_LIMIT:
                conn.execute("ROLLBACK")
                return {"error": "guest_limit"}
            if self._name_taken(conn, pid, att["name"]):
                conn.execute("ROLLBACK")
                return {"error": "name_taken"}
            cur = conn.execute(
                "INSERT INTO attendees (potluck_id, name, unit, party_size, needs, token, needs_private)"
                " VALUES (?,?,?,?,?,?,?)",
                (pid, att["name"], att["unit"], att["party_size"], json.dumps(att["needs"]),
                 att["token"], int(bool(att.get("needs_private")))))
            conn.execute("COMMIT")
            return {"id": cur.lastrowid}
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def remove_attendee(self, pid, admin_token, attendee_id):
        conn = self._conn()
        try:
            pl = conn.execute("SELECT admin_token FROM potlucks WHERE id = ?", (pid,)).fetchone()
            if not pl:
                return {"error": "not_found"}
            if not _eq(admin_token, pl["admin_token"]):
                return {"error": "forbidden"}
            cur = conn.execute("DELETE FROM attendees WHERE id = ? AND potluck_id = ? AND is_host = 0",
                               (attendee_id, pid))
            return {"ok": True} if cur.rowcount else {"error": "gone"}
        finally:
            conn.close()

    def update_me(self, pid, token, f):
        conn = self._conn()
        try:
            me = self._me(conn, pid, token)
            if not me:
                return {"error": "forbidden"}
            if self._name_taken(conn, pid, f["name"], except_id=me["id"]):
                return {"error": "name_taken"}
            conn.execute("UPDATE attendees SET name=?, unit=?, party_size=?, needs=?, needs_private=? WHERE id=?",
                         (f["name"], f["unit"], f["party_size"], json.dumps(f["needs"]),
                          int(bool(f.get("needs_private"))), me["id"]))
            return {"ok": True}
        finally:
            conn.close()

    def leave(self, pid, token):
        conn = self._conn()
        try:
            me = self._me(conn, pid, token)
            if not me:
                return {"error": "forbidden"}
            conn.execute("DELETE FROM attendees WHERE id = ?", (me["id"],))
            return {"ok": True}
        finally:
            conn.close()

    def add_dish(self, pid, token, d):
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")   # lock so two neighbors can't grab the last spot
            pl = conn.execute("SELECT slots FROM potlucks WHERE id = ?", (pid,)).fetchone()
            if not pl:
                conn.execute("ROLLBACK")
                return {"error": "not_found"}
            me = self._me(conn, pid, token)
            if not me:
                conn.execute("ROLLBACK")
                return {"error": "forbidden"}
            if d["category"] not in ("main", "side", "dessert", "drink", "supplies"):
                conn.execute("ROLLBACK")
                return {"error": "bad_category"}
            mine = conn.execute("SELECT COUNT(*) FROM dishes WHERE attendee_id = ?",
                                (me["id"],)).fetchone()[0]
            if mine >= DISH_LIMIT:
                conn.execute("ROLLBACK")
                return {"error": "dish_limit", "limit": DISH_LIMIT}
            limit = json.loads(pl["slots"]).get(d["category"], 0)
            taken = conn.execute("SELECT COUNT(*) FROM dishes WHERE potluck_id = ? AND category = ?",
                                 (pid, d["category"])).fetchone()[0]
            if taken >= limit:
                conn.execute("ROLLBACK")
                return {"error": "full", "limit": limit}
            cur = conn.execute(
                "INSERT INTO dishes (potluck_id, attendee_id, name, category, diet, contains, serves)"
                " VALUES (?,?,?,?,?,?,?)",
                (pid, me["id"], d["name"], d["category"], json.dumps(d["diet"]),
                 d["contains"], d["serves"]))
            conn.execute("COMMIT")
            return {"id": cur.lastrowid}
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def delete_dish(self, pid, dish_id, token, admin_token):
        conn = self._conn()
        try:
            row = conn.execute("SELECT attendee_id FROM dishes WHERE id = ? AND potluck_id = ?",
                               (dish_id, pid)).fetchone()
            if not row:
                return {"error": "not_found"}
            pl = conn.execute("SELECT admin_token FROM potlucks WHERE id = ?", (pid,)).fetchone()
            me = self._me(conn, pid, token)
            if not (_eq(admin_token, pl["admin_token"]) or (me and me["id"] == row["attendee_id"])):
                return {"error": "forbidden"}
            conn.execute("DELETE FROM dishes WHERE id = ?", (dish_id,))
            return {"ok": True}
        finally:
            conn.close()

    def update_potluck(self, pid, admin_token, f):
        conn = self._conn()
        try:
            pl = conn.execute("SELECT admin_token FROM potlucks WHERE id = ?", (pid,)).fetchone()
            if not pl:
                return {"error": "not_found"}
            if not _eq(admin_token, pl["admin_token"]):
                return {"error": "forbidden"}
            fields = dict(f)
            if "slots" in fields:
                fields["slots"] = json.dumps(fields["slots"])
            if fields:
                sets = ", ".join(f"{k} = ?" for k in fields)   # keys are whitelisted in app.py
                conn.execute(f"UPDATE potlucks SET {sets} WHERE id = ?", (*fields.values(), pid))
            return {"ok": True}
        finally:
            conn.close()


def make_store(base_dir):
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY")
    if url and key:
        return SupabaseStore(url, key)
    if os.environ.get("VERCEL"):
        raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set on Vercel "
                           "(the filesystem there is read-only, so SQLite can't be used).")
    return SQLiteStore(os.environ.get("POTLUCK_DB", os.path.join(base_dir, "potluck.db")))
