# 🍲 Block Potluck

**Get your street or apartment building to actually eat together.** Live at <https://potluck-block.vercel.app>.

Anyone can start a potluck in a minute and share a link, or a printed flyer with a QR code. Neighbors join without an account and sign up for dishes. The app keeps the menu balanced:

- **Course slots.** The host picks how many mains, sides, desserts, drinks and plates & cups are needed. Full courses close, so nobody ends up with five bags of chips.
- **Duplicate detection.** "Mac n cheese" vs "Baked mac & cheese" gets flagged while you type and again on submit. It handles accents, plurals, typos and other alphabets. Tested on 88 real dish-name pairs.
- **Diets, planned privately.** Guests say what their group avoids. Everyone sees which diets still need a dish ("No main labeled halal yet"), never who has them. A banner asks the next person to fill the gap, and one tap pre-fills the form.
- **"What should I bring?"** Suggestions put the most helpful dish first. One "gluten-free + vegan main" covers vegan and vegetarian guests too.
- **Catches contradictions.** "Nut-free" plus "contains pine nuts" is rejected.
- **For neighbors without smartphones.** The flyer has a QR code and a paper sign-up box. On the day, the host prints a **label card for each dish** with its diet tags and allergens.
- **Your own link.** After signing up you can save a personal link to change your dish from any phone. You can also add the event to your calendar.
- **Host tools.** Edit event details, change course spots, remove any dish or guest, and save a private host link for other devices.
- **Live updates.** Pages refresh quietly every 8 seconds, and only redraw when something changed, so typing and screen readers aren't interrupted.

## Tech

| Part | What we used | Why |
|---|---|---|
| Hosting | **Vercel** (Python runtime) | Free, custom domain, redeploys automatically on every push to `main` |
| Database | **Supabase** (Postgres) | Free, persistent. Locally the app falls back to a SQLite file, so no setup is needed |
| Backend | Python standard library (WSGI) in `app.py` + `storage.py` | No `pip install` needed anywhere |
| Frontend | Vanilla HTML/CSS/JS in `static/` | No build step, and it's fast on cheap phones |
| QR codes | Our own encoder in `static/qr.js` | No outside services. Tested by decoding with OpenCV |

No accounts: when you join, the server gives your browser a random token (saved in `localStorage`), and that's how it knows which dishes are yours. The host gets a second, admin token.

## Run it locally (30 seconds)

```bash
cd Potluck-Block
python3 app.py --seed        # --seed adds a demo potluck with 7 households
```

Open <http://localhost:8000>. The terminal prints the demo potluck link and its private host link.

To test the multi-neighbor flow on one computer, open the potluck link in a normal window and in an incognito window. Each window counts as a different neighbor. To try it on your phone, use your computer's local IP (e.g. `http://192.168.1.20:8000`) while on the same Wi-Fi.

Tests (with the server running on port 8000):

```bash
python3 tests/api_test.py                              # 67 API checks (start the server with DISABLE_RATE_LIMITS=1)
python3 tests/race_test.py http://localhost:8000       # 12 people grab 1 spot at once -> exactly 1 wins
python3 tests/ui_test.py http://localhost:8000 /tmp    # 25 browser checks (needs Playwright + Chrome)
```

## Hosting: Vercel + Supabase (live)

**How it fits together:** Vercel runs `app.py` (it finds the WSGI `application` through `pyproject.toml`). When the environment variables `SUPABASE_URL` and `SUPABASE_KEY` are set, `storage.py` stores everything in Supabase. Without them it uses a local SQLite file.

**Deploying = pushing.** Every push to `main` on GitHub redeploys the site in about a minute. There's nothing to do in the Vercel dashboard.

**Security & privacy** (we ran an adversarial review before judging):
- Personal and host links put the secret after `#`, so it's never sent to the server, logged, or leaked in Referer headers. The app checks the token is real before saving it and never silently swaps identities.
- Neighbors never see apartment numbers, group sizes or how many households have a diet. Those details could be used to work out who has which need. The host sees them.
- Limits: 3 dishes per person, 150 guests per potluck, groups of up to 12, no two guests with the same name, and per-connection rate limits (10 new potlucks and 30 sign-ups an hour; IPs are hashed, never stored). The host can remove guests or delete the whole potluck.
- Neighbors see single diets ("Vegan") rather than exact combinations, which can point to one person. Guests can also choose "only share my food needs with the host". The page says honestly that in a small group people may be able to guess.
- Diet tags are checked against the dish name and allergens: "Bacon dip" can't be vegetarian, "Pork buns" or anything with wine can't be halal, and "Walnut salad" can't be nut-free. Plant-based names like "vegan cheese" are allowed.
- Strict headers (CSP, `Referrer-Policy: no-referrer`, no framing), JSON-only writes (blocks cross-site form posts), and invisible/RTL characters stripped from names.

