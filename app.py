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

import datetime
import difflib
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sys
import unicodedata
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
CATEGORY_PLURALS = {"main": "main", "side": "side", "dessert": "dessert", "drink": "drink",
                    "supplies": "plates & cups"}
DEFAULT_SLOTS = {"main": 4, "side": 4, "dessert": 3, "drink": 3, "supplies": 2}
DIETS = ["vegetarian", "vegan", "gluten-free", "dairy-free", "nut-free", "halal"]
# A dish tagged with the key also satisfies each need in the list.
DIET_IMPLIES = {"vegan": ["vegetarian", "dairy-free"]}
MAX_BODY = 32 * 1024

STORE = make_store(BASE_DIR)
DEMO_ID = None   # set by --seed when running locally


# --------------------------------------------------------------------------
# Duplicate-dish detection
# --------------------------------------------------------------------------

STOP_WORDS = {
    "a", "an", "the", "and", "of", "with", "my", "our", "some", "homemade",
    "home", "made", "famous", "classic", "fresh", "easy", "best", "mom", "moms",
    "grandma", "grandmas", "dad", "dads", "style", "big", "small", "tray",
    "bowl", "plate", "pan", "dish", "platter", "batch", "special", "favorite",
    "bag", "box", "pack", "coca", "on", "in", "for", "w",
}
SYNONYMS = {
    "n": "and", "mac": "macaroni", "choc": "chocolate", "bbq": "barbecue",
    "guac": "guacamole", "spag": "spaghetti",
    "veggie": "vegetable", "veggies": "vegetable", "veg": "vegetable",
    "potatoes": "potato", "tomatoes": "tomato", "pop": "soda", "lasagne": "lasagna",
    "coke": "cola", "chilli": "chili", "ceasar": "caesar", "iced": "ice",
    "seven": "7", "three": "3", "two": "2", "doughnut": "donut",
}


