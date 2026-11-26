"""
Block Potluck — a neighborhood potluck planner.

Anyone can start a potluck; neighbors join with a link (no accounts), sign up
for dishes, and the app keeps the menu balanced:
  * course slots (mains / sides / desserts / drinks / supplies) can't overfill
  * near-duplicate dishes ("Mac n cheese" vs "Mac & Cheese") get flagged
  * dietary needs are tracked anonymously and the app suggests what to bring

Pure Python standard library + SQLite. No pip installs needed.

Run locally:   python3 app.py            (then open http://localhost:8000)
Demo data:     python3 app.py --seed
WSGI hosts:    import `application` from this file (PythonAnywhere, gunicorn...)
"""

import difflib
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import time
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_PATH = os.environ.get("POTLUCK_DB", os.path.join(BASE_DIR, "potluck.db"))

CATEGORIES = ["main", "side", "dessert", "drink", "supplies"]
CATEGORY_LABELS = {
    "main": "main", "side": "side", "dessert": "dessert",
    "drink": "drink", "supplies": "supplies item",
}
FOOD_CATEGORIES = {"main", "side", "dessert"}
DEFAULT_SLOTS = {"main": 4, "side": 4, "dessert": 3, "drink": 3, "supplies": 2}
DIETS = ["vegetarian", "vegan", "gluten-free", "dairy-free", "nut-free", "halal"]
# A dish tagged with the key also satisfies each need in the list.
DIET_IMPLIES = {"vegan": ["vegetarian", "dairy-free"]}
MAX_BODY = 32 * 1024


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS potlucks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    date TEXT,
    time TEXT,
    location TEXT,
    description TEXT,
    host_name TEXT,
    admin_token TEXT NOT NULL,
    slots TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS attendees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    potluck_id TEXT NOT NULL REFERENCES potlucks(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    unit TEXT,
    party_size INTEGER NOT NULL DEFAULT 1,
    needs TEXT NOT NULL DEFAULT '[]',
    token TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS dishes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    potluck_id TEXT NOT NULL REFERENCES potlucks(id) ON DELETE CASCADE,
    attendee_id INTEGER NOT NULL REFERENCES attendees(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    diet TEXT NOT NULL DEFAULT '[]',
    contains TEXT,
    serves INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_att_potluck ON attendees(potluck_id);
CREATE INDEX IF NOT EXISTS idx_dish_potluck ON dishes(potluck_id);
"""


def db():
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = db()
    conn.executescript(SCHEMA)
    conn.close()


# --------------------------------------------------------------------------
# Duplicate-dish detection
# --------------------------------------------------------------------------

STOP_WORDS = {
    "a", "an", "the", "and", "of", "with", "my", "our", "some", "homemade",
    "home", "made", "famous", "classic", "fresh", "easy", "best", "mom", "moms",
    "grandma", "grandmas", "dad", "dads", "style", "big", "small", "tray",
    "bowl", "plate", "pan", "dish", "platter", "batch", "special", "favorite",
}
SYNONYMS = {
    "n": "and", "mac": "macaroni", "choc": "chocolate", "bbq": "barbecue",
    "guac": "guacamole", "spag": "spaghetti", "spaghetti": "spaghetti",
    "veggie": "vegetable", "veggies": "vegetable", "veg": "vegetable",
    "potato": "potato", "potatoes": "potato", "tomatoes": "tomato",
    "cupcake": "cupcake", "soda": "soda", "pop": "soda", "lasagne": "lasagna",
}


def dish_tokens(name):
    text = name.lower().replace("&", " and ").replace("'", "").replace("’", "")
    words = re.findall(r"[a-z0-9]+", text)
    out = []
    for w in words:
        w = SYNONYMS.get(w, w)
        if w in STOP_WORDS:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]                # cookies -> cookie, wings -> wing
        if len(w) > 3 and w.endswith("ie"):
            w = w[:-2] + "y"          # brownie(s) -> browny, so both forms match
        out.append(w)
    return out


def dish_similarity(a, b):
    ta, tb = dish_tokens(a), dish_tokens(b)
    if not ta or not tb:
        return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    sa, sb = set(ta), set(tb)
    jaccard = len(sa & sb) / len(sa | sb)
    seq = difflib.SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    score = max(jaccard, seq)
    # "Baked mac & cheese" contains every word of "mac n cheese"
    small, big = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if small <= big and len(small) >= 1 and len(big) - len(small) <= 2:
        score = max(score, 0.8 if len(small) >= 2 else 0.72)
    return score


def find_similar(name, dishes, threshold=0.72):
    matches = []
    for d in dishes:
        s = dish_similarity(name, d["name"])
        if s >= threshold:
            matches.append({"id": d["id"], "name": d["name"],
                            "category": d["category"], "score": round(s, 2)})
    matches.sort(key=lambda m: -m["score"])
    return matches[:3]


# --------------------------------------------------------------------------
# Dietary coverage + suggestions
# --------------------------------------------------------------------------

def expand_diet(tags):
    out = set(tags)
    for t in tags:
        out.update(DIET_IMPLIES.get(t, []))
    return out


def fits(dish_diet, needs):
    return set(needs) <= expand_diet(dish_diet)


def build_summary(potluck, attendees, dishes):
    slots = potluck["slots"]
    filled = {c: 0 for c in CATEGORIES}
    for d in dishes:
        filled[d["category"]] = filled.get(d["category"], 0) + 1

    slot_info = [
        {"category": c, "needed": slots.get(c, 0), "filled": filled.get(c, 0)}
        for c in CATEGORIES if slots.get(c, 0) > 0 or filled.get(c, 0) > 0
    ]

    food = [d for d in dishes if d["category"] in FOOD_CATEGORIES]
    people = sum(a["party_size"] for a in attendees)
    servings = sum((d["serves"] or 0) for d in food)

    # Group households by their exact combination of needs (anonymous).
    groups = {}
    for a in attendees:
        if a["needs"]:
            key = tuple(sorted(a["needs"]))
            g = groups.setdefault(key, {"needs": list(key), "households": 0, "people": 0})
            g["households"] += 1
            g["people"] += a["party_size"]

    coverage = []
    for key, g in groups.items():
        ok_food = [d for d in food if fits(d["diet"], key)]
        ok_mains = [d for d in ok_food if d["category"] == "main"]
        if not ok_mains:
            status = "gap"
        elif len(ok_food) < 3:
            status = "thin"
        else:
            status = "good"
        coverage.append({**g, "dishes": len(ok_food), "mains": len(ok_mains),
                         "status": status})
    order = {"gap": 0, "thin": 1, "good": 2}
    coverage.sort(key=lambda c: (order[c["status"]], -c["people"]))

    # What should the next person bring?
    open_cats = [s for s in slot_info if s["needed"] - s["filled"] > 0]
    open_cats.sort(key=lambda s: (s["filled"] / max(s["needed"], 1), CATEGORIES.index(s["category"])))
    open_names = {s["category"] for s in open_cats}
    suggestions = []
    for c in coverage:
        if c["status"] == "good":
            continue
        want = "main" if c["status"] == "gap" else None
        cat = want if want in open_names else next(
            (s["category"] for s in open_cats if s["category"] in FOOD_CATEGORIES), None)
        if cat:
            label = " + ".join(c["needs"])
            why = (f"{c['households']} household{'s' if c['households'] != 1 else ''} "
                   f"({label}) {'have' if c['households'] != 1 else 'has'} "
                   f"{'no main yet' if c['status'] == 'gap' else 'only ' + str(c['dishes']) + ' dish' + ('es' if c['dishes'] != 1 else '') + ' to eat'}")
            suggestions.append({"category": cat, "diet": c["needs"],
                                "text": f"A {label} {CATEGORY_LABELS[cat]}", "why": why})
    for s in open_cats:
        if len(suggestions) >= 3:
            break
        if any(x["category"] == s["category"] and not x["diet"] for x in suggestions):
            continue
        left = s["needed"] - s["filled"]
        suggestions.append({"category": s["category"], "diet": [],
                            "text": f"A {CATEGORY_LABELS[s['category']]}",
                            "why": f"{left} {s['category']} spot{'s' if left != 1 else ''} still open"})

    return {
        "slots": slot_info,
        "households": len(attendees),
        "people": people,
        "servings": servings,
        "coverage": coverage,
        "suggestions": suggestions[:3],
        "open_spots": sum(max(s["needed"] - s["filled"], 0) for s in slot_info),
    }


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

class HTTPError(Exception):
    def __init__(self, status, error, message, **extra):
        super().__init__(message)
        self.status, self.error, self.message, self.extra = status, error, message, extra


def clean_str(value, field, max_len, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise HTTPError(400, "bad_request", f"{field} must be text")
    value = " ".join(value.split())[:max_len]
    if required and not value:
        raise HTTPError(400, "bad_request", f"{field} is required")
    return value


def clean_int(value, field, lo, hi, default=None):
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise HTTPError(400, "bad_request", f"{field} must be a number")
    return max(lo, min(hi, n))


def clean_diets(value):
    if not isinstance(value, list):
        return []
    return [d for d in DIETS if d in value]


def clean_slots(value):
    if not isinstance(value, dict):
        return dict(DEFAULT_SLOTS)
    return {c: clean_int(value.get(c), c, 0, 30, 0) for c in CATEGORIES}


def load_potluck(conn, pid):
    row = conn.execute("SELECT * FROM potlucks WHERE id = ?", (pid,)).fetchone()
    if not row:
        raise HTTPError(404, "not_found", "That potluck doesn't exist (check the link).")
    p = dict(row)
    p["slots"] = json.loads(p["slots"])
    return p


def load_attendees(conn, pid):
    rows = conn.execute("SELECT * FROM attendees WHERE potluck_id = ? ORDER BY id", (pid,)).fetchall()
    out = []
    for r in rows:
        a = dict(r)
        a["needs"] = json.loads(a["needs"])
        out.append(a)
    return out


def load_dishes(conn, pid):
    rows = conn.execute("SELECT * FROM dishes WHERE potluck_id = ? ORDER BY id", (pid,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["diet"] = json.loads(d["diet"])
        out.append(d)
    return out


def who(conn, pid, token):
    """Return (attendee_or_None, is_admin) for a request token."""
    if not token:
        return None, False
    p = conn.execute("SELECT admin_token FROM potlucks WHERE id = ?", (pid,)).fetchone()
    is_admin = bool(p and secrets.compare_digest(p["admin_token"], token))
    row = conn.execute("SELECT * FROM attendees WHERE potluck_id = ? AND token = ?",
                       (pid, token)).fetchone()
    att = None
    if row:
        att = dict(row)
        att["needs"] = json.loads(att["needs"])
    return att, is_admin


def public_view(conn, pid, token=None, admin_token=None):
    p = load_potluck(conn, pid)
    attendees = load_attendees(conn, pid)
    dishes = load_dishes(conn, pid)
    me, _ = who(conn, pid, token)
    is_admin = bool(admin_token and secrets.compare_digest(p["admin_token"], admin_token))
    by_id = {a["id"]: a for a in attendees}
    return {
        "potluck": {k: p[k] for k in ("id", "title", "date", "time", "location",
                                      "description", "host_name", "slots", "created_at")},
        "attendees": [{"id": a["id"], "name": a["name"], "unit": a["unit"],
                       "party_size": a["party_size"]} for a in attendees],
        "dishes": [{
            "id": d["id"], "name": d["name"], "category": d["category"],
            "diet": d["diet"], "contains": d["contains"], "serves": d["serves"],
            "by": by_id[d["attendee_id"]]["name"] if d["attendee_id"] in by_id else "?",
            "by_unit": by_id[d["attendee_id"]]["unit"] if d["attendee_id"] in by_id else "",
            "mine": bool(me and d["attendee_id"] == me["id"]),
        } for d in dishes],
        "summary": build_summary(p, attendees, dishes),
        "me": ({"id": me["id"], "name": me["name"], "unit": me["unit"],
                "party_size": me["party_size"], "needs": me["needs"]} if me else None),
        "is_admin": is_admin,
        "options": {"categories": CATEGORIES, "diets": DIETS},
    }


def new_attendee(conn, pid, body):
    name = clean_str(body.get("name"), "Name", 40, required=True)
    unit = clean_str(body.get("unit"), "Unit / house", 30)
    party = clean_int(body.get("party_size"), "Household size", 1, 20, 1)
    needs = clean_diets(body.get("needs"))
    token = secrets.token_urlsafe(18)
    cur = conn.execute(
        "INSERT INTO attendees (potluck_id, name, unit, party_size, needs, token, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (pid, name, unit, party, json.dumps(needs), token, time.time()))
    return cur.lastrowid, token


# --------------------------------------------------------------------------
# API handlers
# --------------------------------------------------------------------------

def api_create_potluck(conn, body, **_):
    title = clean_str(body.get("title"), "Potluck name", 80, required=True)
    host = body.get("host") or {}
    if not isinstance(host, dict):
        host = {}
    clean_str(host.get("name"), "Your name", 40, required=True)
    pid = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")
    admin = secrets.token_urlsafe(18)
    slots = clean_slots(body.get("slots"))
    if sum(slots.values()) == 0:
        raise HTTPError(400, "bad_request", "Add at least one dish spot.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO potlucks (id, title, date, time, location, description, host_name,"
            " admin_token, slots, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, title,
             clean_str(body.get("date"), "Date", 10),
             clean_str(body.get("time"), "Time", 5),
             clean_str(body.get("location"), "Location", 120),
             clean_str(body.get("description"), "Description", 500),
             clean_str(host.get("name"), "Your name", 40),
             admin, json.dumps(slots), time.time()))
        _, token = new_attendee(conn, pid, host)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return 201, {"id": pid, "admin_token": admin, "attendee_token": token}


def api_get_potluck(conn, pid, token, admin_token, **_):
    return 200, public_view(conn, pid, token, admin_token)


def api_update_potluck(conn, pid, body, admin_token, **_):
    p = load_potluck(conn, pid)
    if not (admin_token and secrets.compare_digest(p["admin_token"], admin_token)):
        raise HTTPError(403, "forbidden", "Only the host can change this.")
    fields = {}
    for key, label, n in (("title", "Potluck name", 80), ("date", "Date", 10), ("time", "Time", 5),
                          ("location", "Location", 120), ("description", "Description", 500)):
        if key in body:
            fields[key] = clean_str(body[key], label, n, required=(key == "title"))
    if "slots" in body:
        fields["slots"] = json.dumps(clean_slots(body["slots"]))
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE potlucks SET {sets} WHERE id = ?", (*fields.values(), pid))
    return 200, public_view(conn, pid, None, admin_token)


def api_join(conn, pid, body, **_):
    load_potluck(conn, pid)
    aid, token = new_attendee(conn, pid, body)
    return 201, {"attendee_id": aid, "attendee_token": token}


def api_update_me(conn, pid, body, token, **_):
    me, _ = who(conn, pid, token)
    if not me:
        raise HTTPError(403, "forbidden", "Join the potluck first.")
    name = clean_str(body.get("name", me["name"]), "Name", 40, required=True)
    unit = clean_str(body.get("unit", me["unit"]), "Unit / house", 30)
    party = clean_int(body.get("party_size", me["party_size"]), "Household size", 1, 20, 1)
    needs = clean_diets(body.get("needs", me["needs"]))
    conn.execute("UPDATE attendees SET name=?, unit=?, party_size=?, needs=? WHERE id=?",
                 (name, unit, party, json.dumps(needs), me["id"]))
    return 200, {"ok": True}


def api_leave(conn, pid, token, **_):
    me, _ = who(conn, pid, token)
    if not me:
        raise HTTPError(403, "forbidden", "You're not on this potluck.")
    conn.execute("DELETE FROM attendees WHERE id = ?", (me["id"],))
    return 200, {"ok": True}


def api_similar(conn, pid, query, **_):
    load_potluck(conn, pid)
    name = (query.get("name") or "").strip()[:80]
    if len(name) < 3:
        return 200, {"matches": []}
    return 200, {"matches": find_similar(name, load_dishes(conn, pid))}


def api_add_dish(conn, pid, body, token, **_):
    me, _ = who(conn, pid, token)
    if not me:
        raise HTTPError(403, "forbidden", "Join the potluck before signing up for a dish.")
    name = clean_str(body.get("name"), "Dish name", 80, required=True)
    category = body.get("category")
    if category not in CATEGORIES:
        raise HTTPError(400, "bad_request", "Pick a course for your dish.")
    diet = clean_diets(body.get("diet"))
    contains = clean_str(body.get("contains"), "Contains", 120)
    serves = clean_int(body.get("serves"), "Serves", 1, 200, None)

    conn.execute("BEGIN IMMEDIATE")   # lock so two neighbors can't grab the last spot
    try:
        p = load_potluck(conn, pid)
        dishes = load_dishes(conn, pid)
        limit = p["slots"].get(category, 0)
        taken = sum(1 for d in dishes if d["category"] == category)
        if taken >= limit:
            raise HTTPError(409, "full",
                            f"All {limit} {category} spots are taken. Try another course!")
        if not body.get("confirm_duplicate"):
            matches = find_similar(name, dishes)
            if matches:
                raise HTTPError(409, "similar",
                                f"Someone is already bringing “{matches[0]['name']}”.",
                                matches=matches)
        cur = conn.execute(
            "INSERT INTO dishes (potluck_id, attendee_id, name, category, diet, contains,"
            " serves, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (pid, me["id"], name, category, json.dumps(diet), contains, serves, time.time()))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return 201, {"id": cur.lastrowid}


def api_delete_dish(conn, pid, dish_id, token, admin_token, **_):
    row = conn.execute("SELECT * FROM dishes WHERE id = ? AND potluck_id = ?",
                       (dish_id, pid)).fetchone()
    if not row:
        raise HTTPError(404, "not_found", "That dish is already gone.")
    me, _ = who(conn, pid, token)
    p = load_potluck(conn, pid)
    is_admin = bool(admin_token and secrets.compare_digest(p["admin_token"], admin_token))
    if not (is_admin or (me and me["id"] == row["attendee_id"])):
        raise HTTPError(403, "forbidden", "You can only remove your own dish.")
    conn.execute("DELETE FROM dishes WHERE id = ?", (dish_id,))
    return 200, {"ok": True}


ROUTES = [
    ("POST", r"^/api/potlucks$", api_create_potluck),
    ("GET", r"^/api/potlucks/(?P<pid>[\w-]+)$", api_get_potluck),
    ("PATCH", r"^/api/potlucks/(?P<pid>[\w-]+)$", api_update_potluck),
    ("POST", r"^/api/potlucks/(?P<pid>[\w-]+)/attendees$", api_join),
    ("PATCH", r"^/api/potlucks/(?P<pid>[\w-]+)/me$", api_update_me),
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)/me$", api_leave),
    ("GET", r"^/api/potlucks/(?P<pid>[\w-]+)/similar$", api_similar),
    ("POST", r"^/api/potlucks/(?P<pid>[\w-]+)/dishes$", api_add_dish),
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)/dishes/(?P<dish_id>\d+)$", api_delete_dish),
]
ROUTES = [(m, re.compile(p), f) for m, p, f in ROUTES]


# --------------------------------------------------------------------------
# WSGI app
# --------------------------------------------------------------------------

def json_response(start_response, status, payload):
    body = json.dumps(payload).encode()
    reason = {200: "OK", 201: "Created", 400: "Bad Request", 403: "Forbidden",
              404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
              413: "Payload Too Large", 500: "Internal Server Error"}.get(status, "OK")
    start_response(f"{status} {reason}", [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ])
    return [body]


def serve_file(start_response, path, cache=True):
    if not os.path.isfile(path):
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"Not found"]
    ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
        ctype += "; charset=utf-8"
    with open(path, "rb") as f:
        data = f.read()
    start_response("200 OK", [
        ("Content-Type", ctype),
        ("Content-Length", str(len(data))),
        ("Cache-Control", "public, max-age=300" if cache else "no-cache"),
        ("X-Content-Type-Options", "nosniff"),
    ])
    return [data]


def parse_query(qs):
    out = {}
    for part in qs.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            from urllib.parse import unquote_plus
            out[unquote_plus(k)] = unquote_plus(v)
    return out


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/") or "/"

    if path.startswith("/static/"):
        root = os.path.realpath(STATIC_DIR)
        full = os.path.realpath(os.path.join(root, path[len("/static/"):].lstrip("/\\")))
        if not full.startswith(root + os.sep):   # blocks ../ path traversal
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Not found"]
        return serve_file(start_response, full)

    if not path.startswith("/api/"):
        # Single-page app: "/", "/p/<id>", "/p/<id>/flyer" all load index.html
        if path == "/" or re.match(r"^/p/[\w-]+(/flyer)?/?$", path):
            return serve_file(start_response, os.path.join(STATIC_DIR, "index.html"), cache=False)
        if path == "/favicon.ico":
            return serve_file(start_response, os.path.join(STATIC_DIR, "favicon.svg"))
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"Not found"]

    try:
        for m, pattern, handler in ROUTES:
            match = pattern.match(path)
            if not match:
                continue
            if m != method:
                continue
            body = {}
            if method in ("POST", "PATCH", "PUT"):
                try:
                    length = int(environ.get("CONTENT_LENGTH") or 0)
                except ValueError:
                    length = 0
                if length > MAX_BODY:
                    raise HTTPError(413, "too_large", "Request too large.")
                raw = environ["wsgi.input"].read(length) if length else b""
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    raise HTTPError(400, "bad_request", "Invalid JSON.")
                if not isinstance(body, dict):
                    raise HTTPError(400, "bad_request", "Invalid JSON.")
            kwargs = dict(match.groupdict())
            if "dish_id" in kwargs:
                kwargs["dish_id"] = int(kwargs["dish_id"])
            conn = db()
            try:
                status, payload = handler(
                    conn, body=body,
                    query=parse_query(environ.get("QUERY_STRING", "")),
                    token=environ.get("HTTP_X_TOKEN", ""),
                    admin_token=environ.get("HTTP_X_ADMIN_TOKEN", ""),
                    **kwargs)
            finally:
                conn.close()
            return json_response(start_response, status, payload)
        if any(p.match(path) for _, p, _ in ROUTES):
            raise HTTPError(405, "method_not_allowed", "Method not allowed.")
        raise HTTPError(404, "not_found", "Unknown API route.")
    except HTTPError as e:
        return json_response(start_response, e.status,
                             {"error": e.error, "message": e.message, **e.extra})
    except Exception as e:  # pragma: no cover
        print("Server error:", repr(e), file=sys.stderr)
        return json_response(start_response, 500,
                             {"error": "server_error", "message": "Something went wrong."})


init_db()


# --------------------------------------------------------------------------
# Demo data + local server
# --------------------------------------------------------------------------

def seed_demo():
    """Create a realistic demo potluck. Returns (id, admin_token, host_attendee_token)."""
    conn = db()
    status, res = api_create_potluck(conn, {
        "title": "Maple Court Winter Potluck",
        "date": "2026-12-13", "time": "17:30",
        "location": "Courtyard, 1200 Maple Ave",
        "description": "Bring a dish, meet the neighbors! Heaters and string lights provided. Kids and dogs welcome.",
        "host": {"name": "Ryan", "unit": "2B", "party_size": 2, "needs": []},
        "slots": {"main": 4, "side": 4, "dessert": 3, "drink": 3, "supplies": 2},
    })
    pid = res["id"]
    host_token = res["attendee_token"]
    people = [
        ("Priya", "4A", 3, ["vegetarian"]),
        ("Marcus", "1C", 2, []),
        ("Elena", "3D", 1, ["vegan", "gluten-free"]),
        ("Sam & Jo", "5B", 4, ["nut-free"]),
        ("Mr. Okafor", "1A", 1, ["halal"]),
        ("Hannah", "6C", 2, ["gluten-free"]),
    ]
    tokens = {"Ryan": host_token}
    for name, unit, size, needs in people:
        _, r = api_join(conn, pid, {"name": name, "unit": unit, "party_size": size, "needs": needs})
        tokens[name] = r["attendee_token"]
    dishes = [
        ("Ryan", "Baked mac & cheese", "main", ["vegetarian", "nut-free"], "dairy, wheat", 12),
        ("Priya", "Chana masala", "main", ["vegan", "gluten-free", "nut-free"], "", 10),
        ("Marcus", "BBQ chicken wings", "main", ["gluten-free", "dairy-free", "nut-free"], "", 15),
        ("Sam & Jo", "Caesar salad", "side", ["vegetarian", "nut-free"], "dairy, egg, wheat (croutons)", 10),
        ("Hannah", "Roasted veggies", "side", ["vegan", "gluten-free", "nut-free"], "", 8),
        ("Mr. Okafor", "Jollof rice", "side", ["vegan", "gluten-free", "halal", "nut-free"], "", 12),
        ("Priya", "Mango lassi", "drink", ["vegetarian", "gluten-free", "nut-free"], "dairy", 8),
        ("Marcus", "Brownies", "dessert", ["vegetarian"], "wheat, egg, dairy, walnuts", 16),
        ("Sam & Jo", "Paper plates, cups & napkins", "supplies", [], "", None),
    ]
    for who_, name, cat, diet, contains, serves in dishes:
        api_add_dish(conn, pid, {"name": name, "category": cat, "diet": diet,
                                 "contains": contains, "serves": serves,
                                 "confirm_duplicate": True}, tokens[who_])
    conn.close()
    return pid, res["admin_token"], host_token


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main():
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")
    if "--seed" in sys.argv:
        pid, admin, me = seed_demo()
        print(f"Demo potluck created:  http://localhost:{port}/p/{pid}")
        print(f"Host link (keep private): http://localhost:{port}/p/{pid}?host={admin}&me={me}")
    server = make_server(host, port, application, server_class=ThreadingWSGIServer)
    print(f"Block Potluck running on http://localhost:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
