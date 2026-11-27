# 🍲 Potluck Block

**Get your street or apartment building to actually eat together.**

Anyone can start a potluck in a minute and share a link (or a printed flyer with a QR code). Neighbors join without an account and sign up for dishes. The app keeps the menu balanced:

- **Course slots.** The host picks how many mains, sides, desserts, drinks and supplies are needed. Once a course is full, it closes, so nobody ends up with five bags of chips.
- **Duplicate detection.** "Mac n cheese" and "Baked Mac & Cheese" get flagged, both live while you type and again when you submit. You can still add yours if it really is different.
- **Dietary needs, handled anonymously.** Households say what they can't eat. The *Dietary check* panel shows, without names, whether each group has enough to eat ("Halal: no main yet").
- **"What should I bring?"** The app tells the next person what would help most, like *"A vegetarian main: 1 household has no main yet."* Tap the suggestion and the form fills itself in.
- **Printable flyer + QR code**, for the lobby or a lamppost, because not every neighbor is in the group chat.
- **Live updates.** Everyone's page refreshes every 5 seconds, so you see dishes appear as neighbors sign up.
- **Host tools.** Change slot counts and remove any dish. The private host link lets you manage the potluck from another device.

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
cd block-potluck
python3 app.py --seed        # --seed adds a demo potluck with 7 households
```

Open <http://localhost:8000>. The terminal prints the demo potluck link and its private host link.

To test the multi-neighbor flow on one computer, open the potluck link in a normal window and in an incognito window. Each window counts as a different neighbor. To try it on your phone, use your computer's local IP (e.g. `http://192.168.1.20:8000`) while on the same Wi-Fi.

Run the API tests while the server is running on port 8000:

```bash
python3 tests/api_test.py
```

## Hosting: Vercel + Supabase (live)

**How it fits together:** Vercel runs `app.py` (it finds the WSGI `application` through `pyproject.toml`). When the environment variables `SUPABASE_URL` and `SUPABASE_KEY` are set, `storage.py` stores everything in Supabase. Without them it uses a local SQLite file.

**Deploying = pushing.** Every push to `main` on GitHub redeploys the site in about a minute. There's nothing to do in the Vercel dashboard.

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
