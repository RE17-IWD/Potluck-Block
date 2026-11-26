# 🍲 Block Potluck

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
| Backend | Python standard library (WSGI), ~700 lines in `app.py` | No `pip install` needed, so it runs anywhere Python 3.8+ runs |
| Database | SQLite (one file, `potluck.db`) | Zero setup |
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

## Hosting: PythonAnywhere (recommended, free)

We picked **PythonAnywhere's free Beginner plan** because it gives you a **persistent file system**, so the SQLite database survives restarts, and it runs WSGI apps like ours directly. You get a free HTTPS URL like `https://yourname.pythonanywhere.com`. HTTPS matters because the phone "Share" sheet and "Copy link" buttons only work on secure pages.

1. **Sign up** for a free Beginner account at <https://www.pythonanywhere.com>. Your username becomes your URL.
2. **Get the code onto it.** Either:
   - push this folder to GitHub, open a **Bash console** on PythonAnywhere and run
     `git clone https://github.com/<your-team>/block-potluck.git`, **or**
   - in the **Files** tab, upload `block-potluck.zip`, then in a Bash console run
     `unzip block-potluck.zip`.
3. Go to the **Web** tab → **Add a new web app** → **Manual configuration** (not Flask/Django) → pick the newest Python 3.
4. On the Web tab, click the **WSGI configuration file** link. Delete everything in it and paste the contents of `pythonanywhere_wsgi.py`, changing `YOURUSERNAME`. Save.
5. *(Optional, slightly faster)* Under **Static files**, add URL `/static/` → directory `/home/YOURUSERNAME/block-potluck/static`.
6. Click the green **Reload** button. Visit `https://YOURUSERNAME.pythonanywhere.com`. Done.

**Updating after code changes:** run `git pull` in the console (or re-upload), then click **Reload**.
**Demo data on the server:** in a Bash console run `cd block-potluck && python3 -c "import app; print(app.seed_demo())"`, then open `/p/<id>` with the id it prints.
**Note:** free web apps expire after a month unless you log in and click the "extend" button on the Web tab. That's plenty for judging, but click it before the deadline anyway.

### Other options

- **Render** (free web service): connect the GitHub repo, set the start command to `python3 app.py`, and leave the build command empty. It reads `$PORT` automatically. Two downsides: the free tier sleeps when nobody visits (slow first load), and its disk isn't persistent, so potlucks can be wiped on restart. That's fine for a demo but not for real use.
- **Any VPS / Raspberry Pi:** `PORT=80 python3 app.py`, or run it behind gunicorn with `gunicorn app:application`.
- Set `POTLUCK_DB=/path/to/file.db` to store the database somewhere else.

## Project structure

```
block-potluck/
├── app.py                  # server: API, duplicate detection, dietary logic, SQLite
├── pythonanywhere_wsgi.py  # paste into PythonAnywhere's WSGI config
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

**Race safety.** Adding a dish runs inside a locked SQLite transaction (`BEGIN IMMEDIATE`), so two neighbors can't both grab the last dessert spot.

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
