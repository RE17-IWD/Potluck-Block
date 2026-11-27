"""
Potluck Block — a neighborhood potluck planner.

Anyone can start a potluck; neighbors join with a link (no accounts), sign up
for dishes, and the app keeps the menu balanced:
  * course slots (mains / sides / desserts / drinks / supplies) can't overfill
  * near-duplicate dishes ("Mac n cheese" vs "Mac & Cheese") get flagged
  * dietary needs are tracked anonymously and the app suggests what to bring

Pure Python standard library. Data lives in Supabase (Postgres) when
SUPABASE_URL / SUPABASE_KEY are set, otherwise in a local SQLite file.

Run locally:   python3 app.py            (then open http://localhost:8000)
Demo data:     python3 app.py --seed
Hosting:       Vercel picks up `application` (WSGI) from this file.
"""

import difflib
import json
import mimetypes
import os
import re
import secrets
import sys
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, make_server

from storage import StorageError, make_store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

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

STORE = make_store(BASE_DIR)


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


def build_summary(potluck, attendees, needs_list, dishes):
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
    for a in needs_list:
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


def clean_attendee(body):
    return {
        "name": clean_str(body.get("name"), "Name", 40, required=True),
        "unit": clean_str(body.get("unit"), "Unit / house", 30),
        "party_size": clean_int(body.get("party_size"), "Household size", 1, 20, 1),
        "needs": clean_diets(body.get("needs")),
        "token": secrets.token_urlsafe(18),
    }


NOT_FOUND_MSG = "That potluck doesn't exist (check the link)."


def check(result, forbidden_msg="You can't do that."):
    """Turn a storage {"error": ...} result into the right HTTP error."""
    err = (result or {}).get("error")
    if err == "not_found":
        raise HTTPError(404, "not_found", NOT_FOUND_MSG)
    if err == "forbidden":
        raise HTTPError(403, "forbidden", forbidden_msg)
    return result


def get_view(pid, token, admin_token):
    v = STORE.view(pid, token, admin_token)
    if not v:
        raise HTTPError(404, "not_found", NOT_FOUND_MSG)
    return v


def public_view(v):
    me = v["me"]
    by_id = {a["id"]: a for a in v["attendees"]}
    return {
        "potluck": v["potluck"],
        "attendees": v["attendees"],
        "dishes": [{
            "id": d["id"], "name": d["name"], "category": d["category"],
            "diet": d["diet"], "contains": d["contains"], "serves": d["serves"],
            "by": by_id[d["attendee_id"]]["name"] if d["attendee_id"] in by_id else "?",
            "by_unit": (by_id[d["attendee_id"]]["unit"] or "") if d["attendee_id"] in by_id else "",
            "mine": bool(me and d["attendee_id"] == me["id"]),
        } for d in v["dishes"]],
        "summary": build_summary(v["potluck"], v["attendees"], v["needs"], v["dishes"]),
        "me": me,
        "is_admin": bool(v["is_admin"]),
        "options": {"categories": CATEGORIES, "diets": DIETS},
    }


# --------------------------------------------------------------------------
# API handlers
# --------------------------------------------------------------------------

def api_create_potluck(body, **_):
    host = body.get("host") if isinstance(body.get("host"), dict) else {}
    p = {
        "id": secrets.token_urlsafe(6).replace("-", "x").replace("_", "y"),
        "title": clean_str(body.get("title"), "Potluck name", 80, required=True),
        "date": clean_str(body.get("date"), "Date", 10),
        "time": clean_str(body.get("time"), "Time", 5),
        "location": clean_str(body.get("location"), "Location", 120),
        "description": clean_str(body.get("description"), "Description", 500),
        "admin_token": secrets.token_urlsafe(18),
        "slots": clean_slots(body.get("slots")),
    }
    h = clean_attendee({**host, "name": host.get("name")})
    p["host_name"] = h["name"]
    if sum(p["slots"].values()) == 0:
        raise HTTPError(400, "bad_request", "Add at least one dish spot.")
    STORE.create_potluck(p, h)
    return 201, {"id": p["id"], "admin_token": p["admin_token"], "attendee_token": h["token"]}


def api_get_potluck(pid, token, admin_token, **_):
    return 200, public_view(get_view(pid, token, admin_token))


def api_update_potluck(pid, body, admin_token, **_):
    fields = {}
    for key, label, n in (("title", "Potluck name", 80), ("date", "Date", 10), ("time", "Time", 5),
                          ("location", "Location", 120), ("description", "Description", 500)):
        if key in body:
            fields[key] = clean_str(body[key], label, n, required=(key == "title"))
    if "slots" in body:
        fields["slots"] = clean_slots(body["slots"])
    check(STORE.update_potluck(pid, admin_token, fields), "Only the host can change this.")
    return 200, public_view(get_view(pid, None, admin_token))


def api_join(pid, body, **_):
    att = clean_attendee(body)
    res = check(STORE.join(pid, att))
    return 201, {"attendee_id": res["id"], "attendee_token": att["token"]}


def api_update_me(pid, body, token, **_):
    me = get_view(pid, token, None)["me"]
    if not me:
        raise HTTPError(403, "forbidden", "Join the potluck first.")
    fields = {
        "name": clean_str(body.get("name", me["name"]), "Name", 40, required=True),
        "unit": clean_str(body.get("unit", me["unit"]), "Unit / house", 30),
        "party_size": clean_int(body.get("party_size", me["party_size"]), "Household size", 1, 20, 1),
        "needs": clean_diets(body.get("needs", me["needs"])),
    }
    check(STORE.update_me(pid, token, fields), "Join the potluck first.")
    return 200, {"ok": True}


