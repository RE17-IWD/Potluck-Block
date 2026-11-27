"""Browser walkthrough: host creates a potluck, a neighbor joins on a phone, signs up,
duplicate warning, host tools, personal links, guest removal, flyer + labels.
Usage: python3 tests/ui_test.py http://localhost:8000 [screenshot_dir]"""
import sys, time, re
from playwright.sync_api import sync_playwright
B = sys.argv[1]; OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp"
errors = []
def watch(page, tag):
    page.on("console", lambda m: m.type == "error" and "409" not in m.text and "400" not in m.text and errors.append(f"{tag}: {m.text}"))
    page.on("pageerror", lambda e: errors.append(f"{tag} pageerror: {e}"))
    page.on("dialog", lambda d: d.accept())
def ok(c, msg): print(("PASS " if c else "FAIL ") + msg)
with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    host = br.new_context(viewport={"width": 1280, "height": 900}); hp = host.new_page(); watch(hp, "host")
    hp.goto(B + "/"); hp.wait_for_selector("#create")
    hp.click("#create button[type=submit]"); ok("name" in hp.inner_text("#create-err").lower(), "create form validates")
    hp.fill("#title", "Elm Street Holiday Potluck"); hp.click("#create button[type=submit]")
    ok("date" in hp.inner_text("#create-err").lower(), "date is required")
    hp.fill("#date", "2026-12-20"); hp.fill("#location", "Front lawn of 42 Elm St"); hp.fill("#hname", "Ryan"); hp.fill("#hunit", "42")
    for _ in range(2): hp.click('.stepper[data-cat="main"] button[data-step="-1"]')
    hp.click("#create button[type=submit]"); hp.wait_for_selector(".live")
    url = hp.url; pid = url.rstrip("/").split("/")[-1]; print("created", url)
    ok("?" not in url and "#" not in url, "no secrets left in the address bar")
    ok(hp.is_visible("#host") and "Step 2 of 2" in hp.inner_text("#you"), "host sees host tools and dish form")
    hp.screenshot(path=f"{OUT}/01_host_created.png", full_page=True)

    nb = br.new_context(viewport={"width": 360, "height": 740}, is_mobile=True, has_touch=True, device_scale_factor=2)
    np_ = nb.new_page(); watch(np_, "neighbor")
    np_.goto(url); np_.wait_for_selector("#join")
    ok(np_.evaluate("document.documentElement.scrollWidth") <= 361, "no sideways scrolling at 360px")
    np_.fill("#jname", "Priya"); np_.fill("#junit", "40"); np_.fill("#jsize", "3")
    np_.click('#join .chip:has(input[value="vegetarian"])'); np_.click("#join button[type=submit]")
    np_.wait_for_selector("#dish")
    ok("vegetarian main" in np_.inner_text("#suggest").lower(), "suggests a vegetarian main")
    ok("no main dish labeled vegetarian" in np_.inner_text("#event").lower(), "gap banner on the event card")
    np_.screenshot(path=f"{OUT}/02_neighbor_step2.png", full_page=True)
    np_.locator(".gap-banner [data-suggest]").click(); time.sleep(0.4)
    ok(np_.is_checked('input[name="ddiet"][value="vegetarian"]') and np_.get_attribute('.course[data-cat="main"]', "aria-pressed") == "true", "banner pre-fills the form")
    np_.fill("#dname", "Veggie lasagna"); np_.fill("#dcontains", "dairy, wheat"); np_.fill("#dserves", "12")
    np_.click("#dish button[type=submit]"); np_.wait_for_selector("#done-card")
    ok("Veggie lasagna" in np_.inner_text("#my-dishes"), "confirmation card shows the dish")
    np_.screenshot(path=f"{OUT}/03_neighbor_done.png", full_page=False)
    # neighbor sees no units / sizes
    ok("· 42" not in np_.inner_text("#guests") and "people" not in np_.inner_text("#guests"), "neighbor can't see units or group sizes")
    # conflict check
    np_.click("[data-add-another]"); np_.fill("#dname", "Pesto pasta"); np_.click('.course[data-cat="side"]')
    np_.click('#dish .chip:has(input[value="nut-free"])'); np_.fill("#dcontains", "pine nuts")
    np_.click("#dish button[type=submit]"); time.sleep(0.6)
    ok("nut-free" in np_.inner_text("#dish-err"), "nut-free + nuts is caught")
    np_.click('#dish .chip:has(input[value="nut-free"])'); np_.click("#dish button[type=submit]"); np_.wait_for_selector("#done-card")
    # host adds mac n cheese, neighbor tries a duplicate
    hp.fill("#dname", "Mac n cheese"); hp.click('.course[data-cat="side"]'); hp.click("#dish button[type=submit]"); hp.wait_for_selector("#done-card")
    np_.click("[data-add-another]"); np_.fill("#dname", "Baked mac & cheese"); time.sleep(1.2)
    ok("Mac n cheese" in np_.inner_text("#dup"), "live duplicate warning")
    np_.click('.course[data-cat="side"]'); np_.click("#dish button[type=submit]"); np_.wait_for_selector("[data-confirm-dup]")
    np_.click("[data-pick-other]"); np_.fill("#dname", "Garlic bread"); np_.click('.course[data-cat="dessert"]')
    np_.click("#dish button[type=submit]"); np_.wait_for_selector("#done-card")
    np_.click("[data-add-another]"); np_.fill("#dname", "Lemonade"); np_.click('.course[data-cat="drink"]')
    np_.click("#dish button[type=submit]"); time.sleep(0.8)
    ok("up to 3" in np_.inner_text("#dish-err"), "3-dish limit message")
    np_.click("[data-cancel-add]")
    # personal link moves identity to a new device
    link = np_.evaluate(f"'{B}/p/{pid}#me=' + JSON.parse(localStorage.getItem('bp:p:{pid}')).attendee_token")
    other = br.new_context(viewport={"width": 390, "height": 844}).new_page(); watch(other, "other-device")
    other.goto(link); other.wait_for_selector("#done-card")
    ok("#" not in other.url and "Priya" in other.inner_text("#you"), "personal #me link works on another device")
    other.goto(f"{B}/p/{pid}#host=AAAAAAAAAAAAAAAAAAAAAAAA"); other.wait_for_selector("#you"); time.sleep(0.5)
    ok(not other.is_visible("#host") and "Priya" in other.inner_text("#you"), "fake host link is rejected, identity kept")
    # host sees updates through polling, counts, units; host tools
    time.sleep(9)
    board = hp.inner_text("#board-body")
    ok("Veggie lasagna" in board and "Pesto pasta" in board, "host board updated by polling")
    ok("· 40" in hp.inner_text("#guests"), "host sees apartment numbers")
    hp.click("#host details summary"); hp.fill("#eloc", "Front lawn, 42 Elm St (rain: garage)"); hp.click("#edit-event button[type=submit]"); time.sleep(0.8)
    ok("rain: garage" in hp.inner_text("#event"), "host edits event details")
    hp.click('#host .stepper[data-cat="main"] button[data-step="1"]'); hp.click("[data-save-slots]"); time.sleep(0.8)
    ok(hp.is_visible("#done-card") or "Ryan" in hp.inner_text("#you"), "saving spots keeps the host's own panel")
    # XSS
    hp.click("[data-add-another]"); hp.fill("#dname", "<img src=x onerror=window.__x=1>"); hp.click('.course[data-cat="dessert"]'); hp.click("#dish button[type=submit]"); time.sleep(0.8)
    ok(hp.evaluate("window.__x") != 1 and hp.locator("#board img").count() == 0, "dish names are escaped")
    # host removes the guest
    hp.locator(f'#guests [data-remove-guest]').first.click(); time.sleep(0.8)
    ok("Priya" not in hp.inner_text("#guests") and "Veggie lasagna" not in hp.inner_text("#board-body"), "host removes a guest and their dishes")
    hp.screenshot(path=f"{OUT}/04_host_after.png", full_page=True)
    # focus survives a poll with no changes
    hp.focus("#board .open"); time.sleep(9)
    ok(hp.evaluate("document.activeElement.className") == "open", "focus survives polling")
    # flyer + labels
    fp = host.new_page(); watch(fp, "flyer"); fp.goto(f"{B}/p/{pid}/flyer"); fp.wait_for_selector(".flyer svg")
    ok("No smartphone" in fp.inner_text(".flyer"), "flyer has paper sign-up box")
    fp.screenshot(path=f"{OUT}/05_flyer.png", full_page=True); fp.locator(".flyer .qr").screenshot(path=f"{OUT}/qr.png")
    lp = host.new_page(); watch(lp, "labels"); lp.goto(f"{B}/p/{pid}/labels"); lp.wait_for_selector(".label-card")
    ok(lp.locator(".label-card").count() >= 2, "dish labels page")
    br.close()
import cv2
v, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread(f"{OUT}/qr.png"))
ok(v.endswith("/p/" + pid), "flyer QR decodes to the potluck link")
print("console errors:", errors or "none")