**Database security.** `supabase/schema.sql` creates three tables (`potlucks`, `attendees`, `dishes`) with Row Level Security turned on and no policies, so they can't be read through Supabase's public API. The app only calls a small set of `bp_*` Postgres functions. Each one checks the caller's random token, never returns tokens, and never pairs dietary needs with names. `bp_add_dish` locks the potluck row so two people can't take the last spot at the same moment.

**Changing the database:** edit `supabase/schema.sql` (it's safe to re-run) and apply it in the Supabase SQL editor.

**Heads-up:** Supabase pauses free projects after a week with no visitors. If the site says "The database is taking a nap", open the Supabase dashboard and click **Resume project**.

### Setting it up from scratch (if you fork this)

1. Create a Supabase project and run `supabase/schema.sql` in its SQL editor.
2. Import the GitHub repo in Vercel. Add the environment variables `SUPABASE_URL` (Project Settings → API) and `SUPABASE_KEY` (the **publishable** key, `sb_publishable_…`). Deploy.
3. *(Optional)* Add a custom domain under Vercel → Project → Domains.

### Alternative: PythonAnywhere (no database setup)

PythonAnywhere's free plan keeps files between restarts, so the built-in SQLite mode works there as-is. Create a **Manual configuration** web app, `git clone` this repo, paste `pythonanywhere_wsgi.py` into the WSGI config file (changing `YOURUSERNAME`), and click Reload.

## Project structure

```
block-potluck/
├── app.py                  # server: API, duplicate detection, dietary logic
├── storage.py              # Supabase (production) and SQLite (local) storage
├── supabase/schema.sql     # tables + secure bp_* functions
├── pyproject.toml          # tells Vercel where the app is
├── pythonanywhere_wsgi.py  # only for the PythonAnywhere alternative
├── static/
│   ├── index.html          # single-page app shell
│   ├── app.js              # all UI: home, potluck page, flyer
│   ├── style.css
│   ├── qr.js               # QR code generator
│   └── favicon.svg
└── tests/api_test.py       # 28 API checks
```

## How the smart parts work

**Duplicate detection** (`dish_tokens` / `dish_similarity` in `app.py`). Dish names are normalized: lowercase, `&`/`n` become "and", filler words like *homemade, mom's, famous, tray* are dropped, plurals are stripped, and common short forms are expanded (mac → macaroni, guac → guacamole, bbq → barbecue). Two names are then compared with word overlap (Jaccard similarity) plus character similarity (`difflib`), with a bonus when one name contains all the words of the other. Scores ≥ 0.72 trigger a "Heads up" warning.

**Dietary coverage** (`build_summary`). Households are grouped by their exact combination of needs, e.g. "vegan + gluten-free". For each group we count the food dishes that meet *all* of their needs. A vegan dish automatically counts as vegetarian and dairy-free. Status is **gap** (no main they can eat), **thin** (fewer than 3 dishes), or **good**. The suggestions list fills gaps first, then the emptiest courses.

**Race safety.** Adding a dish locks the potluck row (`SELECT … FOR UPDATE` in Postgres, `BEGIN IMMEDIATE` in SQLite), so two neighbors can't both grab the last dessert spot. We tested this by firing 12 signups at 1 open spot at the same time: exactly 1 got through.

**Safety & privacy.** Dietary needs are never shown next to a name. All user text is HTML-escaped in the browser, and the static file server blocks `../` path tricks. The footer reminds people that allergen labels are self-reported, so anyone with a serious allergy should check with the cook.

## 2-minute demo script (for judges)

1. Home page → start "Elm Street Potluck" with 2 mains. Point out the "Your potluck is live" box and the share link.
2. Open the link in an incognito window (or on a phone) → join as "Priya" with **Vegetarian** checked.
3. Show **What should I bring?** → it says *"A vegetarian main."* Tap it, and the form is pre-filled. Add "Veggie lasagna".
4. As the host, add "Mac n cheese". As Priya, type "baked mac & cheese" → the duplicate warning appears.
5. Fill the last main → the Main button shows **full** and can't be chosen.
6. Open **Print flyer** → scan the QR code with a phone.

## Ideas for after the hackathon

- Email/SMS reminders the day before (most hosts need a paid email or SMS service for this)
- "Bring a chair / table" equipment checklist with quantities
- Translations (Spanish, Russian, Chinese…) for mixed-language buildings
- Recurring monthly potlucks for the same building