def dish_tokens(name):
    # Strip accents (crème brûlée -> creme brulee) and keep letters in any alphabet.
    text = unicodedata.normalize("NFKD", name.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("&", " and ").replace("'", "").replace("’", "")
    out = []
    for w in re.findall(r"[^\W_]+", text):
        w = SYNONYMS.get(w, w)
        if w in STOP_WORDS:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"          # cookies -> cooky (only plurals, not 'brie')
        elif len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")):
            w = w[:-1]                # wings -> wing
        elif len(w) > 3 and w.endswith("ie"):
            w = w[:-2] + "y"          # cookie -> cooky, so singular and plural match
        w = SYNONYMS.get(w, w)        # again after stemming: doughnuts -> donut
        out.append(w)
    return out


def _word_eq(x, y):
    if x == y:
        return True
    # Typos in longer words: "caesar" / "ceasar"
    return min(len(x), len(y)) >= 5 and difflib.SequenceMatcher(None, x, y).ratio() >= 0.86


def dish_similarity(a, b):
    ta, tb = dish_tokens(a), dish_tokens(b)
    if not ta or not tb:
        return 1.0 if a.lower().strip() == b.lower().strip() else 0.0   # no real words: exact only
    if "".join(ta) == "".join(tb):
        return 1.0                                    # "corn bread" == "cornbread"
    sa, sb = list(dict.fromkeys(ta)), list(dict.fromkeys(tb))
    small, big = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    matched = sum(1 for x in small if any(_word_eq(x, y) for y in big))
    score = matched / (len(sa) + len(sb) - matched)   # word overlap (Jaccard)
    if matched == len(small) and len(big) - len(small) <= 2:
        if len(small) >= 2:
            score = max(score, 0.8)                   # "Baked mac & cheese" ~ "mac n cheese"
        elif (_word_eq(small[0], big[-1]) or (len(big) == 2 and len(small[0]) >= 4)
              or (len(small[0]) >= 5 and len(big) <= 3)):
            # one-word names match the main word ("brownies" ~ "fudge brownies",
            # "brownies" ~ "chocolate brownie bites"), but short words don't ("rice" vs "rice krispie treats").
            score = max(score, 0.75)
    # Extra words on both sides: "BBQ chicken wings" ~ "Chicken wings (spicy)".
    # Needs 2+ shared words, one of them the last (main) word of either name.
    if matched >= 2 and (any(_word_eq(sa[-1], y) for y in sb) or any(_word_eq(sb[-1], x) for x in sa)):
        score = max(score, 0.75)
    return score


SUPPLY_FILLER = {"paper", "plastic", "disposable", "reusable", "compostable", "extra", "set"}


def find_similar(name, dishes, threshold=0.72, my_id=None, category=None):
    matches = []
    if len(name.strip()) < 3:     # same rule as the live check while typing
        return matches
    supply_words = set(dish_tokens(name)) - SUPPLY_FILLER if category == "supplies" else set()
    for d in dishes:
        s = dish_similarity(name, d["name"])
        if supply_words and d["category"] == "supplies" and supply_words & set(dish_tokens(d["name"])):
            s = max(s, 0.75)      # "Plates" vs "Paper plates, cups & napkins"
        if s >= threshold:
            matches.append({"id": d["id"], "name": d["name"], "category": d["category"],
                            "score": round(s, 2),
                            "mine": my_id is not None and d.get("attendee_id") == my_id})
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


def build_summary(potluck, attendees, needs_list, dishes, public=False):
    """public=True is what neighbors see: needs marked host-only are left out, and each
    household's needs are counted per single diet (exact combinations like "dairy-free +
    gluten-free" can point to one person)."""
    if public:
        needs_list = [{"party_size": n["party_size"], "needs": [d]}
                      for n in needs_list if not n.get("private") for d in n["needs"]]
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
    # Drop needs that another need already implies: "vegan + vegetarian" is just "vegan".
    groups = {}
    for a in needs_list:
        if a["needs"]:
            implied = {x for n in a["needs"] for x in DIET_IMPLIES.get(n, [])}
            key = tuple(sorted(set(a["needs"]) - implied))
            g = groups.setdefault(key, {"needs": list(key), "households": 0, "people": 0})
            g["households"] += 1
            g["people"] += a["party_size"]

    food_spots = sum(slots.get(c, 0) for c in FOOD_CATEGORIES)
    thin_below = max(1, min(3, food_spots))
    coverage = []
    for key, g in groups.items():
        ok_food = [d for d in food if fits(d["diet"], key)]
        ok_mains = [d for d in ok_food if d["category"] == "main"]
        if not ok_mains:
            status = "gap"
        elif len(ok_food) < thin_below:
            status = "thin"
        else:
            status = "good"
        coverage.append({**g, "dishes": len(ok_food), "mains": len(ok_mains),
                         "status": status})
    order = {"gap": 0, "thin": 1, "good": 2}
    coverage.sort(key=lambda c: (order[c["status"]], -len(expand_diet(c["needs"])), -c["people"]))

    # What should the next person bring?
    open_cats = [s for s in slot_info if s["needed"] - s["filled"] > 0]
    open_cats.sort(key=lambda s: (s["filled"] / max(s["needed"], 1), CATEGORIES.index(s["category"])))
    open_names = {s["category"] for s in open_cats}
    suggestions = []
    # Strictest diets first: one "gluten-free + vegan main" also helps vegan and vegetarian guests.
    for c in sorted((c for c in coverage if c["status"] != "good"),
                    key=lambda c: (order[c["status"]], -len(expand_diet(c["needs"])))):
        mains_full = c["status"] == "gap" and "main" not in open_names
        cat = "main" if (c["status"] == "gap" and not mains_full) else next(
            (s["category"] for s in open_cats if s["category"] in FOOD_CATEGORIES), None)
        if not cat:
            continue
        if any(x["category"] == cat and x["diet"] and set(c["needs"]) <= expand_diet(x["diet"])
               for x in suggestions):
            continue    # an earlier suggestion already covers this group
        label = " + ".join(c["needs"])
        if c["status"] == "gap" and mains_full:
            why = f"Mains are full, and someone who eats {label} has no main. A {label} {CATEGORY_LABELS[cat]} would help."
        elif c["status"] == "gap":
            why = f"Someone coming eats {label} and has no main yet"
        else:
            why = f"Someone coming eats {label} and has only {c['dishes']} dish{'es' if c['dishes'] != 1 else ''} so far"
        suggestions.append({"category": cat, "diet": c["needs"],
                            "text": f"A {label} {CATEGORY_LABELS[cat]}", "why": why})
    for s in open_cats:
        if len(suggestions) >= 3:
            break
        if any(x["category"] == s["category"] and not x["diet"] for x in suggestions):
            continue
        left = s["needed"] - s["filled"]
        noun = CATEGORY_LABELS[s["category"]]
        suggestions.append({"category": s["category"], "diet": [],
                            "text": "Plates, cups, ice or chairs" if s["category"] == "supplies" else f"A {noun}",
                            "why": f"{left} {s['category'] if s['category'] != 'supplies' else 'supplies'} spot{'s' if left != 1 else ''} still open"})
    host_hints = [f"Add a main spot: mains are full, but someone who eats {' + '.join(c['needs'])} has no main."
                  for c in coverage if c["status"] == "gap" and "main" not in open_names]

    return {
        "slots": slot_info,
        "households": len(attendees),
        "people": people,
        "servings": servings,
        "coverage": coverage,
        "suggestions": suggestions[:3],
        "host_hints": host_hints[:2],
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
    # Normalize look-alike characters and drop invisible/control characters
    # (zero-width spaces, right-to-left overrides...) that enable impersonation.
    value = unicodedata.normalize("NFKC", value)
    value = "".join(ch for ch in value if unicodedata.category(ch) not in ("Cf", "Cc", "Co", "Cs")
                    or ch in "\n\t")
    value = " ".join(value.split())[:max_len]
    if required and not value:
        raise HTTPError(400, "bad_request", f"{field} is required")
    return value


def clean_int(value, field, lo, hi, default=None):
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise HTTPError(400, "bad_request", f"{field} must be a number")
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        raise HTTPError(400, "bad_request", f"{field} must be a number")
    return max(lo, min(hi, n))


def clean_diets(value):
    if not isinstance(value, list):
        return []
    return [d for d in DIETS if d in value]


def clean_slots(value, base=None):
    """Five courses, each 0..30. Courses missing from `value` keep their `base` count."""
    if not isinstance(value, dict):
        return dict(base or DEFAULT_SLOTS)
    base = base or {}
    return {c: clean_int(value.get(c), c, 0, 30, base.get(c, 0)) if c in value else base.get(c, 0)
            for c in CATEGORIES}


DATE_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clean_date(value, required=False):
    v = clean_str(value, "Date", 10)
    if not v:
        if required:
            raise HTTPError(400, "bad_request", "Pick a date so neighbors can plan.")
        return v
    try:
        d = datetime.date.fromisoformat(v) if DATE_RE.match(v) else None
    except ValueError:
        d = None
    if not d:
        raise HTTPError(400, "bad_request", "That date doesn't exist. Use a real date like 2026-12-13.")
    if d < datetime.date.today() - datetime.timedelta(days=1):    # 1 day of slack for time zones
        raise HTTPError(400, "bad_request", "That date has already passed. Pick an upcoming date.")
    if d > datetime.date.today() + datetime.timedelta(days=730):
        raise HTTPError(400, "bad_request", "Pick a date within the next two years.")
    return v


def is_past(date_str):
    try:
        return datetime.date.fromisoformat(date_str) < datetime.date.today() - datetime.timedelta(days=1)
    except (TypeError, ValueError):
        return False


TZ_RE = re.compile(r"^[A-Za-z]+(?:/[A-Za-z0-9_+-]+){0,2}$")


def clean_tz(value):
    v = clean_str(value, "Time zone", 64)
    return v if TZ_RE.match(v) else ""


def clean_time(value):
    v = clean_str(value, "Time", 5)
    if v and not TIME_RE.match(v):
        raise HTTPError(400, "bad_request", "Time should look like 17:30.")
    return v


# Catch contradictions between a dish's diet tags and its name / allergens,
# e.g. "Bacon dip" tagged vegetarian, "Pork buns" tagged halal, "Walnut salad" tagged nut-free.
MEAT = (r"bacon|ham|pork|beef|steak|brisket|chicken|turkey|duck|lamb|mutton|veal|goat|venison|sausages?|"
        r"pepperoni|salami|prosciutto|chorizo|pancetta|jerky|meat|meatballs?|meatloaf|carnitas|barbacoa|"
        r"fish|salmon|tuna|cod|tilapia|anchov(?:y|ies)|sardines?|shrimp|prawns?|crab|lobster|clams?|"
        r"mussels?|oysters?|scallops?|squid|calamari|gelatine?|lard|pho|bone broth")
PORK = r"bacon|ham|pork|pepperoni|salami|prosciutto|chorizo|pancetta|lard|carnitas|char siu|gelatine?"
ALCOHOL = (r"wine|beer|ale|lager|stout|rum|bourbon|whiske?y|vodka|gin|tequila|brandy|cognac|sherry|"
           r"liqueur|sake|mirin|alcohol|cocktail|sangria|mimosa|champagne|prosecco|spiked")
DAIRY = r"dairy|milk|cheese|butter|cream|yogh?urt|ghee|paneer|ricotta|mozzarella|parmesan|cheddar|mayo|mayonnaise"
EGG = r"eggs?|mayo|mayonnaise|meringue|custard|aioli"
NUTS = (r"nuts?|peanuts?|walnuts?|almonds?|pecans?|cashews?|pistachios?|hazelnuts?|macadamias?|"
        r"pine nuts?|praline|marzipan|nutella|satay|pesto")
GLUTEN = r"gluten|wheat|flour|barley|rye|bread|breadcrumbs?|pasta|noodles?|couscous|seitan|croutons?|soy sauce|beer"

# Words that mean the "meat"/"dairy" is actually plant-based ("vegan cheese", "Beyond burger").
PLANT_BASED = (r"vegan|veggie|vegetarian|plant[- ]based|meatless|meat[- ]free|mock|faux|fake|impossible|beyond|"
               r"tofu|tempeh|jackfruit|dairy[- ]free|non[- ]dairy|oat|soy|almond milk|coconut milk|cashew cream")
FREE_OF = r"(?:free|less)\b"      # "gluten-free bread", "nut-free pesto" are fine

DIET_RULES = {
    "vegetarian": [("meat or fish", MEAT)],
    "vegan": [("meat or fish", MEAT), ("dairy", DAIRY), ("eggs", EGG), ("honey", r"honey")],
    "halal": [("pork", PORK), ("alcohol", ALCOHOL)],
    "nut-free": [("nuts", NUTS)],
    "dairy-free": [("dairy", DAIRY)],
    "gluten-free": [("gluten", GLUTEN)],
}


def _mentions(text, words):
    """First real mention of `words` in text, skipping "gluten-free bread", "vegan cheese" etc."""
    for m in re.finditer(rf"\b(?:{words})\b", text, re.I):
        after = text[m.end():m.end() + 8]
        before = text[max(0, m.start() - 22):m.start()]
        if re.match(rf"\s*-?\s*{FREE_OF}", after, re.I):
            continue                                   # "nut-free", "gluten free"
        if re.search(rf"\b(?:{PLANT_BASED})\b[\s-]*$", before, re.I):
            continue                                   # "vegan cheese", "oat milk"
        if re.search(r"(?:free|less)[\s-]*$", before, re.I):
            continue                                   # "gluten-free bread", "dairy-free cheese"
        if m.group(0).lower() == "beer" and re.search(r"\b(?:ginger|root|birch)[\s-]*$", before, re.I):
            continue                                   # ginger beer / root beer have no alcohol
        return m.group(0)
    return None


def check_conflicts(diet, contains, name=""):
    plant = re.search(rf"\b(?:{PLANT_BASED})\b", name or "", re.I)
    for tag in diet:
        for what, words in DIET_RULES.get(tag, []):
            for field, text in (("name", name), ("allergens", contains)):
                if field == "name" and plant and what in ("meat or fish", "dairy", "eggs"):
                    continue                           # "Vegan chicken nuggets"
                hit = _mentions(text or "", words)
                if hit:
                    where = "its name mentions" if field == "name" else "it contains"
                    raise HTTPError(400, "conflict",
                                    f"You tagged it {tag}, but {where} “{hit}”. "
                                    f"Please fix the tag or the {'name' if field == 'name' else 'allergens'}.")


def clean_attendee(body):
    return {
        "name": clean_str(body.get("name"), "Name", 40, required=True),
        "unit": clean_str(body.get("unit"), "Apartment or house number", 30),
        "party_size": clean_int(body.get("party_size"), "Group size", 1, 12, 1),
        "needs": clean_diets(body.get("needs")),
        "needs_private": body.get("needs_private") is True,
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
    if err == "name_taken":
        raise HTTPError(409, "name_taken",
                        "Someone with that name already joined. Add a last initial, like \u201cAlice B.\u201d")
    if err == "guest_limit":
        raise HTTPError(409, "guest_limit", "This potluck's guest list is full.")
    if err == "dish_limit":
        raise HTTPError(409, "dish_limit", "You can sign up for up to 3 dishes. Thanks for being generous!")
    if err == "bad_category":
        raise HTTPError(400, "bad_request", "Pick a course for your dish.")
    return result


def get_view(pid, token, admin_token):
    v = STORE.view(pid, token, admin_token)
    if not v:
        raise HTTPError(404, "not_found", NOT_FOUND_MSG)
    return v


def sanitize_view(v):
    """Defensive: never let one malformed row break the whole page."""
    def diets(x):
        return clean_diets(x) if isinstance(x, list) else []
    def size(x):
        return x if isinstance(x, int) and 1 <= x <= 20 else 1
    slots = v["potluck"].get("slots")
    v["potluck"]["slots"] = clean_slots(slots if isinstance(slots, dict) else {c: 0 for c in CATEGORIES})
    v["attendees"] = [{**a, "party_size": size(a.get("party_size"))} for a in v["attendees"]]
    v["needs"] = [{"party_size": size(n.get("party_size")), "needs": diets(n.get("needs")),
                   "private": bool(n.get("private"))} for n in v["needs"]]
    v["dishes"] = [{**d, "diet": diets(d.get("diet")),
                    "serves": d["serves"] if isinstance(d.get("serves"), int) else None}
                   for d in v["dishes"] if d.get("category") in CATEGORIES]
    if v.get("me"):
        v["me"]["needs"] = diets(v["me"].get("needs"))
        v["me"]["needs_private"] = bool(v["me"].get("needs_private"))
    v["potluck"]["is_past"] = is_past(v["potluck"].get("date"))
    return v


def public_view(v):
    v = sanitize_view(v)
    me = v["me"]
    admin = bool(v["is_admin"])
    by_id = {a["id"]: a for a in v["attendees"]}
    summary = build_summary(v["potluck"], v["attendees"], v["needs"], v["dishes"], public=not admin)
    if not admin:
        # Privacy: neighbors see which single diets need covering, never how many households
        # or people have them (counts + guest sizes would let anyone match needs to names).
        for c in summary["coverage"]:
            c.pop("households", None)
            c.pop("people", None)
        summary["host_hints"] = []
    return {
        "potluck": v["potluck"],
        # Apartment numbers and group sizes are only shown to the host (and to yourself).
        "attendees": [{"id": a["id"], "name": a["name"], "is_host": bool(a.get("is_host")),
                       **({"unit": a["unit"], "party_size": a["party_size"]} if admin else {})}
                      for a in v["attendees"]],
        "dishes": [{
            "id": d["id"], "name": d["name"], "category": d["category"],
            "diet": d["diet"], "contains": d["contains"], "serves": d["serves"],
            "by": by_id[d["attendee_id"]]["name"] if d["attendee_id"] in by_id else "?",
            "by_unit": ((by_id[d["attendee_id"]]["unit"] or "") if admin and d["attendee_id"] in by_id else ""),
            "mine": bool(me and d["attendee_id"] == me["id"]),
        } for d in v["dishes"]],
        "summary": summary,
        "me": me,
        "is_admin": admin,
        "options": {"categories": CATEGORIES, "diets": DIETS},
    }


# --------------------------------------------------------------------------
# API handlers
# --------------------------------------------------------------------------

ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/l/i: easy to type from a flyer


def new_potluck_id():
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(10))   # ~49 bits


def api_create_potluck(body, client="", **_):
    rate_limit(client, "create", 10, 3600, "You've started a lot of potlucks recently. Try again in an hour.")
    host = body.get("host") if isinstance(body.get("host"), dict) else {}
    p = {
        "id": new_potluck_id(),
        "title": clean_str(body.get("title"), "Potluck name", 80, required=True),
        "date": clean_date(body.get("date"), required=True),
        "time": clean_time(body.get("time")),
        "location": clean_str(body.get("location"), "Where", 120, required=True),
        "tz": clean_tz(body.get("tz")),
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


def api_update_potluck(pid, body, token, admin_token, **_):
    current = get_view(pid, token, admin_token)
    if not current["is_admin"]:
        raise HTTPError(403, "forbidden", "Only the host can change this.")
    fields = {}
    for key, label, n in (("title", "Potluck name", 80), ("location", "Where", 120),
                          ("description", "Description", 500)):
        if key in body:
            fields[key] = clean_str(body[key], label, n, required=(key in ("title", "location")))
    if "date" in body:
        fields["date"] = clean_date(body["date"], required=True)
    if "time" in body:
        fields["time"] = clean_time(body["time"])
    if "slots" in body:
        fields["slots"] = clean_slots(body["slots"], base=sanitize_view(current)["potluck"]["slots"])
        if sum(fields["slots"].values()) == 0:
            raise HTTPError(400, "bad_request", "Keep at least one dish spot.")
    check(STORE.update_potluck(pid, admin_token, fields), "Only the host can change this.")
    # Pass the caller's own token too, so the host's "You" panel doesn't flicker to "Join".
    return 200, public_view(get_view(pid, token, admin_token))


RATE_LIMITS_ON = os.environ.get("DISABLE_RATE_LIMITS") != "1"   # tests switch them off


def rate_limit(client, action, limit, seconds, message):
    if RATE_LIMITS_ON and client and not STORE.rate(f"{action}:{client}", limit, seconds):
        raise HTTPError(429, "rate_limited", message)


def api_join(pid, body, client="", **_):
    att = clean_attendee(body)
    if is_past(get_view(pid, None, None)["potluck"].get("date")):
        raise HTTPError(409, "past", "This potluck has already happened, so sign-ups are closed.")
    rate_limit(client, "join", 30, 3600, "Lots of sign-ups from this connection. Try again in a little while.")
    res = check(STORE.join(pid, att))
    return 201, {"attendee_id": res["id"], "attendee_token": att["token"]}


def api_update_me(pid, body, token, **_):
    me = get_view(pid, token, None)["me"]
    if not me:
        raise HTTPError(403, "forbidden", "Join the potluck first.")
    fields = {
        "name": clean_str(body.get("name", me["name"]), "Name", 40, required=True),
        "unit": clean_str(body.get("unit", me["unit"]), "Apartment or house number", 30),
        "party_size": clean_int(body.get("party_size", me["party_size"]), "Group size", 1, 12, 1),
        "needs": clean_diets(body.get("needs", me["needs"])),
        "needs_private": (body.get("needs_private") is True) if "needs_private" in body
                         else bool(me.get("needs_private")),
    }
    check(STORE.update_me(pid, token, fields), "Join the potluck first.")
    return 200, {"ok": True}


def api_remove_attendee(pid, attendee_id, admin_token, **_):
    res = STORE.remove_attendee(pid, admin_token, attendee_id)
    if (res or {}).get("error") == "gone":
        raise HTTPError(404, "not_found", "That guest is already gone (or is the host).")
    check(res, "Only the host can remove guests.")
    return 200, {"ok": True}


def api_delete_potluck(pid, admin_token, **_):
    check(STORE.delete_potluck(pid, admin_token), "Only the host can delete this potluck.")
    return 200, {"ok": True}


def api_config(**_):
    return 200, {"demo_id": os.environ.get("DEMO_POTLUCK_ID") or DEMO_ID or None}


def api_leave(pid, token, **_):
    check(STORE.leave(pid, token), "You're not on this potluck.")
    return 200, {"ok": True}


def api_similar(pid, query, token, **_):
    name = (query.get("name") or "").strip()[:80]
    cat = query.get("category") if query.get("category") in CATEGORIES else None
    v = get_view(pid, token, None)
    me = v["me"]
    return 200, {"matches": [{k: m[k] for k in ("name", "category", "mine")}
                             for m in find_similar(name, v["dishes"], my_id=me["id"] if me else None,
                                                   category=cat)]}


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
    check_conflicts(dish["diet"], dish["contains"], dish["name"])
    v = sanitize_view(get_view(pid, token, None))
    if not v["me"]:
        raise HTTPError(403, "forbidden", "Join the potluck before signing up for a dish.")
    if v["potluck"]["is_past"]:
        raise HTTPError(409, "past", "This potluck has already happened, so sign-ups are closed.")
    limit = v["potluck"]["slots"].get(dish["category"], 0)
    if limit == 0:
        raise HTTPError(409, "full", f"This potluck isn't collecting {CATEGORY_PLURALS[dish['category']]}.")
    if sum(1 for d in v["dishes"] if d["category"] == dish["category"]) >= limit:
        raise HTTPError(409, "full", f"All {CATEGORY_PLURALS[dish['category']]} spots are taken. Try another course!")
    if not body.get("confirm_duplicate"):
        matches = find_similar(dish["name"], v["dishes"], my_id=v["me"]["id"], category=dish["category"])
        if matches:
            who = "You're" if matches[0]["mine"] else "Someone is"
            raise HTTPError(409, "similar", f"{who} already bringing “{matches[0]['name']}”.",
                            matches=[{k: m[k] for k in ("name", "category", "mine")} for m in matches])
    # The slot limit is re-checked atomically inside the database.
    res = check(STORE.add_dish(pid, token, dish), "Join the potluck before signing up for a dish.")
    if res.get("error") == "full":
        raise HTTPError(409, "full", f"All {CATEGORY_PLURALS[dish['category']]} spots are taken. Try another course!")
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
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)$", api_delete_potluck),
    ("POST", r"^/api/potlucks/(?P<pid>[\w-]+)/attendees$", api_join),
    ("PATCH", r"^/api/potlucks/(?P<pid>[\w-]+)/me$", api_update_me),
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)/me$", api_leave),
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)/attendees/(?P<attendee_id>\d+)$", api_remove_attendee),
    ("GET", r"^/api/config$", api_config),
    ("GET", r"^/api/potlucks/(?P<pid>[\w-]+)/similar$", api_similar),
    ("POST", r"^/api/potlucks/(?P<pid>[\w-]+)/dishes$", api_add_dish),
    ("DELETE", r"^/api/potlucks/(?P<pid>[\w-]+)/dishes/(?P<dish_id>\d+)$", api_delete_dish),
]
ROUTES = [(m, re.compile(p), f) for m, p, f in ROUTES]


