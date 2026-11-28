/* Block Potluck — front end (vanilla JS, no build step). */
(function () {
  "use strict";

  const CATS = {
    main: { label: "Mains", one: "Main", emoji: "🍗", a: "a main" },
    side: { label: "Sides", one: "Side", emoji: "🥗", a: "a side" },
    dessert: { label: "Desserts", one: "Dessert", emoji: "🍰", a: "a dessert" },
    drink: { label: "Drinks", one: "Drink", emoji: "🥤", a: "drinks" },
    supplies: { label: "Plates & cups", one: "Plates & cups", emoji: "🍽️", a: "plates, cups, ice or chairs" },
  };
  const CAT_ORDER = ["main", "side", "dessert", "drink", "supplies"];
  const DIETS = ["vegetarian", "vegan", "gluten-free", "dairy-free", "nut-free", "halal"];
  const DIET_SHORT = {
    vegetarian: "Vegetarian", vegan: "Vegan", "gluten-free": "Gluten-free",
    "dairy-free": "Dairy-free", "nut-free": "Nut-free", halal: "Halal",
  };
  const DEFAULT_SLOTS = { main: 4, side: 4, dessert: 3, drink: 3, supplies: 2 };
  const POLL_MS = 8000;
  const TOKEN_OK = (t) => typeof t === "string" && /^[A-Za-z0-9_-]{16,64}$/.test(t);

  const app = document.getElementById("app");

  // ---------- small helpers ----------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
  const ico = (e) => `<span aria-hidden="true">${e}</span>`;
  const dietLabel = (needs) => needs.map((n) => DIET_SHORT[n] || n).join(" + ");
  // Vegan already means vegetarian and dairy-free, so don't repeat those tags
  const shownDiets = (diet) => diet.filter((t) => !(diet.includes("vegan") && (t === "vegetarian" || t === "dairy-free")));

  let toastTimer;
  function toast(msg, isErr) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.className = "show" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = ""; }, 3500);
  }

  const store = {
    get(key, fallback) {
      try { const v = localStorage.getItem("bp:" + key); return v ? JSON.parse(v) : fallback; }
      catch { return fallback; }
    },
    set(key, val) {
      try { localStorage.setItem("bp:" + key, JSON.stringify(val)); } catch { /* private mode */ }
    },
  };
  // In-memory fallback so the page still works when localStorage is blocked.
  const memCreds = {};
  const creds = (pid) => ({ ...(memCreds[pid] || {}), ...store.get("p:" + pid, {}) });
  const saveCreds = (pid, patch) => {
    memCreds[pid] = { ...(memCreds[pid] || {}), ...patch };
    store.set("p:" + pid, { ...store.get("p:" + pid, {}), ...patch });
  };
  function rememberPotluck(p) {
    const list = store.get("list", []).filter((x) => x.id !== p.id);
    list.unshift({ id: p.id, title: p.title, date: p.date });
    store.set("list", list.slice(0, 12));
  }

  async function api(method, path, body, pid) {
    const headers = { "Content-Type": "application/json" };
    if (pid) {
      const c = creds(pid);
      if (TOKEN_OK(c.attendee_token)) headers["X-Token"] = c.attendee_token;
      if (TOKEN_OK(c.admin_token)) headers["X-Admin-Token"] = c.admin_token;
    }
    let res;
    try {
      res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    } catch {
      const e = new Error("Can't reach the server. Check your connection.");
      e.status = 0; throw e;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const e = new Error(data.message || "Something went wrong.");
      e.status = res.status; e.data = data; throw e;
    }
    return data;
  }

  function fmtTime(t) {
    const [h, mi] = t.split(":").map(Number);
    if (Number.isNaN(h)) return t;
    return new Date(2000, 0, 1, h || 0, mi || 0).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  }
  function parseDate(date) {
    const [y, m, d] = (date || "").split("-").map(Number);
    if (!y || !m || !d) return null;
    return new Date(y, m - 1, d);
  }
  const yearOpt = (dt) => (dt.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {});
  function fmtDate(date, time) {
    const dt = parseDate(date);
    if (!dt) return time ? fmtTime(time) : "";
    const ds = dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", ...yearOpt(dt) });
    return time ? `${ds} · ${fmtTime(time)}` : ds;
  }
  function fmtDateLong(date, time) {
    const dt = parseDate(date);
    if (!dt) return time ? fmtTime(time) : "";
    const ds = dt.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", ...yearOpt(dt) });
    return time ? `${ds} at ${fmtTime(time)}` : ds;
  }
  const myTz = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { return ""; } };
  // "(Pacific time)" when the viewer is in a different time zone than the event
  function tzNote(p) {
    if (!p.tz || !p.time || p.tz === myTz()) return "";
    try {
      const name = new Intl.DateTimeFormat(undefined, { timeZone: p.tz, timeZoneName: "long" })
        .formatToParts(new Date()).find((x) => x.type === "timeZoneName")?.value || p.tz;
      return ` (${name.replace(/ Standard| Daylight/, "")})`;
    } catch { return ""; }
  }
  // Wall-clock time in an IANA zone -> UTC Date (no libraries needed)
  function zonedToUtc(y, mo, d, h, mi, tz) {
    const guess = Date.UTC(y, mo, d, h, mi);
    if (!tz) return new Date(y, mo, d, h, mi);
    try {
      const offsetAt = (ms) => {
        const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23",
          year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
          .formatToParts(new Date(ms)).map((x) => [x.type, x.value]));
        return Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour, +parts.minute) - ms;
      };
      let t = guess - offsetAt(guess);
      t = guess - offsetAt(t);
      return new Date(t);
    } catch { return new Date(y, mo, d, h, mi); }
  }

  const chipsHTML = (name, legend, selected = []) => `
    <fieldset><legend>${legend}</legend><div class="chips">${DIETS.map((d) =>
      `<label class="chip"><input type="checkbox" name="${name}" value="${d}" ${selected.includes(d) ? "checked" : ""}><span>${DIET_SHORT[d]}</span></label>`
    ).join("")}</div></fieldset>`;
  const checked = (form, name) => $$(`input[name="${name}"]:checked`, form).map((i) => i.value);

  function stepperHTML(slots) {
    return `<div class="steppers">${CAT_ORDER.map((c) => `
      <div class="stepper" data-cat="${c}">
        <span class="name">${ico(CATS[c].emoji)} ${CATS[c].label}</span>
        <span class="ctl">
          <button type="button" data-step="-1" aria-label="Fewer ${CATS[c].label}">−</button>
          <output aria-live="polite" aria-label="${CATS[c].label} spots">${slots[c] ?? 0}</output>
          <button type="button" data-step="1" aria-label="More ${CATS[c].label}">+</button>
        </span>
      </div>`).join("")}</div>`;
  }
  function wireSteppers(root) {
    $$(".stepper", root).forEach((row) => {
      row.addEventListener("click", (e) => {
        const b = e.target.closest("button[data-step]");
        if (!b) return;
        const out = $("output", row);
        out.textContent = Math.max(0, Math.min(30, Number(out.textContent) + Number(b.dataset.step)));
      });
    });
  }
  const readSteppers = (root) => Object.fromEntries($$(".stepper", root).map((r) => [r.dataset.cat, Number($("output", r).textContent)]));

  const topbar = (home) => `<header class="topbar"><a class="logo" href="/" data-nav><img src="/static/favicon.svg" alt="">Block Potluck</a>
    <nav class="nav" aria-label="Main">${home ? `<span id="nav-demo"></span>` : ""}<a class="btn ink small" href="${home ? "#create" : "/#create"}">Start a potluck</a></nav></header>`;

  // Add-to-calendar file (no accounts needed for a reminder)
  function icsFor(p) {
    const dt = parseDate(p.date);
    if (!dt) return null;
    const [h, mi] = (p.time || "17:00").split(":").map(Number);
    const start = zonedToUtc(dt.getFullYear(), dt.getMonth(), dt.getDate(), h || 0, mi || 0, p.tz);
    const end = new Date(start.getTime() + 3 * 3600e3);
    const f = (d) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
    const clean = (s) => String(s || "").replace(/([,;\\])/g, "\\$1").replace(/\n/g, "\\n");
    return ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Block Potluck//EN", "BEGIN:VEVENT",
      `UID:${p.id}@blockpotluck`, `DTSTAMP:${f(new Date())}`, `DTSTART:${f(start)}`, `DTEND:${f(end)}`,
      `SUMMARY:${clean(p.title)}`, `LOCATION:${clean(p.location)}`,
      `DESCRIPTION:${clean((p.description ? p.description + "\n\n" : "") + location.origin + "/p/" + p.id)}`,
      "END:VEVENT", "END:VCALENDAR"].join("\r\n");
  }
  function downloadIcs(p) {
    const ics = icsFor(p);
    if (!ics) return toast("This potluck doesn't have a date yet.", true);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([ics], { type: "text/calendar" }));
    a.download = "potluck.ics";
    document.body.appendChild(a); a.click(); a.remove();
  }

  // ---------- router ----------
  let navSeq = 0;   // bumps on every navigation; stale async work checks it and bails out
  function route() {
    navSeq++;
    clearInterval(pollTimer);
    clearFx();
    ui = {}; state = null; lastJson = "";
    const path = location.pathname.replace(/\/+$/, "") || "/";
    const params = new URLSearchParams(location.search);
    let m;
    if ((m = path.match(/^\/p\/([\w-]+)(?:\/(flyer|labels))?$/))) {
      const pid = m[1];
      // Personal links: #me=<attendee token>; host links also carry #host=<admin token>.
      // (Older links used ?me= / ?host=. The #part is never sent to the server or in Referer.)
      const hash = new URLSearchParams(location.hash.slice(1));
      const cand = {
        admin_token: hash.get("host") || params.get("host"),
        attendee_token: hash.get("me") || params.get("me"),
      };
      const isNew = params.get("new") === "1";
      if (cand.admin_token || cand.attendee_token || isNew || location.hash) {
        history.replaceState(null, "", location.pathname);   // keep secrets out of history/screenshots
      }
      if (m[2] === "flyer") return renderFlyer(pid);
      if (m[2] === "labels") return renderLabels(pid);
      const seq = navSeq;
      return adoptLinkTokens(pid, cand).then(() => { if (seq === navSeq) renderPotluck(pid, isNew); });
    }
    return renderHome();
  }
  function go(url) { history.pushState(null, "", url); route(); window.scrollTo(0, 0); }
  window.addEventListener("popstate", route);
  window.addEventListener("hashchange", () => { if (location.pathname.startsWith("/p/")) route(); });
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-print]")) { window.print(); return; }
    const a = e.target.closest("a[data-nav]");
    if (a && !e.metaKey && !e.ctrlKey && !e.shiftKey) { e.preventDefault(); go(a.getAttribute("href")); }
  });

  // Only save tokens from a link after the server confirms they're real, and never
  // silently replace a different identity this device already has.
  async function adoptLinkTokens(pid, cand) {
    const adm = TOKEN_OK(cand.admin_token) ? cand.admin_token : null;
    const me = TOKEN_OK(cand.attendee_token) ? cand.attendee_token : null;
    if (!adm && !me) return;
    const have = creds(pid);
    if ((!adm || adm === have.admin_token) && (!me || me === have.attendee_token)) return;
    let r;
    try {
      const headers = {};
      if (adm) headers["X-Admin-Token"] = adm;
      if (me) headers["X-Token"] = me;
      const res = await fetch(`/api/potlucks/${pid}`, { headers });
      if (!res.ok) return;
      r = await res.json();
    } catch { return; }
    const patch = {};
    if (adm && r.is_admin) patch.admin_token = adm;
    if (me && r.me) {
      if (have.attendee_token && have.attendee_token !== me) {
        if (window.confirm(`This link signs you in as “${r.me.name}”. Switch this device to ${r.me.name}?`)) patch.attendee_token = me;
      } else patch.attendee_token = me;
    }
    if (Object.keys(patch).length) saveCreds(pid, patch);
    else toast("That personal link didn't work. It may be from a removed guest.", true);
  }

  // ---------- home ----------
  let fxTimers = [];
  const clearFx = () => { fxTimers.forEach((t) => clearTimeout(t)); fxTimers = []; };
  const later = (fn, ms) => fxTimers.push(setTimeout(fn, ms));
  const reducedMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  async function renderHome() {
    document.title = "Block Potluck — get your street to eat together";
    const mine = store.get("list", []);
    app.innerHTML = `
      <div class="wrap">
        ${topbar(true)}
        <section class="hero">
          <div>
            <h1>Get your <span class="rot" id="rot"><span>street</span><span aria-hidden="true">building</span><span aria-hidden="true">block</span><span aria-hidden="true">dorm floor</span></span> to <span class="hl">actually eat together.</span></h1>
            <p class="lede">Start a potluck in a minute and share one link or a flyer. Neighbors sign up without an app or an account, and the menu balances itself: no five bags of chips, and always something your vegan neighbor can eat.</p>
            <div class="hero-cta">
              <a class="btn primary" href="#create">Start a potluck</a>
              <span id="demo-cta"></span>
            </div>
          </div>
          <div class="demo-stack">
          <div class="sheet-demo" aria-label="Example: a potluck sign-up sheet filling itself in" role="img">
            <div class="clip" aria-hidden="true"></div>
            <h3>Maple Court Winter Potluck</h3>
            <div class="sub">Sun, Dec 13, 5:30 PM, in the courtyard</div>
            <div aria-hidden="true">
              <div class="course-title"><span>Mains</span><span id="d-count">1 / 3</span></div>
              <div id="d-mains">
                <div class="ln"><b>Baked mac &amp; cheese</b><span class="who">Ryan</span></div>
                <div class="ln empty">Open spot</div>
                <div class="ln empty">Open spot</div>
              </div>
              <div class="demo-alert warn" id="d-alert">No main labeled vegan yet, and someone coming needs one.</div>
            </div>
          </div>
          <div class="typing-card" aria-hidden="true" id="d-typing-card">
            <div class="tc-label">A neighbor is signing up…</div>
            <div class="demo-typing" id="d-type"><span id="d-text"></span><span class="caret"></span></div>
            <div id="d-dup"></div>
          </div>
          </div>
        </section>

        <ol class="steps" aria-label="How it works">
          <li><b>Start a potluck</b><span>Pick a date and how many mains, sides, desserts and drinks you need.</span></li>
          <li><b>Share one link</b><span>Drop it in the group chat, or print the flyer with a QR code for the lobby.</span></li>
          <li><b>Neighbors sign up</b><span>They see what's still needed and get nudged toward what helps most.</span></li>
        </ol>

        <section class="bento" aria-label="What it does">
          <div class="b-dup">
            <h3>Catches duplicate dishes</h3>
            <p>Someone types "Mac n cheese" when "Baked mac &amp; cheese" is already on the list? They get a heads-up before it's added.</p>
            <div class="mini" aria-hidden="true"><span class="pill">Baked mac &amp; cheese</span><span class="pill clash">Mac n cheese: already coming</span></div>
          </div>
          <div class="b-diet">
            <h3>Plans around every diet</h3>
            <p>Neighbors share what they can't eat, privately. The page shows which diets still need a dish, never who has them.</p>
            <div class="mini" aria-hidden="true"><span class="pill ok">Vegan: 2 dishes</span><span class="pill ok">Halal: 1 main</span><span class="pill clash">Gluten-free: no main yet</span></div>
          </div>
          <div class="b-slots">
            <h3>Courses fill up, then close</h3>
            <p>Set three dessert spots, get three desserts.</p>
            <div class="meter" aria-hidden="true"><i></i></div>
          </div>
          <div class="b-flyer">
            <div>
              <h3>Works for neighbors without smartphones</h3>
              <p>The printable flyer has a QR code and a paper sign-up box. On the day, print a label for each dish with its diet tags and allergens.</p>
            </div>
            <div class="mini-qr" aria-hidden="true">${QR.svg(location.origin, { scale: 3, border: 1 })}</div>
          </div>
        </section>

        <section class="create-wrap" id="create-section">
          <div>
            <h2>Start yours</h2>
            <p>It takes about a minute. You'll get a link to share and a flyer to print. Nobody needs an account, including you.</p>
            ${mine.length ? `<div class="card mypotlucks" style="margin-top:20px"><h2>Your potlucks</h2>${mine.map((p) =>
              `<a href="/p/${esc(p.id)}" data-nav><span>${esc(p.title)}</span><span class="muted small">${esc(fmtDate(p.date))}</span></a>`).join("")}</div>` : ""}
          </div>
          <form class="card gingham" id="create" novalidate>
            <label for="title" style="margin-top:0">Potluck name</label>
            <input type="text" id="title" name="title" maxlength="80" placeholder="Maple Court Winter Potluck" required>
            <div class="field-row">
              <div><label for="date">Date</label><input type="date" id="date" name="date" min="${new Date().toLocaleDateString("en-CA")}" required></div>
              <div><label for="time">Time</label><input type="time" id="time" name="time" value="17:30"></div>
            </div>
            <label for="location">Where</label>
            <input type="text" id="location" name="location" maxlength="120" placeholder="Courtyard, 1200 Maple Ave" required>
            <label for="description">Note for neighbors <span class="opt">(optional)</span></label>
            <textarea id="description" name="description" maxlength="500" placeholder="Bring a dish, meet the neighbors! Kids and dogs welcome."></textarea>

            <h3>How many of each?</h3>
            ${stepperHTML(DEFAULT_SLOTS)}

            <h3>About you (the host)</h3>
            <div class="field-row">
              <div><label for="hname">Your first name</label><input type="text" id="hname" maxlength="40" placeholder="Ryan" autocomplete="given-name" required></div>
              <div><label for="hunit">Apt or house # <span class="opt">(optional)</span></label><input type="text" id="hunit" maxlength="30" placeholder="2B"></div>
            </div>
            <label for="hsize">How many people, including you?</label>
            <input type="number" id="hsize" min="1" max="12" value="1" inputmode="numeric">
            ${chipsHTML("hneeds", 'Does anyone in your group avoid certain foods? <span class="opt">(optional)</span>')}
            <div id="create-err" role="alert"></div>
            <button class="btn primary block" type="submit">Start potluck</button>
          </form>
        </section>
        <p class="footer">Built for the CSC Winter Sparkathon. Free and open source.</p>
      </div>`;

    const form = $("#create");
    wireSteppers(form);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("#create-err");
      err.innerHTML = "";
      const title = $("#title").value.trim();
      const hname = $("#hname").value.trim();
      const missing = !title ? ["#title", "Give your potluck a name."]
        : !$("#date").value ? ["#date", "Pick a date so neighbors can plan."]
        : !$("#location").value.trim() ? ["#location", "Add where it is (an address or a spot like \"the courtyard\")."]
        : !hname ? ["#hname", "Add your name so neighbors know who's hosting."] : null;
      if (missing) {
        err.innerHTML = `<div class="alert err">${esc(missing[1])}</div>`;
        $(missing[0]).focus();
        return;
      }
      const slots = readSteppers(form);
      if (!Object.values(slots).some((n) => n > 0)) {
        err.innerHTML = `<div class="alert err">Add at least one dish spot.</div>`;
        return;
      }
      const btn = $("button[type=submit]", form);
      if (btn.disabled) return;
      btn.disabled = true; btn.textContent = "Starting…";
      try {
        const res = await api("POST", "/api/potlucks", {
          title, date: $("#date").value, time: $("#time").value,
          location: $("#location").value, description: $("#description").value, slots, tz: myTz(),
          host: { name: hname, unit: $("#hunit").value, party_size: Number($("#hsize").value) || 1, needs: checked(form, "hneeds") },
        });
        saveCreds(res.id, { admin_token: res.admin_token, attendee_token: res.attendee_token });
        rememberPotluck({ id: res.id, title, date: $("#date").value });
        go(`/p/${res.id}?new=1`);
      } catch (ex) {
        err.innerHTML = `<div class="alert err">${esc(ex.message)}</div>`;
        btn.disabled = false; btn.textContent = "Start potluck";
      }
    });

    if (location.hash === "#create") later(() => $("#create-section")?.scrollIntoView(), 50);
    startHeroDemo();
    try {
      const cfg = await api("GET", "/api/config");
      if (cfg.demo_id) {
        const link = `<a class="btn" href="/p/${esc(cfg.demo_id)}" data-nav>See a live example</a>`;
        const slot = $("#demo-cta");
        if (slot) slot.outerHTML = link;
        const nav = $("#nav-demo");
        if (nav) nav.outerHTML = `<a href="/p/${esc(cfg.demo_id)}" data-nav>See an example</a>`;
      }
    } catch { /* optional */ }
  }

  // Rotating word + a sign-up sheet that fills itself in (the one orchestrated motion moment).
  function startHeroDemo() {
    const seq = navSeq;
    const alive = () => seq === navSeq && document.body.contains($("#d-mains"));
    if (reducedMotion()) {
      $("#d-mains").innerHTML = `<div class="ln"><b>Baked mac &amp; cheese</b><span class="who">Ryan</span></div>
        <div class="ln"><b>Chana masala</b><span class="who">Priya · vegan</span></div><div class="ln empty">Open spot</div>`;
      $("#d-count").textContent = "2 / 3";
      $("#d-alert").className = "demo-alert good"; $("#d-alert").textContent = "Everyone coming has a main they can eat.";
      $("#d-typing-card").remove();
      return;
    }
    // rotating word (the box resizes to the current word so there's no gap)
    const words = $$("#rot > span"), rot = $("#rot");
    let wi = 0;
    rot.style.width = words[0].offsetWidth + "px";
    // web fonts change word widths: re-measure once they've loaded
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (alive()) rot.style.width = words[wi].offsetWidth + "px"; });
    const rotate = () => {
      if (!alive()) return;
      const cur = words[wi], next = words[(wi + 1) % words.length];
      rot.style.width = next.offsetWidth + "px";
      cur.classList.add("out"); cur.setAttribute("aria-hidden", "true");
      next.classList.remove("out"); next.removeAttribute("aria-hidden");
      later(() => cur.classList.remove("out"), 500);
      wi = (wi + 1) % words.length;
      later(rotate, 2400);
    };
    later(rotate, 2400);
    // the sheet
    const type = (text, i, done) => {
      if (!alive()) return;
      $("#d-text").textContent = text.slice(0, i);
      if (i < text.length) later(() => type(text, i + 1, done), 70 + Math.random() * 60);
      else later(done, 500);
    };
    const reset = () => {
      if (!alive()) return;
      $("#d-mains").innerHTML = `<div class="ln"><b>Baked mac &amp; cheese</b><span class="who">Ryan</span></div><div class="ln empty">Open spot</div><div class="ln empty">Open spot</div>`;
      $("#d-count").textContent = "1 / 3";
      $("#d-alert").className = "demo-alert warn";
      $("#d-alert").textContent = "No main labeled vegan yet, and someone coming needs one.";
      $("#d-dup").innerHTML = ""; $("#d-text").textContent = "";
      later(step1, 1200);
    };
    const step1 = () => type("Chana masala (vegan)", 0, () => {
      if (!alive()) return;
      $("#d-mains").children[1].outerHTML = `<div class="ln new"><b>Chana masala</b><span class="who">Priya · vegan</span></div>`;
      $("#d-count").textContent = "2 / 3"; $("#d-text").textContent = "";
      later(() => { if (!alive()) return; $("#d-alert").className = "demo-alert good"; $("#d-alert").textContent = "Everyone coming has a main they can eat."; }, 500);
      later(step2, 1800);
    });
    const step2 = () => type("Mac n cheese", 0, () => {
      if (!alive()) return;
      $("#d-dup").innerHTML = `<div class="demo-dup">Heads up: someone's already bringing <b>Baked mac &amp; cheese</b>.</div>`;
      later(() => { if (!alive()) return; $("#d-text").textContent = ""; $("#d-dup").innerHTML = ""; later(step3, 600); }, 2200);
    });
    const step3 = () => type("Lemon chicken", 0, () => {
      if (!alive()) return;
      $("#d-mains").children[2].outerHTML = `<div class="ln new"><b>Lemon chicken</b><span class="who">Marcus</span></div>`;
      $("#d-count").textContent = "3 / 3"; $("#d-text").textContent = "";
      later(reset, 3600);
    });
    later(step1, 1400);
  }

  // A small confetti burst from an element (used when a dish is signed up).
  function spark(fromEl) {
    if (reducedMotion() || !fromEl) return;
    const r = fromEl.getBoundingClientRect();
    const colors = ["#c2331b", "#2e6b45", "#ffe066", "#17231d"];
    for (let i = 0; i < 18; i++) {
      const p = document.createElement("i");
      p.className = "spark";
      const a = (Math.PI * 2 * i) / 18, d = 50 + Math.random() * 60;
      p.style.left = `${r.left + r.width / 2}px`; p.style.top = `${r.top + 24}px`;
      p.style.background = colors[i % colors.length];
      p.style.setProperty("--dx", `${Math.cos(a) * d}px`); p.style.setProperty("--dy", `${Math.sin(a) * d}px`);
      p.style.setProperty("--rot", `${Math.random() * 360}deg`);
      document.body.appendChild(p);
      setTimeout(() => p.remove(), 900);
    }
  }

  // ---------- potluck page ----------
  let pollTimer;
  let state = null;       // latest server data
  let ui = {};            // per-page UI state
  let lastJson = "";

  async function renderPotluck(pid, isNew) {
    const seq = navSeq;
    ui = { pid, isNew, youKey: null, course: null, editing: false, adding: false, busy: false };
    app.innerHTML = `<div class="wrap">${topbar()}<p class="loading">Loading potluck…</p></div>`;
    let first;
    try {
      first = await api("GET", `/api/potlucks/${pid}`, null, pid);
    } catch (e) {
      if (seq !== navSeq) return;
      app.innerHTML = `<div class="wrap">${topbar()}<div class="card"><h2>Hmm, can't open that potluck</h2><p>${esc(e.message)}</p><a class="btn" href="/" data-nav>Start a new one</a></div></div>`;
      return;
    }
    if (seq !== navSeq) return;   // user navigated away while loading
    state = first; lastJson = JSON.stringify(state);
    rememberPotluck(state.potluck);
    const shareUrl = `${location.origin}/p/${pid}`;
    app.innerHTML = `
      <div class="wrap">
        ${topbar()}
        <div class="grid">
          <main class="stack">
            <section class="card event gingham" id="event"></section>
            ${isNew ? `
            <section class="card live">
              <h2>${ico("🎉")} Your potluck is live!</h2>
              <div>Send this link to your neighbors (group chat, building email, Nextdoor), or print the flyer.</div>
              <div class="share"><input type="text" readonly value="${esc(shareUrl)}" aria-label="Share link"><button class="btn primary" data-copy="${esc(shareUrl)}">Copy</button></div>
              <p class="note">You're the host on this device. <button class="linkbtn" data-save-host>Save your host link</button> so you can manage it from another phone too.</p>
            </section>` : ""}
            <section class="stats" id="stats" aria-label="Summary"></section>
            <section id="board" aria-labelledby="menu-h"><h2 class="section-h" id="menu-h">The menu</h2><div id="board-body" class="menu-grid"></div></section>
          </main>
          <aside class="side stack">
            <section class="card" id="you"></section>
            <section class="card" id="coverage"></section>
            <section class="card" id="guests"></section>
            <section class="card" id="host" hidden></section>
          </aside>
        </div>
        <p class="footer">Allergen and diet labels are self-reported by whoever brings the dish. If you have a serious allergy, check with the cook. Made with Block Potluck.</p>
      </div>`;

    paint();
    clearInterval(pollTimer);
    pollTimer = setInterval(refresh, POLL_MS);
  }

  async function refresh() {
    const pid = ui.pid, seq = navSeq;
    if (!pid || document.hidden) return;
    try {
      const next = await api("GET", `/api/potlucks/${pid}`, null, pid);
      if (seq !== navSeq || ui.pid !== pid) return;   // navigated away mid-request
      const j = JSON.stringify(next);
      if (j === lastJson) return;                 // nothing changed: don't touch the DOM
      lastJson = j; state = next;
      paint();
    } catch (e) {
      if (e.status === 404 && seq === navSeq) {
        clearInterval(pollTimer);
        toast("This potluck was removed.", true);
      }
    }
  }

  function paint() {
    if (!state) return;
    paintEvent(); paintStats(); paintBoard(); paintYou(); paintCoverage(); paintGuests(); paintHost();
  }

  function stillNeeded() {
    return state.summary.slots
      .filter((s) => s.needed - s.filled > 0)
      .map((s) => s.category === "supplies" ? "plates & cups"
        : `${s.needed - s.filled} ${(s.needed - s.filled === 1 ? CATS[s.category].one : CATS[s.category].label).toLowerCase()}`);
  }

  function paintEvent() {
    const p = state.potluck;
    const insider = state.is_admin || state.me;
    document.title = `${p.title} · Block Potluck`;
    const needed = stillNeeded();
    const gap = state.summary.coverage.find((c) => c.status === "gap");
    const mainOpen = state.summary.slots.some((s) => s.category === "main" && s.needed > s.filled);
    const mainSuggestion = gap && mainOpen ? state.summary.suggestions.findIndex((s) =>
      s.category === "main" && gap.needs.every((need) => s.diet.includes(need))) : -1;
    $("#event").innerHTML = `
      <h1>${esc(p.title)}</h1>
      <div class="meta">
        ${p.date || p.time ? `<span>${ico("📅")} ${esc(fmtDate(p.date, p.time) + tzNote(p))}</span>` : ""}
        ${p.location ? `<span>${ico("📍")} ${esc(p.location)}</span>` : ""}
        ${p.host_name ? `<span>${ico("👋")} Hosted by ${esc(p.host_name)}</span>` : ""}
      </div>
      ${p.description ? `<p class="desc">${esc(p.description)}</p>` : ""}
      <p class="needed">${needed.length ? `Still needed: <b>${esc(needed.join(" · "))}</b>` : "Every dish spot is filled. Thanks, neighbors!"}</p>
      ${p.is_past ? `<div class="alert warn">${ico("📅")} This potluck already happened, so sign-ups are closed.</div>` : ""}
      ${!p.is_past && gap ? `
        <div class="gap-banner" role="status">
          <span>${ico("⚠️")} ${gap.needs.length > 2 ? "No main dish yet that fits everyone's food needs." : `No main dish labeled ${esc(dietLabel(gap.needs).toLowerCase())} yet, and someone coming needs one.`}
            ${mainOpen ? "Can you bring one?" : state.is_admin ? "Open another main spot under Host tools." : "Ask the host to open another main spot."}</span>
          ${mainSuggestion >= 0 ? `<button class="btn small" data-suggest="${mainSuggestion}">I'll bring it</button>` : ""}
        </div>` : ""}
      <div class="actions" style="margin-top:14px">
        <button class="btn small ${insider ? "primary" : ""}" data-share>Invite neighbors</button>
        <a class="btn small" href="/p/${esc(p.id)}/flyer" data-nav>Print flyer</a>
        ${p.date ? `<button class="btn small" data-ics>Add to calendar</button>` : ""}
      </div>`;
  }

  function paintStats() {
    const s = state.summary;
    $("#stats").innerHTML = `
      <div class="stat"><b>${s.households}</b><span>${s.households === 1 ? "household" : "households"} coming</span></div>
      <div class="stat"><b>${s.people}</b><span>${s.people === 1 ? "person" : "people"} total</span></div>
      <div class="stat"><b>${s.open_spots}</b><span>dish ${s.open_spots === 1 ? "spot" : "spots"} open</span></div>`;
  }

  function paintBoard() {
    const { summary, dishes, is_admin } = state;
    const byCat = {};
    dishes.forEach((d) => (byCat[d.category] = byCat[d.category] || []).push(d));
    const html = summary.slots.map((s) => {
      const list = byCat[s.category] || [];
      const left = Math.max(s.needed - s.filled, 0);
      const over = Math.max(s.filled - s.needed, 0);
      const pct = s.needed ? Math.min(100, (s.filled / s.needed) * 100) : 100;
      const status = left === 0 ? (list.length ? `Covered${over ? `, ${over} extra` : ""}` : "No spots")
        : `${left} open`;
      return `
        <article class="course-card c-${s.category} ${left === 0 ? "is-full" : ""}">
          <header class="cc-head">
            <span class="cc-ico" aria-hidden="true">${CATS[s.category].emoji}</span>
            <h3>${CATS[s.category].label}</h3>
            <span class="cc-count" aria-label="${s.filled} of ${s.needed} filled, ${status}">${s.filled}<span>/${s.needed}</span></span>
          </header>
          <div class="bar ${left === 0 ? "done" : ""}" aria-hidden="true"><i style="width:${pct}%"></i></div>
          ${list.length ? `<ul class="dishlist">${list.map((d) => `<li>${dishHTML(d, is_admin)}</li>`).join("")}</ul>`
            : `<p class="cc-empty">Nothing yet. Be the first!</p>`}
          ${left ? `<button class="open" data-claim="${s.category}">+ Bring ${CATS[s.category].a} <span class="muted">(${left} open)</span></button>`
            : `<p class="cc-done">${ico("✓")} ${CATS[s.category].label} are covered${over ? ` (${over} extra)` : ""}</p>`}
        </article>`;
    }).join("");
    $("#board-body").innerHTML = html || `<p class="muted">No dish spots yet.</p>`;
  }

  function dishHTML(d, isAdmin) {
    const tags = shownDiets(d.diet).map((t) => `<span class="tag">${DIET_SHORT[t]}</span>`).join("");
    const contains = d.contains ? `<div class="contains">${ico("⚠")} Contains ${esc(d.contains)}</div>` : "";
    const canRemove = d.mine || isAdmin;
    return `
      <div class="dish ${d.mine ? "mine" : ""}">
        <div class="body">
          <div class="name">${esc(d.name)}${d.serves ? ` <span class="muted small">· feeds ~${d.serves}</span>` : ""}</div>
          <div class="by">${d.mine ? "You" : esc(d.by)}${d.by_unit ? " · " + esc(d.by_unit) : ""}</div>
          ${tags ? `<div class="tags">${tags}</div>` : ""}${contains}
        </div>
        ${canRemove ? `<button class="x" title="Remove dish" aria-label="Remove ${esc(d.name)}" data-remove="${d.id}">✕</button>` : ""}
      </div>`;
  }

  function paintCoverage() {
    const cov = state.summary.coverage;
    $("#coverage").innerHTML = `
      <h2>Can everyone eat?</h2>
      ${cov.length ? `<ul class="cov">${cov.map((c) => {
        const what = dietLabel(c.needs);
        const detail = c.status === "gap" ? `<b style="color:var(--red)">No main labeled ${esc(what.toLowerCase())} yet.</b>`
          : c.status === "thin" ? `<b style="color:var(--amber)">Only ${plural(c.dishes, "dish", "dishes")} so far</b> (${plural(c.mains, "main")}).`
          : `${plural(c.dishes, "dish", "dishes")} fit, including ${plural(c.mains, "main")}.`;
        return `<li><span class="dot ${c.status}" aria-hidden="true"></span><div>
          <b>${esc(what)}</b>
          ${c.households ? `<span class="muted small">· ${plural(c.households, "household")} (${plural(c.people, "person", "people")})</span>` : ""}<br>
          <span class="small">${detail}</span>
        </div></li>`;
      }).join("")}</ul>`
        : `<p class="muted small">No food needs shared yet. When neighbors join, the diets that need covering show up here, not who has them.</p>`}
      ${state.is_admin && (state.summary.host_hints || []).length ? state.summary.host_hints.map((h) => `<div class="alert warn">${ico("💡")} ${esc(h)}</div>`).join("") : ""}
      ${cov.length && state.is_admin ? `<p class="note">Only you (the host) see how many households have each need.</p>` : ""}`;
  }

  function paintGuests() {
    const a = state.attendees;
    $("#guests").innerHTML = `
      <h2>Who's coming <span class="muted small">(${a.length})</span></h2>
      <ul class="guests">${a.map((g) => `<li><span>${esc(g.name)}${g.is_host ? ` <span class="tag">Host</span>` : ""}${g.unit ? ` <span class="muted small">· ${esc(g.unit)}</span>` : ""}</span>
        <span class="row" style="gap:4px">${g.party_size ? `<span class="muted small">${plural(g.party_size, "person", "people")}</span>` : ""}
        ${state.is_admin && !g.is_host ? `<button class="x guest-x" title="Remove guest" aria-label="Remove ${esc(g.name)} from the guest list" data-remove-guest="${g.id}">✕</button>` : ""}</span></li>`).join("")}</ul>
      ${state.is_admin ? `<p class="note">Only you (the host) see apartment numbers and group sizes.</p>` : ""}`;
  }

  function paintHost() {
    const el = $("#host");
    if (!state.is_admin) { el.hidden = true; el.dataset.ready = ""; return; }
    el.hidden = false;
    if (el.dataset.ready) return;     // don't clobber edits in progress
    el.dataset.ready = "1";
    const p = state.potluck;
    el.innerHTML = `
      <h2>Host tools</h2>
      <details>
        <summary><b>Edit event details</b></summary>
        <form id="edit-event" novalidate>
          <label for="etitle">Potluck name</label><input type="text" id="etitle" maxlength="80" value="${esc(p.title)}">
          <div class="field-row">
            <div><label for="edate">Date</label><input type="date" id="edate" value="${esc(p.date || "")}"></div>
            <div><label for="etime">Time</label><input type="time" id="etime" value="${esc(p.time || "")}"></div>
          </div>
          <label for="eloc">Where</label><input type="text" id="eloc" maxlength="120" value="${esc(p.location || "")}">
          <label for="edesc">Note for neighbors</label><textarea id="edesc" maxlength="500">${esc(p.description || "")}</textarea>
          <button class="btn small primary" type="submit" style="margin-top:10px">Save details</button>
        </form>
      </details>
      <h3>Dish spots</h3>
      ${stepperHTML(p.slots)}
      <button class="btn small" style="margin-top:10px" data-save-slots>Save spots</button>
      <h3>On the day</h3>
      <p class="small" style="margin:0 0 8px"><a href="/p/${esc(p.id)}/labels" data-nav>Print dish labels</a>: one card per dish with its diet tags and allergens, to put next to the food.</p>
      <p class="note">You can remove any dish with ✕. <button class="linkbtn" data-save-host>Save your host link</button> (you need it to manage this potluck from another phone).</p>
      <h3>Done with it?</h3>
      <button class="btn small danger" data-delete-potluck>Delete this potluck</button>
      <p class="note">Removes the page, the guest list and every dish for good.</p>`;
    wireSteppers(el);
    $("#edit-event", el).addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        state = await api("PATCH", `/api/potlucks/${ui.pid}`, {
          title: $("#etitle").value, date: $("#edate").value, time: $("#etime").value,
          location: $("#eloc").value, description: $("#edesc").value,
        }, ui.pid);
        lastJson = JSON.stringify(state);
        toast("Details saved");
        paint();
      } catch (ex) { toast(ex.message, true); }
    });
  }

  // ----- "You" panel -----
  function youMode() {
    if (state.potluck.is_past) return state.me && state.dishes.some((d) => d.mine) ? "done" : "closed";
    const anyOpen = state.summary.slots.some((s) => s.needed > s.filled);
    if (!state.me) return "join";
    if (ui.editing) return "edit";
    const mine = state.dishes.some((d) => d.mine);
    if (mine && !ui.adding) return "done";
    return anyOpen ? "form" : "allfull";
  }

  function paintYou() {
    const el = $("#you");
    const me = state.me;
    const mode = youMode();
    const key = `${mode}:${me ? me.id : ""}`;   // modes: join, edit, done, form, allfull, closed
    if (ui.youKey === key) { updateYouLive(); return; }
    ui.youKey = key;

    if (mode === "closed") {
      el.innerHTML = `<h2>Sign-ups are closed</h2><p class="muted">This potluck already happened. Thanks to everyone who came!</p>`;
      return;
    }
    if (mode === "allfull") {
      el.innerHTML = `
        <div class="done-card"><h3>${ico("🎉")} Every dish spot is filled</h3>
        <p class="small" style="margin:6px 0 0">You're on the guest list, so just come and enjoy. ${esc(whenWhere())}</p></div>
        <p class="note">On the guest list as ${esc(me.name)}. <button class="linkbtn" data-edit-me>Change my info</button> · <button class="linkbtn" data-leave>Can't make it?</button></p>`;
      return;
    }
    if (mode === "join") {
      el.innerHTML = `
        <h2>Step 1 of 2: Tell us you're coming</h2>
        <form id="join" novalidate>
          <div class="field-row">
            <div><label for="jname">Your first name</label><input type="text" id="jname" maxlength="40" placeholder="Priya" autocomplete="given-name" required></div>
            <div><label for="junit">Apt or house # <span class="opt">(optional)</span></label><input type="text" id="junit" maxlength="30" placeholder="4A"></div>
          </div>
          <label for="jsize">How many people, including you?</label>
          <input type="number" id="jsize" min="1" max="12" value="1" inputmode="numeric">
          ${chipsHTML("jneeds", 'Does anyone in your group avoid certain foods? <span class="opt">(optional)</span>')}
          <label class="check"><input type="checkbox" id="jprivate"> Only share my food needs with the host</label>
          <p class="note">${ico("🔒")} Neighbors see which diets still need a dish, not who has them. In a small group they might be able to guess, so you can keep your needs between you and the host. Only the host sees your apartment number and group size.</p>
          <div id="join-err" role="alert"></div>
          <button class="btn primary block" type="submit">I'm coming</button>
        </form>`;
      $("#join").addEventListener("submit", onJoin);
      return;
    }

    if (mode === "edit") {
      el.innerHTML = `
        <h2>Your info</h2>
        <form id="editme" novalidate>
          <div class="field-row">
            <div><label for="ename">First name</label><input type="text" id="ename" maxlength="40" value="${esc(me.name)}"></div>
            <div><label for="eunit">Apt or house #</label><input type="text" id="eunit" maxlength="30" value="${esc(me.unit || "")}"></div>
          </div>
          <label for="esize">How many people, including you?</label>
          <input type="number" id="esize" min="1" max="12" value="${me.party_size}">
          ${chipsHTML("eneeds", "Foods your group avoids", me.needs)}
          <label class="check"><input type="checkbox" id="eprivate" ${me.needs_private ? "checked" : ""}> Only share my food needs with the host</label>
          <button class="btn primary block" type="submit">Save</button>
          <div class="row" style="justify-content:space-between;margin-top:8px">
            <button type="button" class="btn ghost small" data-cancel-edit>Cancel</button>
            <button type="button" class="btn ghost small" data-leave style="color:var(--red)">Can't make it? Leave the guest list</button>
          </div>
        </form>`;
      $("#editme").addEventListener("submit", onEditMe);
      return;
    }

    if (mode === "done") {
      el.innerHTML = `
        <div class="done-card" tabindex="-1" id="done-card">
          <h3>${ico("✅")} You're all set, ${esc(me.name)}!</h3>
          <div id="my-dishes"></div>
          <p class="small" style="margin:8px 0 0">${esc(whenWhere())}</p>
          <div class="row">
            <button class="btn small primary" data-save-me>Save my link</button>
            <button class="btn small" data-add-another>Bring another dish</button>
          </div>
          <p class="note">Text yourself your link to change your dish later from any phone.</p>
        </div>
        <p class="note">On the guest list as ${esc(me.name)}. <button class="linkbtn" data-edit-me>Change my info</button> · <button class="linkbtn" data-leave>Can't make it?</button></p>`;
      updateYouLive();
      return;
    }

    // mode === "form"
    const hasDish = state.dishes.some((d) => d.mine);
    el.innerHTML = `
      <h2>${hasDish ? "Bring another dish" : "Step 2 of 2: Pick something to bring"}</h2>
      <h3 style="margin-top:4px">What would help most</h3>
      <div class="suggest" id="suggest"></div>
      <form id="dish" novalidate>
        <label for="dname">Your dish</label>
        <input type="text" id="dname" maxlength="80" placeholder="e.g. Chicken enchiladas" autocomplete="off">
        <div id="dup" aria-live="polite"></div>
        <fieldset><legend>Course</legend><div class="courses" id="courses"></div></fieldset>
        ${chipsHTML("ddiet", 'Is your dish any of these? <span class="opt">(tap all that apply)</span>')}
        <div class="field-row">
          <div><label for="dcontains">Allergens in it <span class="opt">(optional)</span></label><input type="text" id="dcontains" maxlength="120" placeholder="e.g. nuts, dairy"></div>
          <div><label for="dserves">Feeds about how many? <span class="opt">(optional)</span></label><input type="number" id="dserves" min="1" max="200" placeholder="10" inputmode="numeric"></div>
        </div>
        <div id="dish-err" role="alert"></div>
        <button class="btn primary block" type="submit">I'll bring this</button>
        ${hasDish ? `<button type="button" class="btn ghost block" data-cancel-add style="margin-top:6px">Cancel</button>` : ""}
      </form>
      <p class="note">On the guest list as ${esc(me.name)}. <button class="linkbtn" data-edit-me>Change my info</button></p>`;

    const form = $("#dish");
    form.addEventListener("submit", onAddDish);
    let t;
    $("#dname").addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(checkSimilar, 350);
    });
    $("#courses").addEventListener("click", (e) => {
      const b = e.target.closest(".course");
      if (!b || b.disabled) return;
      ui.course = b.dataset.cat;
      updateCourseButtons();
      if ($("#dname").value.trim().length >= 3) checkSimilar();
    });
    updateYouLive();
  }

  function whenWhere() {
    const p = state.potluck;
    const when = fmtDateLong(p.date, p.time);
    return [when && `See you ${when}`, p.location].filter(Boolean).join(", ") + (when || p.location ? "." : "");
  }

  function updateYouLive() {
    if (!state.me || ui.editing) return;
    const md = $("#my-dishes");
    if (md) {
      const mine = state.dishes.filter((d) => d.mine);
      md.innerHTML = `You're bringing:<ul>${mine.map((d) => `<li><span><b>${esc(d.name)}</b> <span class="muted small">(${esc(CATS[d.category].one)})</span></span>
        <button class="btn ghost small" data-remove="${d.id}" aria-label="Remove ${esc(d.name)}">Remove</button></li>`).join("")}</ul>`;
    }
    const sg = $("#suggest");
    if (sg) {
      const s = state.summary.suggestions;
      sg.innerHTML = s.length ? s.map((x, i) =>
        `<button type="button" data-suggest="${i}"><b>${ico(CATS[x.category].emoji)} ${esc(x.text)}</b><span>${esc(x.why)}</span></button>`).join("")
        : `<p class="muted small" style="margin:0">Every spot is filled. Nice work, neighbors!</p>`;
    }
    updateCourseButtons();
  }

  function updateCourseButtons() {
    const box = $("#courses");
    if (!box) return;
    const slots = state.summary.slots.filter((s) => s.needed > 0);
    const avail = slots.filter((s) => s.needed - s.filled > 0).map((s) => s.category);
    if (ui.course && !avail.includes(ui.course)) ui.course = null;
    box.innerHTML = slots.map((s) => {
      const left = s.needed - s.filled;
      const sel = ui.course === s.category;
      return `<button type="button" class="course ${sel ? "selected" : ""}" data-cat="${s.category}" aria-pressed="${sel}" ${left <= 0 ? "disabled" : ""}>
        ${ico(CATS[s.category].emoji)} ${CATS[s.category].one}<small>${left > 0 ? left + " left" : "Full ✓"}</small></button>`;
    }).join("");
  }

  async function checkSimilar() {
    const box = $("#dup");
    const name = $("#dname")?.value.trim() || "";
    if (!box) return;
    if (name.length < 3) { box.innerHTML = ""; return; }
    try {
      const q = `name=${encodeURIComponent(name)}${ui.course ? "&category=" + ui.course : ""}`;
      const r = await api("GET", `/api/potlucks/${ui.pid}/similar?${q}`, null, ui.pid);
      if ($("#dname")?.value.trim() !== name) return; // stale
      box.innerHTML = r.matches.length
        ? `<div class="alert warn">Heads up: ${r.matches[0].mine ? "you're" : "someone's"} already bringing <b>${esc(r.matches[0].name)}</b>${r.matches.length > 1 ? ` (and ${r.matches.length - 1} similar)` : ""}. Maybe pick something different?</div>`
        : "";
    } catch { box.innerHTML = ""; }
  }

  async function onJoin(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const name = $("#jname").value.trim();
    const err = $("#join-err");
    if (!name) { err.innerHTML = `<div class="alert err">Add your first name so neighbors know who's coming.</div>`; $("#jname").focus(); return; }
    const btn = $("button[type=submit]", form);
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const r = await api("POST", `/api/potlucks/${ui.pid}/attendees`, {
        name, unit: $("#junit").value, party_size: Number($("#jsize").value) || 1, needs: checked(form, "jneeds"),
        needs_private: $("#jprivate").checked,
      }, ui.pid);
      saveCreds(ui.pid, { attendee_token: r.attendee_token });
      toast("You're on the list! Now pick something to bring.");
      await refresh();
      $("#you")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (ex) {
      err.innerHTML = `<div class="alert err">${esc(ex.message)}</div>`;
      btn.disabled = false;
    }
  }

  async function onEditMe(e) {
    e.preventDefault();
    const form = e.currentTarget;
    try {
      await api("PATCH", `/api/potlucks/${ui.pid}/me`, {
        name: $("#ename").value, unit: $("#eunit").value,
        party_size: Number($("#esize").value) || 1, needs: checked(form, "eneeds"),
        needs_private: $("#eprivate").checked,
      }, ui.pid);
      ui.editing = false;
      toast("Saved");
      await refresh();
      paintYou();
    } catch (ex) { toast(ex.message, true); }
  }

  async function onAddDish(e, confirmDuplicate) {
    if (e) e.preventDefault();
    const form = $("#dish");
    const err = $("#dish-err");
    if (!form || ui.busy) return;
    err.innerHTML = "";
    const name = $("#dname").value.trim();
    if (!name) { err.innerHTML = `<div class="alert err">What are you bringing?</div>`; $("#dname").focus(); return; }
    if (!ui.course) { err.innerHTML = `<div class="alert err">Pick a course for your dish.</div>`; $("#courses button:not([disabled])")?.focus(); return; }
    const btn = $("button[type=submit]", form);
    ui.busy = true; btn.disabled = true;
    try {
      await api("POST", `/api/potlucks/${ui.pid}/dishes`, {
        name, category: ui.course, diet: checked(form, "ddiet"),
        contains: $("#dcontains").value, serves: $("#dserves").value || null,
        confirm_duplicate: !!confirmDuplicate,
      }, ui.pid);
      ui.course = null; ui.adding = false;
      await refresh();
      paintYou();
      const you = $("#you");
      you?.scrollIntoView({ behavior: "smooth", block: "start" });
      const dc = $("#done-card");
      if (dc) { dc.focus({ preventScroll: true }); dc.classList.add("pop"); setTimeout(() => spark(dc), 350); }
      toast(`Thanks! You're bringing ${name}.`);
    } catch (ex) {
      if (ex.status === 409 && ex.data?.error === "similar") {
        err.innerHTML = `<div class="alert warn">${esc(ex.message)} Is yours different?
          <div class="row"><button type="button" class="btn small primary" data-confirm-dup>Yes, add mine anyway</button>
          <button type="button" class="btn small" data-pick-other>I'll pick something else</button></div></div>`;
      } else {
        err.innerHTML = `<div class="alert err">${esc(ex.message)}</div>`;
        if (ex.status === 409) refresh();
      }
    } finally {
      ui.busy = false;
      if (btn.isConnected) btn.disabled = false;
    }
  }

  async function copyText(text, msg) {
    try { await navigator.clipboard.writeText(text); toast(msg || "Copied!"); }
    catch { window.prompt("Copy this link:", text); }
  }
  async function shareOrCopy(title, text, url, copiedMsg) {
    if (navigator.share) {
      try { await navigator.share({ title, text, url }); return; } catch (e) { if (e && e.name === "AbortError") return; }
    }
    copyText(url, copiedMsg);
  }

  async function onPageClick(e) {
    const t = e.target;
    let b;
    if ((b = t.closest("[data-copy]"))) return copyText(b.dataset.copy, "Link copied! Paste it in your group chat.");
    if (t.closest("[data-save-host]")) {
      const c = creds(ui.pid);
      const url = `${location.origin}/p/${ui.pid}#host=${c.admin_token}${c.attendee_token ? "&me=" + c.attendee_token : ""}`;
      return shareOrCopy("Host link (private)", `Private host link for ${state.potluck.title}. Don't share it.`, url,
        "Private host link copied. Keep it somewhere safe and don't share it.");
    }
    if (t.closest("[data-save-me]")) {
      const c = creds(ui.pid);
      return shareOrCopy("My potluck link", `My link for ${state.potluck.title} (lets me change my dish):`,
        `${location.origin}/p/${ui.pid}#me=${c.attendee_token}`, "Your personal link is copied. Text it to yourself.");
    }
    if (t.closest("[data-share]")) {
      const p = state.potluck;
      return shareOrCopy(p.title, `Join our potluck: ${p.title}${p.date ? " on " + fmtDate(p.date, p.time) : ""}. Sign up for a dish here:`,
        `${location.origin}/p/${ui.pid}`, "Link copied! Paste it in your group chat.");
    }
    if (t.closest("[data-ics]")) return downloadIcs(state.potluck);
    if ((b = t.closest("[data-remove]"))) {
      const d = state.dishes.find((x) => String(x.id) === b.dataset.remove);
      if (!d || !window.confirm(`Remove “${d.name}”?`)) return;
      try { await api("DELETE", `/api/potlucks/${ui.pid}/dishes/${d.id}`, null, ui.pid); toast("Removed"); await refresh(); }
      catch (ex) { toast(ex.message, true); refresh(); }
      return;
    }
    if ((b = t.closest("[data-claim]")) || (b = t.closest("[data-suggest]"))) {
      if (!state.me) {
        toast("Add your name first, then pick a dish.");
        $("#you").scrollIntoView({ behavior: "smooth", block: "start" });
        setTimeout(() => $("#jname")?.focus({ preventScroll: true }), 300);
        return;
      }
      let course = b.dataset.claim, diet = null;
      if (!course) {
        const s = state.summary.suggestions[Number(b.dataset.suggest)];
        if (!s) return;
        course = s.category; diet = s.diet;
      }
      ui.editing = false; ui.adding = true;
      paintYou();
      ui.course = course;
      if (diet) $$('input[name="ddiet"]').forEach((i) => { i.checked = diet.includes(i.value); });
      updateCourseButtons();
      $("#you").scrollIntoView({ behavior: "smooth", block: "start" });
      setTimeout(() => $("#dname")?.focus({ preventScroll: true }), 300);
      return;
    }
    if ((b = t.closest("[data-remove-guest]"))) {
      const g = state.attendees.find((x) => String(x.id) === b.dataset.removeGuest);
      if (!g || !window.confirm(`Remove ${g.name} from the guest list? Their dishes will be removed too.`)) return;
      try { await api("DELETE", `/api/potlucks/${ui.pid}/attendees/${g.id}`, null, ui.pid); toast("Guest removed"); await refresh(); }
      catch (ex) { toast(ex.message, true); refresh(); }
      return;
    }
    if (t.closest("[data-add-another]")) { ui.adding = true; paintYou(); $("#dname")?.focus(); return; }
    if (t.closest("[data-cancel-add]")) { ui.adding = false; paintYou(); return; }
    if (t.closest("[data-confirm-dup]")) return onAddDish(null, true);
    if (t.closest("[data-pick-other]")) { $("#dish-err").innerHTML = ""; $("#dname").select(); return; }
    if (t.closest("[data-edit-me]")) { ui.editing = true; paintYou(); return; }
    if (t.closest("[data-cancel-edit]")) { ui.editing = false; paintYou(); return; }
    if (t.closest("[data-leave]")) {
      if (!window.confirm("Leave the guest list? Any dishes you signed up for will be removed too.")) return;
      try {
        await api("DELETE", `/api/potlucks/${ui.pid}/me`, null, ui.pid);
        saveCreds(ui.pid, { attendee_token: null });
        ui.editing = false; ui.adding = false;
        toast("You left the guest list");
        await refresh();
      } catch (ex) { toast(ex.message, true); }
      return;
    }
    if (t.closest("[data-delete-potluck]")) {
      if (!window.confirm(`Delete “${state.potluck.title}” for everyone? This can't be undone.`)) return;
      try {
        await api("DELETE", `/api/potlucks/${ui.pid}`, null, ui.pid);
        store.set("list", store.get("list", []).filter((x) => x.id !== ui.pid));
        store.set("p:" + ui.pid, {});
        toast("Potluck deleted");
        go("/");
      } catch (ex) { toast(ex.message, true); }
      return;
    }
    if (t.closest("[data-save-slots]")) {
      try {
        state = await api("PATCH", `/api/potlucks/${ui.pid}`, { slots: readSteppers($("#host")) }, ui.pid);
        lastJson = JSON.stringify(state);
        toast("Spots updated");
        paint();
      } catch (ex) { toast(ex.message, true); }
    }
  }

  // ---------- flyer ----------
  async function renderFlyer(pid) {
    const seq = navSeq;
    app.innerHTML = `<p class="loading">Loading flyer…</p>`;
    let data;
    try { data = await api("GET", `/api/potlucks/${pid}`, null, pid); }
    catch (e) { if (seq !== navSeq) return; app.innerHTML = `<div class="wrap">${topbar()}<div class="card">${esc(e.message)}</div></div>`; return; }
    if (seq !== navSeq) return;
    const p = data.potluck;
    const url = `${location.origin}/p/${pid}`;
    document.title = `Flyer · ${p.title}`;
    const cats = data.summary.slots.filter((s) => s.needed > s.filled).map((s) => CATS[s.category].label.toLowerCase());
    app.innerHTML = `
      <div class="flyer-page">
        <div class="flyer-actions">
          <a class="btn" href="/p/${esc(pid)}" data-nav>← Back</a>
          <button class="btn primary" data-print>Print flyer</button>
        </div>
        <article class="flyer gingham">
          <div class="kicker">You're invited to a neighborhood potluck</div>
          <h1>${esc(p.title)}</h1>
          ${p.date || p.time ? `<div class="when">${esc(fmtDateLong(p.date, p.time))}</div>` : ""}
          ${p.location ? `<div class="where">${esc(p.location)}</div>` : ""}
          ${p.description ? `<p class="desc">${esc(p.description)}</p>` : ""}
          <div class="qr">${QR.svg(url, { scale: 6 })}</div>
          <div class="scan">Scan to sign up for a dish</div>
          <div class="url">${esc(url.replace(/^https?:\/\//, ""))}</div>
          <div class="how"><span>${ico("🍲")} Bring one dish to share</span><span>${ico("📱")} No app or account</span><span>${ico("🥦")} Tell us your diet, we'll plan for it</span></div>
          ${cats.length ? `<p class="muted small" style="margin-top:14px">We need ${esc(cats.join(", "))}</p>` : ""}
          <section class="paper">
            <h2>No smartphone? Sign up here.</h2>
            <p class="small muted" style="margin:0 0 6px">Write your name, apartment, what you'll bring, and any foods you avoid. ${p.host_name ? esc(p.host_name) + " (the host)" : "The host"} will add you.</p>
            <div class="lines">${"<div></div>".repeat(8)}</div>
          </section>
        </article>
      </div>`;
  }

  // ---------- dish labels (print for the day of) ----------
  async function renderLabels(pid) {
    const seq = navSeq;
    app.innerHTML = `<p class="loading">Loading labels…</p>`;
    let data;
    try { data = await api("GET", `/api/potlucks/${pid}`, null, pid); }
    catch (e) { if (seq !== navSeq) return; app.innerHTML = `<div class="wrap">${topbar()}<div class="card">${esc(e.message)}</div></div>`; return; }
    if (seq !== navSeq) return;
    document.title = `Dish labels · ${data.potluck.title}`;
    const food = data.dishes.filter((d) => d.category !== "supplies");
    app.innerHTML = `
      <div class="flyer-page">
        <div class="flyer-actions">
          <a class="btn" href="/p/${esc(pid)}" data-nav>← Back</a>
          <button class="btn primary" data-print>Print labels</button>
        </div>
        ${food.length ? `<div class="labels">${food.map((d) => `
          <div class="label-card">
            <div class="dn">${esc(d.name)}</div>
            <div class="tags">${shownDiets(d.diet).map((t) => `<span class="tag">${DIET_SHORT[t]}</span>`).join("") || `<span class="muted small">No diet tags</span>`}</div>
            ${d.contains ? `<div class="warn">Contains: ${esc(d.contains)}</div>` : ""}
            <div class="who">from ${esc(d.by)}</div>
          </div>`).join("")}</div>
          <p class="note" style="text-align:center">Labels are self-reported by each cook. Ask them if you have a serious allergy.</p>`
        : `<div class="card">No dishes yet. Labels appear here once neighbors sign up.</div>`}
      </div>`;
  }

  app.addEventListener("click", (e) => { if (ui.pid && state) onPageClick(e); });
  route();
})();
