/* Block Potluck — front end (vanilla JS, no build step). */
(function () {
  "use strict";

  const CATS = {
    main: { label: "Mains", one: "Main", emoji: "🍗", bring: "Bring a main" },
    side: { label: "Sides", one: "Side", emoji: "🥗", bring: "Bring a side" },
    dessert: { label: "Desserts", one: "Dessert", emoji: "🍰", bring: "Bring a dessert" },
    drink: { label: "Drinks", one: "Drink", emoji: "🥤", bring: "Bring drinks" },
    supplies: { label: "Supplies", one: "Supplies", emoji: "🍽️", bring: "Bring plates, cups, ice or chairs" },
  };
  const CAT_ORDER = ["main", "side", "dessert", "drink", "supplies"];
  const DIETS = ["vegetarian", "vegan", "gluten-free", "dairy-free", "nut-free", "halal"];
  const DIET_SHORT = {
    vegetarian: "Vegetarian", vegan: "Vegan", "gluten-free": "Gluten-free",
    "dairy-free": "Dairy-free", "nut-free": "Nut-free", halal: "Halal",
  };
  const DEFAULT_SLOTS = { main: 4, side: 4, dessert: 3, drink: 3, supplies: 2 };
  const POLL_MS = 5000;

  const app = document.getElementById("app");

  // ---------- small helpers ----------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;

  let toastTimer;
  function toast(msg, isErr) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.className = "show" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = ""; }, 3200);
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
  const creds = (pid) => store.get("p:" + pid, {});
  const saveCreds = (pid, patch) => store.set("p:" + pid, { ...creds(pid), ...patch });
  function rememberPotluck(p) {
    const list = store.get("list", []).filter((x) => x.id !== p.id);
    list.unshift({ id: p.id, title: p.title, date: p.date });
    store.set("list", list.slice(0, 12));
  }

  async function api(method, path, body, pid) {
    const headers = { "Content-Type": "application/json" };
    if (pid) {
      const c = creds(pid);
      if (c.attendee_token) headers["X-Token"] = c.attendee_token;
      if (c.admin_token) headers["X-Admin-Token"] = c.admin_token;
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

  function fmtDate(date, time) {
    if (!date) return time ? fmtTime(time) : "";
    const [y, m, d] = date.split("-").map(Number);
    const dt = new Date(y, (m || 1) - 1, d || 1);
    const ds = dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
    return time ? `${ds} · ${fmtTime(time)}` : ds;
  }
  function fmtTime(t) {
    const [h, mi] = t.split(":").map(Number);
    const dt = new Date(2000, 0, 1, h || 0, mi || 0);
    return dt.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  }
  function fmtDateLong(date, time) {
    if (!date) return time ? fmtTime(time) : "";
    const [y, m, d] = date.split("-").map(Number);
    const ds = new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
    return time ? `${ds} at ${fmtTime(time)}` : ds;
  }

  const chipsHTML = (name, selected = []) => `<div class="chips">${DIETS.map((d) =>
    `<label class="chip"><input type="checkbox" name="${name}" value="${d}" ${selected.includes(d) ? "checked" : ""}><span>${DIET_SHORT[d]}</span></label>`
  ).join("")}</div>`;
  const checked = (form, name) => $$(`input[name="${name}"]:checked`, form).map((i) => i.value);

  function stepperHTML(slots) {
    return `<div class="steppers">${CAT_ORDER.map((c) => `
      <div class="stepper" data-cat="${c}">
        <span class="name">${CATS[c].emoji} ${CATS[c].label}</span>
        <span class="ctl">
          <button type="button" data-step="-1" aria-label="Fewer ${CATS[c].label}">−</button>
          <output>${slots[c] ?? 0}</output>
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

  const topbar = (extra = "") => `<header class="topbar"><a class="logo" href="/"><img src="/static/favicon.svg" alt="">Block Potluck</a>${extra}</header>`;

  // ---------- router ----------
  function route() {
    clearInterval(pollTimer);
    ui = {}; state = null;
    const path = location.pathname.replace(/\/+$/, "") || "/";
    const params = new URLSearchParams(location.search);
    let m;
    if ((m = path.match(/^\/p\/([\w-]+)\/flyer$/))) return renderFlyer(m[1]);
    if ((m = path.match(/^\/p\/([\w-]+)$/))) {
      const pid = m[1];
      if (params.get("host")) {
        saveCreds(pid, { admin_token: params.get("host"), ...(params.get("me") ? { attendee_token: params.get("me") } : {}) });
        history.replaceState(null, "", `/p/${pid}`);
      }
      const isNew = params.get("new") === "1";
      if (isNew) history.replaceState(null, "", `/p/${pid}`);
      return renderPotluck(pid, isNew);
    }
    return renderHome();
  }
  function go(url) { history.pushState(null, "", url); route(); window.scrollTo(0, 0); }
  window.addEventListener("popstate", route);
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-nav]");
    if (a && !e.metaKey && !e.ctrlKey) { e.preventDefault(); go(a.getAttribute("href")); }
  });

  // ---------- home ----------
  function renderHome() {
    document.title = "Block Potluck — get your street to eat together";
    const mine = store.get("list", []);
    app.innerHTML = `
      <div class="wrap">
        ${topbar()}
        <section class="hero">
          <div>
            <h1>Get your street to <em>actually</em> eat together.</h1>
            <p class="lede">Start a neighborhood potluck in a minute. Neighbors sign up with a link: no app, no accounts. Block Potluck keeps the menu balanced so you don't end up with five bags of chips.</p>
            <ul class="features">
              <li><span class="ico">🧩</span><div><b>Course slots, not chaos</b><span class="muted">You choose how many mains, sides, desserts and drinks you need. Full courses close automatically.</span></div></li>
              <li><span class="ico">🔁</span><div><b>No duplicate dishes</b><span class="muted">"Mac n cheese" and "Baked mac &amp; cheese"? We catch it before the second one is added.</span></div></li>
              <li><span class="ico">🥦</span><div><b>Something everyone can eat</b><span class="muted">Neighbors share dietary needs anonymously. The app flags gaps and tells the next person what to bring.</span></div></li>
              <li><span class="ico">📄</span><div><b>Printable flyer with QR code</b><span class="muted">Tape it in the lobby or on a lamppost. Not every neighbor is in the group chat.</span></div></li>
            </ul>
            ${mine.length ? `<div class="card mypotlucks"><h2>Your potlucks</h2>${mine.map((p) =>
              `<a href="/p/${esc(p.id)}" data-nav><span>${esc(p.title)}</span><span class="muted small">${esc(fmtDate(p.date))}</span></a>`).join("")}</div>` : ""}
          </div>
          <form class="card" id="create" novalidate>
            <h2>Start a potluck</h2>
            <label for="title">Potluck name</label>
            <input type="text" id="title" name="title" maxlength="80" placeholder="Maple Court Winter Potluck" required>
            <div class="field-row">
              <div><label for="date">Date</label><input type="date" id="date" name="date"></div>
              <div><label for="time">Time</label><input type="time" id="time" name="time" value="17:30"></div>
            </div>
            <label for="location">Where</label>
            <input type="text" id="location" name="location" maxlength="120" placeholder="Courtyard, 1200 Maple Ave">
            <label for="description">Note for neighbors <span class="opt">(optional)</span></label>
            <textarea id="description" name="description" maxlength="500" placeholder="Bring a dish, meet the neighbors! Kids and dogs welcome."></textarea>

            <h3>How many of each?</h3>
            ${stepperHTML(DEFAULT_SLOTS)}

            <h3>About you (the host)</h3>
            <div class="field-row">
              <div><label for="hname">Your name</label><input type="text" id="hname" maxlength="40" placeholder="Ryan" required></div>
              <div><label for="hunit">Unit / house <span class="opt">(optional)</span></label><input type="text" id="hunit" maxlength="30" placeholder="2B"></div>
            </div>
            <label for="hsize">People in your household coming</label>
            <input type="number" id="hsize" min="1" max="20" value="1" inputmode="numeric">
            <label>Your dietary needs <span class="opt">(optional)</span></label>
            ${chipsHTML("hneeds")}
            <div id="create-err"></div>
            <button class="btn primary block" type="submit">Start potluck →</button>
          </form>
        </section>
        <p class="footer">Built for the CSC Winter Sparkathon · Free and open source</p>
      </div>`;

    const form = $("#create");
    wireSteppers(form);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("#create-err");
      err.innerHTML = "";
      const title = $("#title").value.trim();
      const hname = $("#hname").value.trim();
      if (!title || !hname) {
        err.innerHTML = `<div class="alert err">${!title ? "Give your potluck a name." : "Add your name so neighbors know who's hosting."}</div>`;
        (!title ? $("#title") : $("#hname")).focus();
        return;
      }
      const btn = $("button[type=submit]", form);
      btn.disabled = true; btn.textContent = "Starting…";
      try {
        const res = await api("POST", "/api/potlucks", {
          title, date: $("#date").value, time: $("#time").value,
          location: $("#location").value, description: $("#description").value,
          slots: readSteppers(form),
          host: { name: hname, unit: $("#hunit").value, party_size: Number($("#hsize").value) || 1, needs: checked(form, "hneeds") },
        });
        saveCreds(res.id, { admin_token: res.admin_token, attendee_token: res.attendee_token });
        rememberPotluck({ id: res.id, title, date: $("#date").value });
        go(`/p/${res.id}?new=1`);
      } catch (ex) {
        err.innerHTML = `<div class="alert err">${esc(ex.message)}</div>`;
        btn.disabled = false; btn.textContent = "Start potluck →";
      }
    });
  }

  // ---------- potluck page ----------
  let pollTimer;
  let state = null;       // latest server data
  let ui = {};            // per-page UI state

  async function renderPotluck(pid, isNew) {
    ui = { pid, isNew, youKey: null, course: null, confirmDup: false, editing: false };
    app.innerHTML = `<div class="wrap">${topbar()}<p class="loading">Loading potluck…</p></div>`;
    try {
      state = await api("GET", `/api/potlucks/${pid}`, null, pid);
    } catch (e) {
      app.innerHTML = `<div class="wrap">${topbar()}<div class="card"><h2>Hmm, can't open that potluck</h2><p>${esc(e.message)}</p><a class="btn" href="/" data-nav>Start a new one</a></div></div>`;
      return;
    }
    rememberPotluck(state.potluck);
    const shareUrl = `${location.origin}/p/${pid}`;
    app.innerHTML = `
      <div class="wrap">
        ${topbar()}
        <div class="grid">
          <main class="stack">
            <section class="card event" id="event"></section>
            ${isNew ? `
            <section class="card live">
              <h2>🎉 Your potluck is live!</h2>
              <div>Send this link to your neighbors (group chat, building email, Nextdoor), or print the flyer.</div>
              <div class="share"><input type="text" readonly value="${esc(shareUrl)}" aria-label="Share link"><button class="btn primary" data-copy="${esc(shareUrl)}">Copy</button></div>
              <p class="note">You're the host on this device. To manage it from another phone or laptop, open your <button class="linkbtn" data-copy-host>private host link</button>.</p>
            </section>` : ""}
            <section class="stats" id="stats"></section>
            <section class="card" id="board"><h2>The menu</h2><div id="board-body"></div></section>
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
    pollTimer = setInterval(refresh, POLL_MS);
  }

  async function refresh() {
    if (!ui.pid || document.hidden) return;
    try {
      state = await api("GET", `/api/potlucks/${ui.pid}`, null, ui.pid);
      paint();
    } catch { /* keep last state; try again next tick */ }
  }

  function paint() {
    if (!state) return;
    paintEvent(); paintStats(); paintBoard(); paintYou(); paintCoverage(); paintGuests(); paintHost();
  }

  function paintEvent() {
    const p = state.potluck;
    document.title = `${p.title} · Block Potluck`;
    $("#event").innerHTML = `
      <h1>${esc(p.title)}</h1>
      <div class="meta">
        ${p.date || p.time ? `<span>📅 ${esc(fmtDate(p.date, p.time))}</span>` : ""}
        ${p.location ? `<span>📍 ${esc(p.location)}</span>` : ""}
        ${p.host_name ? `<span>👋 Hosted by ${esc(p.host_name)}</span>` : ""}
      </div>
      ${p.description ? `<p class="desc">${esc(p.description)}</p>` : ""}
      <div class="actions">
        <button class="btn primary small" data-share>Invite neighbors</button>
        <a class="btn small" href="/p/${esc(p.id)}/flyer" data-nav>Print flyer</a>
      </div>`;
  }

  function paintStats() {
    const s = state.summary;
    $("#stats").innerHTML = `
      <div class="stat"><b>${s.households}</b><span>households in</span></div>
      <div class="stat"><b>${s.people}</b><span>people coming</span></div>
      <div class="stat"><b>${s.servings ? "~" + s.servings : "–"}</b><span>servings of food</span></div>
      <div class="stat"><b>${s.open_spots}</b><span>open dish spots</span></div>`;
  }

  function paintBoard() {
    const { summary, dishes, is_admin } = state;
    const byCat = {};
    dishes.forEach((d) => (byCat[d.category] = byCat[d.category] || []).push(d));
    const html = summary.slots.map((s) => {
      const list = byCat[s.category] || [];
      const left = Math.max(s.needed - s.filled, 0);
      const pct = s.needed ? Math.min(100, (s.filled / s.needed) * 100) : 100;
      const opens = Array.from({ length: Math.min(left, 3) }, () =>
        `<button class="open" data-claim="${s.category}">+ Open spot. ${CATS[s.category].bring}</button>`).join("");
      return `
        <div class="course-block">
          <div class="course-head"><h3>${CATS[s.category].emoji} ${CATS[s.category].label}</h3><span class="count">${s.filled} / ${s.needed}</span></div>
          <div class="bar ${left === 0 ? "done" : ""}"><i style="width:${pct}%"></i></div>
          ${list.map((d) => dishHTML(d, is_admin)).join("")}
          ${opens}
          ${left > 3 ? `<div class="note">+ ${left - 3} more open</div>` : ""}
          ${left === 0 && list.length ? `<div class="note">✓ ${CATS[s.category].label} are covered</div>` : ""}
        </div>`;
    }).join("");
    $("#board-body").innerHTML = html || `<p class="muted">No dish spots yet.</p>`;
  }

  function dishHTML(d, isAdmin) {
    const tags = d.diet.filter((t) => !(t === "vegetarian" && d.diet.includes("vegan")))
      .map((t) => `<span class="tag">${DIET_SHORT[t]}</span>`).join("");
    const contains = d.contains ? `<span class="tag warn">Contains: ${esc(d.contains)}</span>` : "";
    const canRemove = d.mine || isAdmin;
    return `
      <div class="dish ${d.mine ? "mine" : ""}">
        <div class="body">
          <div class="name">${esc(d.name)}${d.serves ? ` <span class="muted small">· serves ${d.serves}</span>` : ""}</div>
          <div class="by">${d.mine ? "You" : esc(d.by)}${d.by_unit ? " · " + esc(d.by_unit) : ""}</div>
          ${tags || contains ? `<div class="tags">${tags}${contains}</div>` : ""}
        </div>
        ${canRemove ? `<button class="x" title="Remove dish" aria-label="Remove ${esc(d.name)}" data-remove="${d.id}">✕</button>` : ""}
      </div>`;
  }

  function paintCoverage() {
    const cov = state.summary.coverage;
    $("#coverage").innerHTML = `
      <h2>Dietary check</h2>
      ${cov.length ? `<ul class="cov">${cov.map((c) => `
        <li><span class="dot ${c.status}"></span><div>
          <b>${esc(c.needs.map((n) => DIET_SHORT[n]).join(" + "))}</b>
          <span class="muted small">· ${plural(c.households, "household")} (${plural(c.people, "person", "people")})</span><br>
          <span class="small">${c.status === "gap" ? `<b style="color:var(--red)">No main yet.</b> ` : ""}${plural(c.dishes, "dish", "dishes")} fit, ${plural(c.mains, "main")}</span>
        </div></li>`).join("")}</ul>`
        : `<p class="muted small">No dietary needs shared yet. When neighbors join, their needs show up here anonymously so the menu works for everyone.</p>`}`;
  }

  function paintGuests() {
    const a = state.attendees;
    $("#guests").innerHTML = `
      <h2>Who's coming <span class="muted small">(${a.length})</span></h2>
      <ul class="guests">${a.map((g) => `<li><span>${esc(g.name)}${g.unit ? ` <span class="muted small">· ${esc(g.unit)}</span>` : ""}</span><span class="muted small">${plural(g.party_size, "person", "people")}</span></li>`).join("")}</ul>`;
  }

  function paintHost() {
    const el = $("#host");
    if (!state.is_admin) { el.hidden = true; return; }
    el.hidden = false;
    if (el.dataset.ready) return;     // don't clobber steppers mid-edit
    el.dataset.ready = "1";
    el.innerHTML = `
      <h2>Host tools</h2>
      <p class="small muted">Change how many spots each course has. You can also remove any dish with ✕.</p>
      ${stepperHTML(state.potluck.slots)}
      <button class="btn small" style="margin-top:10px" data-save-slots>Save spots</button>
      <p class="note">Manage from another device: <button class="linkbtn" data-copy-host>copy private host link</button></p>`;
    wireSteppers(el);
  }

  // ----- "You" panel: join form, or bring-a-dish form -----
  function paintYou() {
    const el = $("#you");
    const me = state.me;
    const key = me ? `in:${me.id}:${ui.editing}` : "out";
    if (ui.youKey === key) { updateYouLive(); return; }
    ui.youKey = key;

    if (!me) {
      el.innerHTML = `
        <h2>Join this potluck</h2>
        <form id="join" novalidate>
          <div class="field-row">
            <div><label for="jname">Your name</label><input type="text" id="jname" maxlength="40" placeholder="Priya" required></div>
            <div><label for="junit">Unit / house <span class="opt">(opt.)</span></label><input type="text" id="junit" maxlength="30" placeholder="4A"></div>
          </div>
          <label for="jsize">People in your household coming</label>
          <input type="number" id="jsize" min="1" max="20" value="1" inputmode="numeric">
          <label>Dietary needs in your household <span class="opt">(optional)</span></label>
          ${chipsHTML("jneeds")}
          <p class="note">🔒 Dietary needs are shown to neighbors only as anonymous counts, never next to your name.</p>
          <div id="join-err"></div>
          <button class="btn primary block" type="submit">Join potluck</button>
        </form>`;
      $("#join").addEventListener("submit", onJoin);
      return;
    }

    if (ui.editing) {
      el.innerHTML = `
        <h2>Your info</h2>
        <form id="editme" novalidate>
          <div class="field-row">
            <div><label for="ename">Name</label><input type="text" id="ename" maxlength="40" value="${esc(me.name)}"></div>
            <div><label for="eunit">Unit / house</label><input type="text" id="eunit" maxlength="30" value="${esc(me.unit || "")}"></div>
          </div>
          <label for="esize">People in your household coming</label>
          <input type="number" id="esize" min="1" max="20" value="${me.party_size}">
          <label>Dietary needs</label>
          ${chipsHTML("eneeds", me.needs)}
          <button class="btn primary block" type="submit">Save</button>
          <div class="row" style="justify-content:space-between;margin-top:8px">
            <button type="button" class="btn ghost small" data-cancel-edit>Cancel</button>
            <button type="button" class="btn ghost small" data-leave style="color:var(--red)">Leave potluck</button>
          </div>
        </form>`;
      $("#editme").addEventListener("submit", onEditMe);
      return;
    }

    el.innerHTML = `
      <h2>Hi ${esc(me.name)} 👋</h2>
      <div id="my-dishes"></div>
      <h3>What should I bring?</h3>
      <div class="suggest" id="suggest"></div>
      <form id="dish" novalidate>
        <label for="dname">Your dish</label>
        <input type="text" id="dname" maxlength="80" placeholder="e.g. Chicken enchiladas" autocomplete="off">
        <div id="dup"></div>
        <label>Course</label>
        <div class="courses" id="courses"></div>
        <label>This dish is… <span class="opt">(tap all that apply)</span></label>
        ${chipsHTML("ddiet")}
        <div class="field-row">
          <div><label for="dcontains">Contains <span class="opt">(allergens)</span></label><input type="text" id="dcontains" maxlength="120" placeholder="dairy, eggs, wheat, nuts"></div>
          <div><label for="dserves">Serves about</label><input type="number" id="dserves" min="1" max="200" placeholder="10" inputmode="numeric"></div>
        </div>
        <div id="dish-err"></div>
        <button class="btn primary block" type="submit">Sign up for this dish</button>
      </form>
      <p class="note">Signed up as ${esc(me.name)}${me.unit ? " · " + esc(me.unit) : ""}. <button class="linkbtn" data-edit-me>Edit my info</button></p>`;

    const form = $("#dish");
    form.addEventListener("submit", onAddDish);
    let t;
    $("#dname").addEventListener("input", () => {
      ui.confirmDup = false;
      clearTimeout(t);
      t = setTimeout(checkSimilar, 350);
    });
    $("#courses").addEventListener("click", (e) => {
      const b = e.target.closest(".course");
      if (!b || b.disabled) return;
      ui.course = b.dataset.cat;
      updateCourseButtons();
    });
    updateYouLive();
  }

  function updateYouLive() {
    if (!state.me || ui.editing) return;
    const mine = state.dishes.filter((d) => d.mine);
    const md = $("#my-dishes");
    if (md) {
      md.innerHTML = mine.length
        ? `<div class="alert ok">You're bringing: <b>${mine.map((d) => esc(d.name)).join(", ")}</b>. Thanks!</div>`
        : `<p class="muted small" style="margin:0">You haven't picked a dish yet. Here's what would help most:</p>`;
    }
    const sg = $("#suggest");
    if (sg) {
      const s = state.summary.suggestions;
      sg.innerHTML = s.length ? s.map((x, i) =>
        `<button type="button" data-suggest="${i}"><b>${CATS[x.category].emoji} ${esc(x.text)}</b><span>${esc(x.why)}</span></button>`).join("")
        : `<p class="muted small" style="margin:0">Every spot is filled. Nice work, neighbors!</p>`;
    }
    updateCourseButtons();
  }

  function updateCourseButtons() {
    const box = $("#courses");
    if (!box) return;
    const slots = state.summary.slots;
    const avail = slots.filter((s) => s.needed - s.filled > 0).map((s) => s.category);
    if (ui.course && !avail.includes(ui.course)) ui.course = null;
    box.innerHTML = slots.map((s) => {
      const left = s.needed - s.filled;
      return `<button type="button" class="course ${ui.course === s.category ? "selected" : ""}" data-cat="${s.category}" ${left <= 0 ? "disabled" : ""}>
        ${CATS[s.category].emoji} ${CATS[s.category].one}<small>${left > 0 ? left + " left" : "full"}</small></button>`;
    }).join("");
  }

  async function checkSimilar() {
    const box = $("#dup");
    const name = $("#dname")?.value.trim() || "";
    if (!box) return;
    if (name.length < 3) { box.innerHTML = ""; return; }
    try {
      const r = await api("GET", `/api/potlucks/${ui.pid}/similar?name=${encodeURIComponent(name)}`, null, ui.pid);
      if ($("#dname")?.value.trim() !== name) return; // stale
      box.innerHTML = r.matches.length
        ? `<div class="alert warn">Heads up: someone's already bringing <b>${esc(r.matches[0].name)}</b>${r.matches.length > 1 ? ` (and ${r.matches.length - 1} similar)` : ""}. Maybe pick something different?</div>`
        : "";
    } catch { box.innerHTML = ""; }
  }

  async function onJoin(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const name = $("#jname").value.trim();
    const err = $("#join-err");
    if (!name) { err.innerHTML = `<div class="alert err">Add your name so neighbors know who's coming.</div>`; $("#jname").focus(); return; }
    const btn = $("button[type=submit]", form);
    btn.disabled = true;
    try {
      const r = await api("POST", `/api/potlucks/${ui.pid}/attendees`, {
        name, unit: $("#junit").value, party_size: Number($("#jsize").value) || 1, needs: checked(form, "jneeds"),
      }, ui.pid);
      saveCreds(ui.pid, { attendee_token: r.attendee_token });
      toast("You're in! Now pick a dish.");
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
      }, ui.pid);
      ui.editing = false;
      toast("Saved");
      await refresh();
    } catch (ex) { toast(ex.message, true); }
  }

  async function onAddDish(e, confirmDuplicate) {
    if (e) e.preventDefault();
    const form = $("#dish");
    const err = $("#dish-err");
    err.innerHTML = "";
    const name = $("#dname").value.trim();
    if (!name) { err.innerHTML = `<div class="alert err">What are you bringing?</div>`; $("#dname").focus(); return; }
    if (!ui.course) { err.innerHTML = `<div class="alert err">Pick a course for your dish.</div>`; return; }
    const btn = $("button[type=submit]", form);
    btn.disabled = true;
    try {
      await api("POST", `/api/potlucks/${ui.pid}/dishes`, {
        name, category: ui.course, diet: checked(form, "ddiet"),
        contains: $("#dcontains").value, serves: $("#dserves").value || null,
        confirm_duplicate: !!confirmDuplicate,
      }, ui.pid);
      toast(`Added ${name}! 🎉`);
      form.reset(); ui.course = null; $("#dup").innerHTML = "";
      await refresh();
    } catch (ex) {
      if (ex.status === 409 && ex.data?.error === "similar") {
        err.innerHTML = `<div class="alert warn">${esc(ex.message)} Is yours different?
          <div class="row"><button type="button" class="btn small primary" data-confirm-dup>Yes, add mine anyway</button>
          <button type="button" class="btn small" data-pick-other>I'll pick something else</button></div></div>`;
      } else {
        err.innerHTML = `<div class="alert err">${esc(ex.message)}</div>`;
        if (ex.status === 409) refresh();
      }
    } finally { btn.disabled = false; }
  }

  async function copyText(text, msg) {
    try { await navigator.clipboard.writeText(text); toast(msg || "Copied!"); }
    catch { window.prompt("Copy this link:", text); }
  }

  async function onPageClick(e) {
    const t = e.target;
    let b;
    if ((b = t.closest("[data-copy]"))) return copyText(b.dataset.copy, "Link copied! Paste it in your group chat.");
    if (t.closest("[data-copy-host]")) {
      const c = creds(ui.pid);
      return copyText(`${location.origin}/p/${ui.pid}?host=${c.admin_token}${c.attendee_token ? "&me=" + c.attendee_token : ""}`, "Private host link copied. Don't share it publicly!");
    }
    if (t.closest("[data-share]")) {
      const url = `${location.origin}/p/${ui.pid}`;
      const p = state.potluck;
      if (navigator.share) {
        try { await navigator.share({ title: p.title, text: `Join our potluck: ${p.title}${p.date ? " on " + fmtDate(p.date, p.time) : ""}. Sign up for a dish here:`, url }); } catch { /* cancelled */ }
      } else copyText(url, "Link copied! Paste it in your group chat.");
      return;
    }
    if ((b = t.closest("[data-remove]"))) {
      const d = state.dishes.find((x) => String(x.id) === b.dataset.remove);
      if (!d || !window.confirm(`Remove “${d.name}”?`)) return;
      try { await api("DELETE", `/api/potlucks/${ui.pid}/dishes/${d.id}`, null, ui.pid); toast("Removed"); refresh(); }
      catch (ex) { toast(ex.message, true); }
      return;
    }
    if ((b = t.closest("[data-claim]")) || (b = t.closest("[data-suggest]"))) {
      if (!state.me) {
        toast("Join first. It takes 10 seconds!");
        $("#jname")?.focus();
        $("#you").scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      if (ui.editing) { ui.editing = false; paintYou(); }
      if (b.dataset.claim) ui.course = b.dataset.claim;
      else {
        const s = state.summary.suggestions[Number(b.dataset.suggest)];
        if (!s) return;
        ui.course = s.category;
        $$('input[name="ddiet"]').forEach((i) => { i.checked = s.diet.includes(i.value); });
      }
      updateCourseButtons();
      $("#you").scrollIntoView({ behavior: "smooth", block: "start" });
      setTimeout(() => $("#dname")?.focus({ preventScroll: true }), 300);
      return;
    }
    if (t.closest("[data-confirm-dup]")) return onAddDish(null, true);
    if (t.closest("[data-pick-other]")) { $("#dish-err").innerHTML = ""; $("#dname").select(); return; }
    if (t.closest("[data-edit-me]")) { ui.editing = true; paintYou(); return; }
    if (t.closest("[data-cancel-edit]")) { ui.editing = false; paintYou(); return; }
    if (t.closest("[data-leave]")) {
      if (!window.confirm("Leave this potluck? Your dish signups will be removed too.")) return;
      try {
        await api("DELETE", `/api/potlucks/${ui.pid}/me`, null, ui.pid);
        saveCreds(ui.pid, { attendee_token: null });
        ui.editing = false;
        toast("You left the potluck");
        refresh();
      } catch (ex) { toast(ex.message, true); }
      return;
    }
    if (t.closest("[data-save-slots]")) {
      try {
        state = await api("PATCH", `/api/potlucks/${ui.pid}`, { slots: readSteppers($("#host")) }, ui.pid);
        toast("Spots updated");
        paint();
      } catch (ex) { toast(ex.message, true); }
    }
  }

  // ---------- flyer ----------
  async function renderFlyer(pid) {
    app.innerHTML = `<p class="loading">Loading flyer…</p>`;
    let data;
    try { data = await api("GET", `/api/potlucks/${pid}`, null, pid); }
    catch (e) { app.innerHTML = `<div class="wrap">${topbar()}<div class="card">${esc(e.message)}</div></div>`; return; }
    const p = data.potluck;
    const url = `${location.origin}/p/${pid}`;
    document.title = `Flyer · ${p.title}`;
    const cats = data.summary.slots.filter((s) => s.needed > 0).map((s) => CATS[s.category].label.toLowerCase());
    app.innerHTML = `
      <div class="flyer-page">
        <div class="flyer-actions">
          <a class="btn" href="/p/${esc(pid)}" data-nav>← Back</a>
          <button class="btn primary" onclick="window.print()">Print flyer</button>
        </div>
        <article class="flyer">
          <div class="kicker">You're invited · Neighborhood potluck</div>
          <h1>${esc(p.title)}</h1>
          ${p.date || p.time ? `<div class="when">${esc(fmtDateLong(p.date, p.time))}</div>` : ""}
          ${p.location ? `<div class="where">${esc(p.location)}</div>` : ""}
          ${p.description ? `<p class="desc">${esc(p.description)}</p>` : ""}
          <div class="qr">${QR.svg(url, { scale: 6 })}</div>
          <div class="scan">Scan to sign up for a dish</div>
          <div class="url">${esc(url.replace(/^https?:\/\//, ""))}</div>
          <div class="how"><span>🍲 Bring one dish to share</span><span>📱 No app or account</span><span>🥦 Every diet welcome</span></div>
          ${cats.length ? `<p class="muted small" style="margin-top:14px">We need ${esc(cats.join(", "))}</p>` : ""}
        </article>
      </div>`;
  }

  app.addEventListener("click", (e) => { if (ui.pid && state) onPageClick(e); });
  route();
})();