# --------------------------------------------------------------------------
# WSGI app
# --------------------------------------------------------------------------

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy",
     "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
     "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
     "form-action 'self'"),
]
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
RATE_SALT = os.environ.get("RATE_SALT", "block-potluck")   # IPs are hashed, never stored


def plain_404(start_response):
    start_response("404 Not Found", [("Content-Type", "text/plain")] + SECURITY_HEADERS)
    return [b"Not found"]


def json_response(start_response, status, payload):
    body = json.dumps(payload).encode()
    reason = {200: "OK", 201: "Created", 400: "Bad Request", 403: "Forbidden",
              404: "Not Found", 405: "Method Not Allowed", 409: "Conflict", 415: "Unsupported Media Type",
              413: "Payload Too Large", 500: "Internal Server Error", 503: "Service Unavailable", 429: "Too Many Requests"}.get(status, "OK")
    start_response(f"{status} {reason}", [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ] + SECURITY_HEADERS)
    return [body]


def serve_file(start_response, path, cache=True):
    if not os.path.isfile(path):
        return plain_404(start_response)
    ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
        ctype += "; charset=utf-8"
    with open(path, "rb") as f:
        data = f.read()
    start_response("200 OK", [
        ("Content-Type", ctype),
        ("Content-Length", str(len(data))),
        ("Cache-Control", "public, max-age=300" if cache else "no-cache"),
    ] + SECURITY_HEADERS)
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
            return plain_404(start_response)
        return serve_file(start_response, full)

    if not path.startswith("/api/"):
        # Single-page app: "/", "/p/<id>", "/p/<id>/flyer", "/p/<id>/labels" load index.html
        if path == "/" or re.match(r"^/p/[\w-]+(/flyer|/labels)?/?$", path):
            return serve_file(start_response, os.path.join(STATIC_DIR, "index.html"), cache=False)
        if path == "/favicon.ico":
            return serve_file(start_response, os.path.join(STATIC_DIR, "favicon.svg"))
        return plain_404(start_response)

    try:
        for m, pattern, handler in ROUTES:
            match = pattern.match(path)
            if not match:
                continue
            if m != method:
                continue
            body = {}
            if method in ("POST", "PATCH", "PUT"):
                # JSON only: also blocks simple cross-site form posts (they can't send this type).
                if not environ.get("CONTENT_TYPE", "").lower().startswith("application/json"):
                    raise HTTPError(415, "bad_request", "Send JSON (Content-Type: application/json).")
                try:
                    length = int(environ.get("CONTENT_LENGTH") or 0)
                except ValueError:
                    length = 0
                if length < 0 or length > MAX_BODY:
                    raise HTTPError(413, "too_large", "Request too large.")
                raw = environ["wsgi.input"].read(length) if length else b""
                try:
                    body = json.loads(raw or b"{}")
                except (ValueError, RecursionError):
                    raise HTTPError(400, "bad_request", "Invalid JSON.")
                if not isinstance(body, dict):
                    raise HTTPError(400, "bad_request", "Invalid JSON.")
            kwargs = dict(match.groupdict())
            for k in ("dish_id", "attendee_id"):
                if k in kwargs:
                    kwargs[k] = int(kwargs[k])
            ip = (environ.get("HTTP_X_REAL_IP") or environ.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
                  or environ.get("REMOTE_ADDR", ""))
            client = hashlib.sha256((RATE_SALT + ip).encode()).hexdigest()[:24] if ip else ""
            tok = environ.get("HTTP_X_TOKEN", "")
            adm = environ.get("HTTP_X_ADMIN_TOKEN", "")
            status, payload = handler(
                body=body,
                query=parse_query(environ.get("QUERY_STRING", "")),
                token=tok if TOKEN_RE.match(tok) else "",
                admin_token=adm if TOKEN_RE.match(adm) else "",
                client=client,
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
        ("Marcus", "BBQ chicken wings", "main", ["dairy-free", "nut-free"], "", 15),
        ("Sam & Jo", "Caesar salad", "side", ["vegetarian", "nut-free"], "dairy, egg, wheat (croutons)", 10),
        ("Hannah", "Roasted veggies", "side", ["vegan", "gluten-free", "nut-free"], "", 8),
        ("Mr. Okafor", "Jollof rice", "side", ["vegan", "gluten-free", "halal", "nut-free"], "", 12),
        ("Priya", "Mango lassi", "drink", ["vegetarian", "gluten-free", "nut-free"], "dairy", 8),
        ("Marcus", "Brownies", "dessert", ["vegetarian"], "wheat, egg, dairy, walnuts", 16),
        ("Sam & Jo", "Paper plates, cups & napkins", "supplies", [], "", None),
    ]
    global DEMO_ID
    DEMO_ID = pid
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
        print(f"Host link (keep private): http://localhost:{port}/p/{pid}#host={admin}&me={me}")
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