def api_leave(pid, token, **_):
    check(STORE.leave(pid, token), "You're not on this potluck.")
    return 200, {"ok": True}


def api_similar(pid, query, **_):
    name = (query.get("name") or "").strip()[:80]
    v = get_view(pid, None, None)
    if len(name) < 3:
        return 200, {"matches": []}
    return 200, {"matches": find_similar(name, v["dishes"])}


def api_add_dish(pid, body, token, **_):
    dish = {
        "name": clean_str(body.get("name"), "Dish name", 80, required=True),
        "category": body.get("category"),
        "diet": clean_diets(body.get("diet")),
        "contains": clean_str(body.get("contains"), "Contains", 120),
        "serves": clean_int(body.get("serves"), "Serves", 1, 200, None),
    }
    if dish["category"] not in CATEGORIES:
        raise HTTPError(400, "bad_request", "Pick a course for your dish.")
    v = get_view(pid, token, None)
    if not v["me"]:
        raise HTTPError(403, "forbidden", "Join the potluck before signing up for a dish.")
    if not body.get("confirm_duplicate"):
        matches = find_similar(dish["name"], v["dishes"])
        if matches:
            raise HTTPError(409, "similar",
                            f"Someone is already bringing “{matches[0]['name']}”.", matches=matches)
    # The slot limit is re-checked atomically inside the database.
    res = check(STORE.add_dish(pid, token, dish), "Join the potluck before signing up for a dish.")
    if res.get("error") == "full":
        raise HTTPError(409, "full",
                        f"All {res.get('limit', 0)} {dish['category']} spots are taken. Try another course!")
    return 201, {"id": res["id"]}


def api_delete_dish(pid, dish_id, token, admin_token, **_):
    res = STORE.delete_dish(pid, dish_id, token, admin_token)
    if (res or {}).get("error") == "not_found":
        raise HTTPError(404, "not_found", "That dish is already gone.")
    check(res, "You can only remove your own dish.")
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
              413: "Payload Too Large", 500: "Internal Server Error", 503: "Service Unavailable"}.get(status, "OK")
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
            status, payload = handler(
                body=body,
                query=parse_query(environ.get("QUERY_STRING", "")),
                token=environ.get("HTTP_X_TOKEN", ""),
                admin_token=environ.get("HTTP_X_ADMIN_TOKEN", ""),
                **kwargs)
            return json_response(start_response, status, payload)
        if any(p.match(path) for _, p, _ in ROUTES):
            raise HTTPError(405, "method_not_allowed", "Method not allowed.")
        raise HTTPError(404, "not_found", "Unknown API route.")
    except HTTPError as e:
        return json_response(start_response, e.status,
                             {"error": e.error, "message": e.message, **e.extra})
    except StorageError as e:
        print("Storage error:", e, file=sys.stderr)
        return json_response(start_response, 503, {
            "error": "storage_unavailable",
            "message": "The database is taking a nap. Try again in a moment."})
    except Exception as e:  # pragma: no cover
        print("Server error:", repr(e), file=sys.stderr)
        return json_response(start_response, 500,
                             {"error": "server_error", "message": "Something went wrong."})



# --------------------------------------------------------------------------
# Demo data + local server
# --------------------------------------------------------------------------

def seed_demo():
    """Create a realistic demo potluck. Returns (id, admin_token, host_attendee_token)."""
    _, res = api_create_potluck({
        "title": "Maple Court Winter Potluck",
        "date": "2026-12-13", "time": "17:30",
        "location": "Courtyard, 1200 Maple Ave",
        "description": "Bring a dish, meet the neighbors! Heaters and string lights provided. Kids and dogs welcome.",
        "host": {"name": "Ryan", "unit": "2B", "party_size": 2, "needs": []},
        "slots": {"main": 4, "side": 4, "dessert": 3, "drink": 3, "supplies": 2},
    })
    pid = res["id"]
    tokens = {"Ryan": res["attendee_token"]}
    people = [
        ("Priya", "4A", 3, ["vegetarian"]),
        ("Marcus", "1C", 2, []),
        ("Elena", "3D", 1, ["vegan", "gluten-free"]),
        ("Sam & Jo", "5B", 4, ["nut-free"]),
        ("Mr. Okafor", "1A", 1, ["halal"]),
        ("Hannah", "6C", 2, ["gluten-free"]),
    ]
    for name, unit, size, needs in people:
        _, r = api_join(pid, {"name": name, "unit": unit, "party_size": size, "needs": needs})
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
        api_add_dish(pid, {"name": name, "category": cat, "diet": diet, "contains": contains,
                           "serves": serves, "confirm_duplicate": True}, tokens[who_])
    return pid, res["admin_token"], tokens["Ryan"]


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main():
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")
    print(f"Storage: {STORE.name}")
    if "--seed" in sys.argv:
        pid, admin, me = seed_demo()
        print(f"Demo potluck created:  http://localhost:{port}/p/{pid}")
        print(f"Host link (keep private): http://localhost:{port}/p/{pid}?host={admin}&me={me}")
    server = make_server(host, port, application, server_class=ThreadingWSGIServer)
    print(f"Potluck Block running on http://localhost:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()


# Vercel also looks for a variable named `app`.
app = application
