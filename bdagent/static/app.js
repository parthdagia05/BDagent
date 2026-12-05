/* Human Archive BD Intelligence */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const initialEnv = (() => {
  const qp = new URLSearchParams(window.location.search).get("env");
  if (qp === "assessment" || qp === "demo") return qp;
  if (window.location.hash === "#assessment") return "assessment";
  return "demo";
})();

const State = {
  env: initialEnv,
  cfg: null,
  runs: [],
  runId: null,
  overviewScope: "all",
  view: initialEnv === "demo" ? "demo" : "overview",
  demoTab: "discovered",
  lastEv: 0,
  evLog: [],
  timer: null,
  bizCache: [],
  bizFilters: { q: "", city: "", status: "", priority: "", suitMin: "", contact: "", quick: "all", sort: "rank_asc" },
  outreach: { bizId: null, msgId: null, q: "" },
  followupTab: "due",
};

const envParam = (hasQuery = false) => `${hasQuery ? "&" : "?"}env=${encodeURIComponent(State.env)}`;

function switchEnvironment(targetEnv) {
  if (targetEnv !== "demo" && targetEnv !== "assessment") return;
  State.env = targetEnv;
  State.view = targetEnv === "demo" ? "demo" : "overview";
  State.runId = null;
  State.runs = [];
  State.bizCache = [];
  State.evLog = [];
  State.lastEv = 0;
  State.overviewScope = "all";
  State.outreach = { bizId: null, msgId: null, q: "" };
  State.bizFilters = { q: "", city: "", status: "", priority: "", suitMin: "", contact: "", quick: "all", sort: "rank_asc" };
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("env", targetEnv);
    window.history.replaceState(null, "", url.toString());
  } catch {}
  render();
}

const SL = {
  verified_active: "Qualified (verified active)",
  likely_active: "Needs review (likely active)",
  needs_review: "Needs review",
  likely_closed: "Likely closed",
  rejected: "Rejected",
  discovered: "Discovered",
  under_research: "Under research",
  researched: "Under research",
  qualified: "Qualified",
  duplicate_merged: "Duplicate / merged",
  pending_verify: "Needs review",
};

const NAV_MAIN = [
  { id: "demo", label: "Demo Workspace", icon: "play", demoOnly: true },
  { id: "overview", label: "Overview", icon: "layout-dashboard" },
  { id: "runs", label: "Research Runs", icon: "radar" },
  { id: "businesses", label: "Businesses", icon: "building-2" },
  { id: "contacts", label: "Contacts", icon: "users" },
  { id: "outreach", label: "Outreach", icon: "send" },
  { id: "followups", label: "Follow-ups", icon: "clock" },
];

const NAV_MGMT = [
  { id: "about", label: "How It Works", icon: "sparkles" },
  { id: "sources", label: "Data Sources", icon: "database" },
  { id: "reports", label: "Reports", icon: "file-spreadsheet" },
  { id: "settings", label: "Settings", icon: "sliders-horizontal" },
];

const PAGE_META = {
  demo: ["Delhi Demo Workspace", "Run and inspect every stage of the BD Agent interactively."],
  overview: ["Business Intelligence", "Find businesses worth reaching out to."],
  runs: ["Research Runs", "Start, monitor, or resume research runs."],
  live: ["Live Research", "Stage progress, provider errors, and incoming evidence."],
  businesses: ["Businesses", "Filter, sort, and inspect researched businesses."],
  contacts: ["Contacts", "Owners, managers, and contact channels found in evidence."],
  outreach: ["Outreach", "Review, edit, approve, and send test messages."],
  followups: ["Follow-ups", "Scheduled follow-ups, replies, and opt-outs."],
  about: ["About & How It Works", "Architecture, pipeline stages, evidence attribution, and environment isolation."],
  sources: ["Data Sources", "Connected providers, quotas, and setup."],
  reports: ["Reports", "Export ranked leads to CSV or Google Sheets."],
  settings: ["Settings", "Scoring weights, test allowlist, and follow-up timing."],
};

const FALLBACK_SVG = {
  search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  "layout-dashboard": '<rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/>',
  radar: '<path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><circle cx="12" cy="12" r="2"/>',
  "building-2": '<path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2"/><path d="M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
  "file-spreadsheet": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/>',
  "sliders-horizontal": '<line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/><line x1="21" x2="12" y1="12" y2="12"/><line x1="8" x2="3" y1="12" y2="12"/><line x1="21" x2="16" y1="20" y2="20"/><line x1="12" x2="3" y1="20" y2="20"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/>',
  menu: '<line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="18" y2="18"/>',
  plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  "shield-check": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
  sparkles: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
  "refresh-cw": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  copy: '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
};

function ic(name, cls = "") {
  const body = FALLBACK_SVG[name] || FALLBACK_SVG.sparkles;
  return `<svg class="ic ${cls}" data-lucide="${esc(name)}" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
}

function hydrateIcons() {
  $$("[data-ic]").forEach((el) => {
    const name = el.getAttribute("data-ic");
    el.innerHTML = ic(name);
    el.removeAttribute("data-ic");
  });
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    try { window.lucide.createIcons(); } catch {}
  }
}

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.headers.get("content-type")?.includes("json") ? r.json() : r.text();
}

function toast(msg, kind = "ok", opts = {}) {
  const box = $("#toasts");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  const span = document.createElement("span");
  span.textContent = msg;
  el.appendChild(span);
  if (opts.linkUrl) {
    const a = document.createElement("a");
    a.href = opts.linkUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = opts.linkText || "Open sheet";
    a.style.cssText = "margin-left:10px;color:var(--text);text-decoration:underline;font-weight:600";
    el.appendChild(a);
  }
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 200); }, opts.duration || 3200);
}

async function copyText(val, label = "Copied") {
  try {
    await navigator.clipboard.writeText(val);
    toast(label, "ok");
  } catch {
    toast("Copy failed", "err");
  }
}

const pill = (s) => `<span class="pill s-${esc(s)}">${esc(SL[s] || s || "None")}</span>`;
const tagH = (t) => `<span class="tag ${esc(t.kind)}" title="${esc(t.rule_id || "")}${t.detail ? ": " + esc(t.detail) : ""}">${esc(t.label)}</span>`;

function barsMini(s) {
  const dims = [
    ["S", s.suitability, "Recording suitability"],
    ["F", s.feasibility, "Deployment feasibility"],
    ["C", s.contact, "Contact accessibility"],
    ["V", s.confidence, "Business confidence"],
  ];
  return `<div class="bars-mini">${dims
    .map(([l, v, title]) => `<div class="bar-col" title="${title}: ${v ?? "n/a"}"><i style="height:${v || 0}%"></i><em>${l} ${v != null ? Math.round(v) : "-"}</em></div>`)
    .join("")}</div>`;
}

function toggleSidebar(force) {
  const sb = $("#sidebar");
  const open = force !== undefined ? force : !sb.classList.contains("open");
  sb.classList.toggle("open", open);
}

function closeOverlays() {
  $("#backdrop").classList.remove("open");
  $("#drawer").classList.remove("open");
  $("#modal").classList.remove("open");
  $("#searchPop")?.classList.remove("open");
  toggleSidebar(false);
}

function renderNav() {
  const isDemo = State.env === "demo";
  const sw = $("#envSwitcherSide");
  if (sw) {
    sw.innerHTML = `
      <button class="env-tab ${isDemo ? "active-demo" : ""}" onclick="switchEnvironment('demo')"><span>DEMO · DELHI</span><span>${isDemo ? "●" : ""}</span></button>
      <button class="env-tab ${!isDemo ? "active-assessment" : ""}" onclick="switchEnvironment('assessment')"><span>ASSESSMENT · HYDERABAD</span><span>${!isDemo ? "●" : ""}</span></button>
    `;
  }

  const activeRun = State.runs.find((r) => r.active);
  const itemHtml = (n) => {
    if (n.demoOnly && !isDemo) return "";
    const isActive = State.view === n.id || (n.id === "runs" && State.view === "live");
    const badge = n.id === "runs" && activeRun ? `<span class="nav-badge">Live</span>` : "";
    return `<button class="nav-item ${isActive ? "active" : ""}" onclick="go('${n.id}')">${ic(n.icon)}<span>${n.label}</span>${badge}</button>`;
  };
  $("#navMain").innerHTML = NAV_MAIN.map(itemHtml).join("");
  $("#navMgmt").innerHTML = NAV_MGMT.map(itemHtml).join("");

  const [title, sub] = PAGE_META[State.view] || PAGE_META.overview;
  $("#pageTitle").textContent = title;
  $("#pageSub").textContent = isDemo
    ? `${sub} (Delhi Demo Environment)`
    : `${sub} (Hyderabad Assessment Record)`;

  const strip = $("#envStrip");
  if (strip) {
    strip.className = `env-strip ${isDemo ? "demo" : "assessment"}`;
    strip.innerHTML = isDemo
      ? `
        <div class="row" style="gap:10px">
          <span class="env-pill demo">DEMO · DELHI</span>
          <span class="sec">Interactive Delhi demo workspace · Draft-only outreach · Hyderabad assessment data locked</span>
        </div>
        <div class="row" style="gap:6px">
          <button class="btn btn-sm" onclick="switchEnvironment('assessment')">Return to Assessment · Hyderabad</button>
          ${State.runId ? `<a class="btn btn-sm" href="/api/runs/${esc(State.runId)}/export.csv${envParam()}">${ic("download")} Export Delhi CSV</a>` : ""}
          <button class="btn btn-sm btn-danger" onclick="confirmResetDemo()">Reset Demo</button>
        </div>`
      : `
        <div class="row" style="gap:10px">
          <span class="env-pill assessment">ASSESSMENT · HYDERABAD</span>
          <span class="sec">Locked research &amp; qualification record · Historical runs &amp; evidence preserved</span>
        </div>
        <div class="row" style="gap:6px">
          <button class="btn btn-sm" onclick="switchEnvironment('demo')">Open Demo · Delhi</button>
          ${State.runId ? `<a class="btn btn-sm" href="/api/runs/${esc(State.runId)}/export.csv${envParam()}">${ic("download")} Export Assessment CSV</a>` : ""}
        </div>`;
  }

  const hasActiveRun = State.runId && State.runs.some((r) => r.id === State.runId);
  $("#topbarActions").innerHTML = `
    <button class="btn btn-sm" onclick="go('about')">${ic("sparkles")} How It Works</button>
    ${hasActiveRun && State.view !== "live" ? `<button class="btn btn-sm" onclick="go('live')">${ic("radar")} Live Console</button>` : ""}
    <button class="btn btn-primary" onclick="openNewResearchModal()">${ic("plus")} ${isDemo ? "Start Delhi Demo Run" : "Start New Research"}</button>
  `;
}

async function syncShellData() {
  if (!State.cfg) State.cfg = await api("/config");
  State.runs = await api("/runs" + envParam());
  if (!State.runId || !State.runs.some((r) => r.id === State.runId)) {
    const preferred = State.runs.find((r) => (r.qualified || 0) > 0) || State.runs[0];
    State.runId = preferred ? preferred.id : null;
    State.bizCache = [];
  }
  if (State.runId && !State.bizCache.length) {
    try { State.bizCache = await api(`/runs/${State.runId}/businesses${envParam()}`); } catch {}
  }

  $("#senderLabel").textContent = State.cfg.sender_name || "Partnerships";
  $("#mailerBadge").textContent = State.env === "demo"
    ? "Draft-only (demo)"
    : (State.cfg.mailer === "gmail" ? "Gmail connected" : "Local outbox");
  const initials = (State.cfg.sender_name || "HA").split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase() || "").join("") || "HA";
  $("#avatarInitials").textContent = initials;

  $("#runsel").innerHTML =
    State.runs.map((r) => `<option value="${esc(r.id)}" ${r.id === State.runId ? "selected" : ""}>${esc(r.city)}${r.locality ? " / " + esc(r.locality) : ""} · ${esc(r.status)} (${r.qualified ?? 0} qual / ${r.discovered ?? 0})</option>`).join("") ||
    `<option value="">No ${State.env === "demo" ? "Delhi demo" : "Hyderabad assessment"} runs yet</option>`;
}

$("#runsel").onchange = (e) => {
  State.runId = e.target.value || null;
  State.lastEv = 0;
  State.evLog = [];
  State.bizCache = [];
  State.outreach = { bizId: null, msgId: null, q: "" };
  render();
};

function go(v) {
  State.view = v;
  toggleSidebar(false);
  render();
}

function filterStatusAndGo(st) {
  State.bizFilters = { q: "", city: "", status: st, priority: "", suitMin: "", contact: "", quick: "all", sort: "rank_asc" };
  go("businesses");
}

function filterPriorityAndGo(pr) {
  State.bizFilters = { q: "", city: "", status: "", priority: pr, suitMin: "", contact: "", quick: "all", sort: "rank_asc" };
  go("businesses");
}

async function render() {
  clearInterval(State.timer);
  const m = $("#main");
  m.innerHTML = `<div class="g-kpi">${Array(5).fill('<div class="card"><div class="skeleton" style="width:55%;margin-bottom:10px"></div><div class="skeleton" style="height:26px;width:35%"></div></div>').join("")}</div>`;
  try {
    await syncShellData();
    renderNav();
    hydrateIcons();

    if (State.view === "demo") {
      await renderDemoWorkspace(m, false);
      return;
    }
    if (State.view === "about") return await renderAbout(m);
    if (State.view === "overview") return await renderOverview(m);
    if (State.view === "runs") return await renderRuns(m);
    if (State.view === "sources") return await renderSources(m);
    if (State.view === "settings") return await renderSettings(m);

    if (!State.runId) {
      m.innerHTML = `<div class="card empty"><p style="color:var(--text);margin-bottom:6px">No research run selected.</p><p class="mute" style="margin-bottom:14px">Start a research run to find and verify businesses.</p><button class="btn btn-primary" onclick="openNewResearchModal()">${ic("plus")} Start New Research</button></div>`;
      return;
    }

    if (State.view === "live") {
      await renderLive(m, false);
      State.timer = setInterval(() => renderLive(m, true), 1800);
    } else if (State.view === "businesses") {
      await renderBusinesses(m);
    } else if (State.view === "contacts") {
      await renderContacts(m);
    } else if (State.view === "outreach") {
      await renderOutreach(m);
    } else if (State.view === "followups") {
      await renderFollowups(m);
    } else if (State.view === "reports") {
      await renderReports(m);
    }
  } catch (e) {
    m.innerHTML = `<div class="banner err">Could not load this view: ${esc(e.message)}</div>`;
  }
  hydrateIcons();
}

// ---------- 1. OVERVIEW ----------
function svgDonut(states, assessedTotal) {
  const entries = [
    ["verified_active", "Verified active", "#34d399"],
    ["likely_active", "Likely active", "#7dd3fc"],
    ["needs_review", "Needs review", "#71717a"],
    ["likely_closed", "Likely closed", "#fbbf24"],
    ["rejected", "Rejected", "#f87171"],
  ].map(([k, label, color]) => ({ k, label, color, val: states[k] || 0 }));
  const total = entries.reduce((a, b) => a + b.val, 0);
  const r = 45, c = 2 * Math.PI * r;
  let offset = 0;
  const segs = total
    ? entries
        .filter((e) => e.val > 0)
        .map((e) => {
          const len = (e.val / total) * c;
          const s = `<circle cx="58" cy="58" r="${r}" fill="none" stroke="${e.color}" stroke-width="11" stroke-dasharray="${len} ${c - len}" stroke-dashoffset="${-offset}" transform="rotate(-90 58 58)" style="cursor:pointer" onmouseenter="setDonutCenter('${e.val}','${esc(e.label)}')" onmouseleave="setDonutCenter('${assessedTotal}','Assessed')" onclick="filterStatusAndGo('${e.k}')"/>`;
          offset += len;
          return s;
        })
        .join("")
    : `<circle cx="58" cy="58" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="11"/>`;

  return `<div class="row" style="gap:18px;align-items:center;flex-wrap:nowrap">
    <svg width="116" height="116" viewBox="0 0 116 116" style="flex-shrink:0">
      <circle cx="58" cy="58" r="${r}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="11"/>
      ${segs}
      <text id="donutNum" x="58" y="55" text-anchor="middle" fill="#f4f4f5" font-size="19" font-weight="700">${assessedTotal}</text>
      <text id="donutLbl" x="58" y="70" text-anchor="middle" fill="#71717a" font-size="10">Assessed</text>
    </svg>
    <div style="flex:1;display:flex;flex-direction:column;gap:3px;min-width:0">
      ${entries
        .map((e) => {
          const pct = total ? Math.round((e.val / total) * 100) : 0;
          return `<div class="between donut-leg-row" style="font-size:12px" onmouseenter="setDonutCenter('${e.val}','${esc(e.label)}')" onmouseleave="setDonutCenter('${assessedTotal}','Assessed')" onclick="filterStatusAndGo('${e.k}')">
            <span class="row" style="gap:7px"><span style="width:8px;height:8px;border-radius:2px;background:${e.color};display:inline-block"></span><span class="sec">${e.label}</span></span>
            <span class="num"><b>${e.val}</b> <span class="mute">(${pct}%)</span></span>
          </div>`;
        })
        .join("")}
    </div>
  </div>`;
}

function setDonutCenter(num, lbl) {
  const n = $("#donutNum"), l = $("#donutLbl");
  if (n) n.textContent = num;
  if (l) l.textContent = lbl;
}

async function renderOverview(m) {
  const scopeParam = State.overviewScope === "run" && State.runId
    ? `?run_id=${encodeURIComponent(State.runId)}&env=${encodeURIComponent(State.env)}`
    : envParam();
  const ov = await api("/overview" + scopeParam);
  const k = ov.kpis;
  const p = ov.pipeline;
  const att = ov.attention || {};
  const maxPipe = Math.max(1, p.discovered);
  const heldRows = (State.bizCache || []).filter((b) => !b.qualified && b.qualification_reason).slice(0, 8);

  const kpiCard = (label, val, desc, icon, onClick, isPrimary = false) => `
    <div class="kpi ${isPrimary ? "primary-kpi" : ""}" onclick="${onClick}">
      <div class="kpi-top"><span class="kpi-label">${label}</span><span class="kpi-ic">${ic(icon)}</span></div>
      <div class="kpi-val num">${val}</div>
      <div class="kpi-desc">${desc}</div>
    </div>`;

  const pipeSteps = [
    ["Discovered", p.discovered, "go('businesses')"],
    ["Researched", p.researched, "go('businesses')"],
    ["Assessed", p.assessed, "go('businesses')"],
    ["Qualified", p.qualified, "State.bizFilters.quick='ranked';go('businesses')"],
    ["Ranked", p.ranked, "go('outreach')"],
  ];

  const runYields = (ov.recent_runs || []).slice(0, 5);

  const attentionItems = [];
  if (att.needs_review > 0) attentionItems.push(`<span class="row" style="gap:0"><span class="att-dot muted"></span><span><b>${att.needs_review}</b> businesses need verification</span></span>`);
  if (att.degraded_runs > 0) attentionItems.push(`<span class="row" style="gap:0"><span class="att-dot"></span><span><b>${att.degraded_runs}</b> degraded run(s) had provider quota/auth failures</span></span>`);
  if (att.interrupted_runs > 0) attentionItems.push(`<span class="row" style="gap:0"><span class="att-dot"></span><span><b>${att.interrupted_runs}</b> interrupted run(s) can resume</span></span>`);
  if (!att.google_places_configured) attentionItems.push(`<span class="row" style="gap:0"><span class="att-dot muted"></span><span>Google Places key not set (OSM only)</span></span>`);
  if (att.failed_tasks > 0) attentionItems.push(`<span class="row" style="gap:0"><span class="att-dot"></span><span><b>${att.failed_tasks}</b> provider task failures logged</span></span>`);

  m.innerHTML = `
    <div class="between" style="margin-bottom:14px">
      <div class="row" style="gap:6px">
        <button class="chip ${State.overviewScope === "all" ? "active" : ""}" onclick="State.overviewScope='all';render()">All runs</button>
        ${State.runId ? `<button class="chip ${State.overviewScope === "run" ? "active" : ""}" onclick="State.overviewScope='run';render()">Selected run</button>` : ""}
      </div>
      <span class="card-sub">Click any metric or chart item to filter</span>
    </div>

    <div class="g-kpi" style="margin-bottom:14px">
      ${kpiCard("Businesses Discovered", k.discovered, "Unique businesses found", "building-2", "filterStatusAndGo('')", true)}
      ${kpiCard("Verified Active", k.verified_active, `${k.likely_active} likely active`, "shield-check", "filterStatusAndGo('verified_active')")}
      ${kpiCard("High Priority", k.high_priority, "Strong fit and reachable", "sparkles", "filterPriorityAndGo('High')")}
      ${kpiCard("Decision Makers", k.decision_makers, "Owners or managers found", "users", "go('contacts')")}
      ${kpiCard("Outreach Ready", k.outreach_ready, "Drafts ready to review", "send", "go('outreach')")}
    </div>

    ${attentionItems.length ? `
      <div class="attention-bar">
        <div class="attention-items"><b style="color:var(--text)">Needs attention:</b>${attentionItems.join("")}</div>
        <div class="row" style="gap:6px">
          ${!att.google_places_configured ? `<button class="btn btn-sm" onclick="go('sources')">Configure providers</button>` : ""}
          ${att.needs_review > 0 ? `<button class="btn btn-sm" onclick="filterStatusAndGo('needs_review')">Review queue</button>` : ""}
        </div>
      </div>` : ""}

    <div class="grid g-3" style="margin-bottom:14px">
      <div class="card">
        <div class="card-header"><div><h3 class="card-title">Verification Breakdown</h3><div class="card-sub">Current status of researched businesses</div></div></div>
        ${svgDonut(ov.states || {}, k.assessed)}
      </div>

      <div class="card">
        <div class="card-header"><div><h3 class="card-title">Research Pipeline</h3><div class="card-sub">How businesses move through research</div></div></div>
        <div class="funnel">
          ${pipeSteps
            .map(([lbl, val, click]) => {
              const pct = Math.round((val / maxPipe) * 100);
              return `<div class="funnel-step" onclick="${click}"><span class="sec">${lbl}</span><div class="funnel-track"><div class="funnel-fill" style="width:${pct}%"></div></div><b class="num" style="text-align:right">${val}</b></div>`;
            })
            .join("")}
        </div>
      </div>

      <div class="card">
        <div class="card-header"><div><h3 class="card-title">Discovery Yield</h3><div class="card-sub">Actual results vs target</div></div></div>
        ${runYields.length ? `<div class="yield-list">
          ${runYields
            .map((r) => {
              const tgt = Math.max(1, r.target || 50);
              const pct = Math.min(100, Math.round(((r.discovered || 0) / tgt) * 100));
              const label = r.locality ? `${r.city} (${r.locality})` : r.city;
              return `<div class="yield-row" onclick="selectRunAndGo('${esc(r.id)}','businesses')">
                <div class="yield-item-top">
                  <span class="sec">${esc(label)}</span>
                  <span class="num"><b>${r.discovered ?? 0}</b> <span class="mute">/ ${tgt} target</span></span>
                </div>
                <div class="yield-track"><div class="yield-fill" style="width:${pct}%"></div></div>
              </div>`;
            })
            .join("")}
        </div>` : `<div class="empty">No runs recorded yet.</div>`}
      </div>
    </div>

    <div class="grid g-asym">
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Recent Runs</h3><div class="card-sub">Checkpointed discovery runs</div></div>
          <button class="btn btn-sm" onclick="go('runs')">View all</button>
        </div>
        ${ov.recent_runs.length ? `<div class="list-rows">
          ${ov.recent_runs.slice(0, 5).map((r) => renderRunRow(r)).join("")}
        </div>` : `<div class="empty">No research runs yet.</div>`}
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Businesses Worth Contacting</h3><div class="card-sub">Ranked leads with a usable contact channel</div></div>
          <button class="btn btn-sm" onclick="go('businesses')">View all</button>
        </div>
        ${ov.top_opportunities.length ? `<div class="list-rows">
          ${ov.top_opportunities.slice(0, 6).map((b) => `
            <div class="list-row clickable" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(b.run_id)}')">
              <div class="between" style="margin-bottom:4px">
                <div class="row" style="gap:8px">
                  <span class="mute num" style="font-size:12px">#${b.rank}</span>
                  <b style="font-size:13.5px">${esc(b.name)}</b>
                </div>
                <div class="row" style="gap:6px">${pill(b.state)}${pill(b.priority || "Low")}</div>
              </div>
              <div class="between" style="margin-bottom:6px;font-size:12px">
                <span class="mute">${esc((b.area || b.city).split(",")[0])}</span>
                <span class="sec num">Suitability <b>${b.suitability ?? "-"}</b> · Confidence <b>${b.confidence ?? "-"}</b> · Contact <b>${b.contact ?? "-"}</b></span>
              </div>
              <div>${(b.tags || []).slice(0, 3).map(tagH).join("")}</div>
            </div>
          `).join("")}
        </div>` : `<div class="empty">No qualified leads yet.</div>`}
      </div>
    </div>

    ${heldRows.length ? `
      <div class="card" style="margin-top:14px">
        <div class="card-header">
          <div>
            <h3 class="card-title">Held / Excluded Businesses (${State.bizCache.filter((b) => !b.qualified).length})</h3>
            <div class="card-sub">Transparent qualification gates — held businesses are never padded into exports</div>
          </div>
          <button class="btn btn-sm" onclick="filterStatusAndGo('likely_active')">Inspect held queue</button>
        </div>
        <div class="list-rows">
          ${heldRows.map((b) => `
            <div class="list-row clickable" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
              <div class="between" style="margin-bottom:4px">
                <b>${esc(b.name)}</b>
                <div class="row" style="gap:6px">${pill(b.state)}<span class="mute num">P(live) ${b.p_live ?? "-"}</span></div>
              </div>
              <div class="card-sub">${esc(b.qualification_reason || "")}</div>
            </div>
          `).join("")}
        </div>
      </div>` : ""}
  `;
}

function renderRunRow(r) {
  const tgt = Math.max(1, r.target || 50);
  const pct = Math.min(100, Math.round(((r.discovered || 0) / tgt) * 100));
  const canResume = ["interrupted", "cancelled", "failed"].includes(r.status) && !r.active;
  return `
    <div class="list-row">
      <div class="between" style="margin-bottom:5px">
        <div>
          <b>${esc(r.city)}${r.locality ? ", " + esc(r.locality) : ""}</b>
          <span class="mute" style="font-size:12px"> · ${esc(r.sub_industry)}</span>
        </div>
        <div class="row" style="gap:6px">
          ${pill(r.status)}
          ${canResume ? `<button class="btn btn-sm btn-primary" onclick="resumeRun('${esc(r.id)}')">${ic("play")} Resume</button>` : ""}
          <button class="btn btn-sm" onclick="selectRunAndGo('${esc(r.id)}','live')">Inspect</button>
        </div>
      </div>
      <div class="between card-sub" style="margin-bottom:6px">
        <span>${esc(r.created_at.replace("T", " ").slice(0, 16))}</span>
        <span class="num">${r.discovered ?? 0} of ${r.target} found · ${r.qualified ?? 0} qualified</span>
      </div>
      <div class="progress-bar"><div style="width:${pct}%"></div></div>
    </div>`;
}

function selectRunAndGo(rid, view) {
  State.runId = rid;
  State.lastEv = 0;
  State.evLog = [];
  State.bizCache = [];
  go(view);
}

async function resumeRun(rid) {
  try {
    await api(`/runs/${rid}/resume`, { method: "POST" });
    toast("Research run resumed", "ok");
    selectRunAndGo(rid, "live");
  } catch (e) { toast(e.message, "err"); }
}

// ---------- 2. RESEARCH RUNS & CONFIG MODAL ----------
async function confirmResetDemo() {
  if (State.env !== "demo") return;
  if (!window.confirm("Clear Delhi demo runs and demo-only records? Hyderabad assessment data will never be modified.")) return;
  try {
    const res = await api("/demo/reset", { method: "POST" });
    State.runId = null;
    State.bizCache = [];
    State.evLog = [];
    State.lastEv = 0;
    toast(`Cleared ${res.cleared_runs} Delhi demo run(s). Hyderabad assessment preserved.`, "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

async function renderRuns(m) {
  const isDemo = State.env === "demo";
  m.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">${isDemo ? "Delhi Demo Runs" : "Hyderabad Assessment Runs"} (${State.runs.length})</h3>
          <div class="card-sub">${isDemo ? "Strictly scoped to Delhi demonstration data" : "Actual Hyderabad qualification and historical runs"}</div>
        </div>
        <div class="row" style="gap:8px">
          ${isDemo ? `<button class="btn btn-sm btn-danger" onclick="confirmResetDemo()">Reset Demo</button>` : ""}
          <button class="btn btn-primary btn-sm" onclick="openNewResearchModal()">${ic("plus")} ${isDemo ? "New Delhi Demo Run" : "New Run"}</button>
        </div>
      </div>
      ${State.runs.length ? `<div class="list-rows">${State.runs.map(renderRunRow).join("")}</div>` : `<div class="empty">No ${isDemo ? "Delhi demo" : "Hyderabad assessment"} runs yet.</div>`}
    </div>`;
}

function openNewResearchModal() {
  const modal = $("#modal");
  const isDemo = State.env === "demo";
  const inds = State.cfg?.industries || {};
  const keys = Object.keys(inds);
  const firstKey = keys[0] || "car_garage";
  const p = State.cfg?.providers || {};

  modal.innerHTML = `
    <div class="between" style="margin-bottom:14px">
      <div>
        <h2 style="margin:0;font-size:17px">${isDemo ? "Start Delhi Demo Run" : "Start Hyderabad Assessment Run"}</h2>
        <div class="card-sub">${isDemo ? "DEMO · DELHI — Real Delhi discovery; Hyderabad dataset locked" : "ASSESSMENT · HYDERABAD — Isolated from demo dataset"}</div>
      </div>
      <button class="btn btn-sm" onclick="closeOverlays()">${ic("x")}</button>
    </div>
    <div class="grid" style="gap:12px">
      <div>
        <label class="card-sub" style="display:block;margin-bottom:5px">Industry</label>
        <select id="nr_ind" class="full">
          ${keys.map((k) => `<option value="${esc(k)}">${esc(inds[k].industry)} (${esc(inds[k].sub_industry)})</option>`).join("")}
        </select>
      </div>
      <div class="grid g-2">
        <div>
          <label class="card-sub" style="display:block;margin-bottom:5px">City</label>
          <select id="nr_city" class="full"></select>
        </div>
        <div>
          <label class="card-sub" style="display:block;margin-bottom:5px">Target businesses</label>
          <input id="nr_tgt" type="number" class="full" value="${isDemo ? 12 : 50}" min="1" max="200">
        </div>
      </div>
      <div>
        <label class="card-sub" style="display:block;margin-bottom:5px">Locality (optional)</label>
        <input id="nr_loc" class="full" value="${isDemo ? "South Delhi" : ""}" placeholder="${isDemo ? "e.g. South Delhi, Okhla, Naraina" : "e.g. Kondapur, Madhapur"}">
      </div>
      ${isDemo ? `
        <label class="row" style="font-size:12.5px;gap:8px;cursor:pointer">
          <input type="checkbox" id="nr_step" checked>
          <span>Run stage-by-stage interactively in Demo Workspace (do not auto-run stages)</span>
        </label>
        <div class="banner warn" style="margin:0"><b>Confirmation:</b> Starting a new Delhi demo run creates an isolated <code>DEMO · DELHI</code> dataset and never touches <code>ASSESSMENT · HYDERABAD</code>.</div>` : ""}
      <div id="nr_summary" class="banner info" style="margin:2px 0"></div>
      ${!p.google_places ? `<div class="banner" style="margin:0">Google Places key is not configured. Discovery will run using OpenStreetMap / Serper.</div>` : ""}
      <div id="nr_err"></div>
      <div class="between" style="margin-top:4px">
        <button class="btn" onclick="closeOverlays()">Cancel</button>
        <button class="btn btn-primary" id="nr_go" onclick="submitNewRun()">${ic("play")} ${isDemo ? "Confirm & Create Delhi Demo Run" : "Start Research"}</button>
      </div>
    </div>`;

  const syncForm = () => {
    const k = $("#nr_ind").value || firstKey;
    const ind = inds[k];
    const citySel = $("#nr_city");
    const allowed = (ind?.cities || []).filter((c) => isDemo ? (c === "Delhi" || c === "Delhi NCR") : c === "Hyderabad");
    const opts = allowed.length ? allowed : (ind?.cities || []);
    citySel.innerHTML = opts.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    if (isDemo && opts.includes("Delhi")) citySel.value = "Delhi";
    updateSummary();
  };
  const updateSummary = () => {
    const k = $("#nr_ind").value || firstKey;
    const ind = inds[k];
    const loc = $("#nr_loc").value.trim();
    $("#nr_summary").innerHTML = `<b>${isDemo ? "DEMO · DELHI" : "ASSESSMENT"}:</b> ${esc(ind?.sub_industry)} in <b>${esc($("#nr_city").value)}</b>${loc ? ` (${esc(loc)})` : ""} · Target <b>${$("#nr_tgt").value || 12}</b>`;
  };
  $("#nr_ind").onchange = syncForm;
  $("#nr_city").onchange = updateSummary;
  $("#nr_loc").oninput = updateSummary;
  $("#nr_tgt").oninput = updateSummary;
  syncForm();

  $("#backdrop").classList.add("open");
  modal.classList.add("open");
  hydrateIcons();
}

async function submitNewRun() {
  const btn = $("#nr_go");
  btn.disabled = true;
  $("#nr_err").innerHTML = "";
  const isDemo = State.env === "demo";
  const stepByStep = isDemo ? ($("#nr_step")?.checked ?? true) : false;
  try {
    const res = await api("/runs", {
      method: "POST",
      body: {
        industry_key: $("#nr_ind").value,
        city: $("#nr_city").value,
        locality: $("#nr_loc").value.trim() || null,
        target: +$("#nr_tgt").value || (isDemo ? 12 : 50),
        environment: State.env,
        auto_run: !stepByStep,
      },
    });
    closeOverlays();
    toast(isDemo ? (stepByStep ? "Delhi demo run ready — click Discover Businesses to begin" : "Delhi demo run started") : "Assessment run started", "ok");
    selectRunAndGo(res.id, isDemo ? "demo" : "live");
  } catch (e) {
    $("#nr_err").innerHTML = `<div class="banner err">${esc(e.message)}</div>`;
    btn.disabled = false;
  }
}

// ---------- 3. LIVE RESEARCH ----------
async function renderLive(m, quiet) {
  const [d, bizList] = await Promise.all([
    api(`/runs/${State.runId}?after=${State.lastEv}&env=${encodeURIComponent(State.env)}`),
    api(`/runs/${State.runId}/businesses${envParam()}`),
  ]);
  State.bizCache = bizList;
  if (d.events.length) {
    State.evLog = State.evLog.concat(d.events);
    State.lastEv = d.events[d.events.length - 1].id;
  }
  const r = d.run, c = d.counters;
  const doneStages = d.stage_order.filter((s) => d.stages[s]?.status === "done").length;
  const pct = Math.round((doneStages / d.stage_order.length) * 100);
  const keepScroll = $("#logbox")?.scrollTop;

  const stat = (val, lbl) => `<div class="score-box"><span class="card-sub">${lbl}</span><b>${val}</b></div>`;

  m.innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div class="between" style="margin-bottom:10px">
        <div>
          <div class="row">
            <h2 style="margin:0;font-size:17px">${esc(r.city)}${r.locality ? ", " + esc(r.locality) : ""}</h2>
            ${pill(r.status)}
            ${d.active ? `<span class="spin"></span>` : ""}
          </div>
          <div class="card-sub" style="margin-top:3px">${esc(r.sub_industry)} · Target ${r.target} · ${pct}% complete</div>
        </div>
        <div class="row">
          ${d.active ? `<button class="btn btn-danger btn-sm" onclick="cancelRun('${esc(r.id)}')">Cancel</button>` : ""}
          ${!d.active && ["interrupted", "cancelled", "failed"].includes(r.status) ? `<button class="btn btn-primary btn-sm" onclick="resumeRun('${esc(r.id)}')">${ic("play")} Resume</button>` : ""}
          <button class="btn btn-sm" onclick="go('businesses')">View Businesses (${bizList.length})</button>
        </div>
      </div>

      ${r.error ? `<div class="banner err">${esc(r.error)}</div>` : ""}
      ${c.degraded ? `<div class="banner warn"><b>Degraded Run:</b> ${esc(c.degraded_reason || "Provider quota or failure prevented full verification.")} Unverified businesses were not promoted.</div>` : ""}
      <div class="progress-bar" style="margin-bottom:12px"><div style="width:${pct}%"></div></div>

      <div class="stepper">
        ${d.stage_order.map((s) => `<div class="step-node ${esc(d.stages[s]?.status || "")}">${esc(s)}</div>`).join("")}
      </div>

      <div class="grid g-4">
        ${stat(c.businesses_discovered, "Discovered")}
        ${stat(c.enriched ?? c.researched, "Enriched")}
        ${stat(c.unique_companies ?? c.businesses_discovered, "Unique Companies")}
        ${stat(c.duplicates_merged_or_held ?? c.duplicates_removed, "Duplicates Merged/Held")}
        ${stat(c.validated_websites ?? 0, "Validated Websites")}
        ${stat(c.rejected_website_candidates ?? 0, "Rejected Website Cands")}
        ${stat(c.fresh_activity_count ?? 0, "Fresh Activity")}
        ${stat(`${c.verified_contacts ?? 0} / ${c.inferred_contacts ?? 0}`, "Contacts (Ver / Inf)")}
        ${stat(c.provider_failures ?? c.failures, "Provider Failures")}
        ${stat(c.qualified, "Qualified")}
        ${stat(c.held_for_review ?? 0, "Held for Review")}
        ${stat(c.rejected, "Rejected or Closed")}
      </div>
    </div>

    ${d.failed_tasks.length ? `
      <div class="card" style="margin-bottom:14px;border-color:var(--bad-bd)">
        <div class="card-header"><div><h3 class="card-title" style="color:#fca5a5">Provider Failures (${d.failed_tasks.length})</h3><div class="card-sub">Failed discovery or lookup tasks</div></div></div>
        <div style="max-height:150px;overflow-y:auto;display:flex;flex-direction:column;gap:5px">
          ${d.failed_tasks.slice(0, 15).map((f) => `<div class="banner err mono" style="margin:0;padding:6px 10px">${esc(f.task_key)}: ${esc(f.error)}</div>`).join("")}
        </div>
      </div>` : ""}

    <div class="grid g-asym">
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Activity Log</h3><div class="card-sub">${State.evLog.length} events recorded</div></div>
          <span class="card-sub mono">${d.active ? "Polling" : "Idle"}</span>
        </div>
        <div class="log-stream" id="logbox">
          ${State.evLog.length ? State.evLog.map((e) => `
            <div class="log-row ${esc(e.level)}">
              <span class="log-ts">${esc(e.ts.slice(11, 19))}</span>
              <span class="log-stg">[${esc(e.stage)}]</span>
              <span>${esc(e.message)}</span>
            </div>`).join("") : `<div class="mute">Waiting for events...</div>`}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Discovered Businesses (${bizList.length})</h3><div class="card-sub">Click a business to inspect evidence</div></div>
        </div>
        <div class="list-rows" style="max-height:360px;overflow-y:auto">
          ${bizList.length ? bizList.slice(0, 25).map((b) => `
            <div class="list-row clickable" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
              <div class="between"><b>${esc(b.name)}</b>${pill(b.state)}</div>
              <div class="card-sub">${esc((b.area || b.city).split(",")[0])}${b.phone_norm ? " · " + esc(b.phone_norm) : ""}${b.rank ? " · Rank #" + b.rank : ""}</div>
            </div>`).join("") : `<div class="empty">No businesses discovered yet.</div>`}
        </div>
      </div>
    </div>
  `;

  const lb = $("#logbox");
  if (lb) {
    lb.scrollTop = quiet && keepScroll !== undefined && keepScroll + lb.clientHeight < lb.scrollHeight - 40 ? keepScroll : lb.scrollHeight;
  }
  if (!d.active && ["complete", "failed", "cancelled", "interrupted"].includes(r.status)) {
    clearInterval(State.timer);
  }
}

async function cancelRun(rid) {
  await api(`/runs/${rid}/cancel`, { method: "POST" });
  toast("Cancellation requested", "ok");
  render();
}

// ---------- 4. BUSINESSES TABLE ----------
function resetBizFilters() {
  State.bizFilters = { q: "", city: "", status: "", priority: "", suitMin: "", contact: "", quick: "all", sort: "rank_asc" };
  render();
}

async function renderBusinesses(m) {
  const list = await api(`/runs/${State.runId}/businesses${envParam()}`);
  State.bizCache = list;

  if (!list.length) {
    m.innerHTML = `<div class="card empty">No businesses recorded for this run yet.</div>`;
    return;
  }

  const cities = [...new Set(list.map((b) => (b.area || b.city || "").split(",")[0]).filter(Boolean))].sort();
  const f = State.bizFilters;

  const filtered = list.filter((b) => {
    const loc = (b.area || b.city || "").split(",")[0];
    const hasPerson = (b.contacts || []).some((c) => c.channel === "person");
    const hasChan = (b.contacts || []).some((c) => !["person", "none"].includes(c.channel));
    if (f.quick === "ranked" && b.rank == null) return false;
    if (f.quick === "phone" && !b.phone_norm) return false;
    if (f.quick === "site" && !b.website) return false;
    if (f.q && !(b.name + " " + loc + " " + (b.website || "")).toLowerCase().includes(f.q.toLowerCase())) return false;
    if (f.city && loc !== f.city) return false;
    if (f.status && b.state !== f.status) return false;
    if (f.priority && (b.priority || "") !== f.priority) return false;
    if (f.suitMin && (b.suitability ?? 0) < Number(f.suitMin)) return false;
    if (f.contact === "person" && !hasPerson) return false;
    if (f.contact === "channel" && !hasChan) return false;
    if (f.contact === "none" && (hasPerson || hasChan)) return false;
    return true;
  });

  filtered.sort((a, b) => {
    if (f.sort === "total_desc") return (b.total ?? -1) - (a.total ?? -1);
    if (f.sort === "suit_desc") return (b.suitability ?? -1) - (a.suitability ?? -1);
    if (f.sort === "conf_desc") return (b.confidence ?? -1) - (a.confidence ?? -1);
    if (f.sort === "name_asc") return a.name.localeCompare(b.name);
    return (a.rank ?? 9999) - (b.rank ?? 9999) || (b.total ?? -1) - (a.total ?? -1);
  });

  const hasFilters = f.q || f.city || f.status || f.priority || f.suitMin || f.contact || f.quick !== "all";

  m.innerHTML = `
    <div class="card" style="margin-bottom:14px;padding:14px 16px">
      <div class="between" style="margin-bottom:10px">
        <div class="chip-bar">
          ${[
            ["all", `All (${list.length})`],
            ["ranked", `Ranked (${list.filter((x) => x.rank != null).length})`],
            ["phone", `Has phone (${list.filter((x) => x.phone_norm).length})`],
            ["site", `Has website (${list.filter((x) => x.website).length})`],
          ].map(([k, lbl]) => `<button class="chip ${f.quick === k ? "active" : ""}" onclick="State.bizFilters.quick='${k}';renderBusinesses($('#main'))">${lbl}</button>`).join("")}
        </div>
        ${hasFilters ? `<button class="btn btn-sm" onclick="resetBizFilters()">Reset filters</button>` : ""}
      </div>
      <div class="row" style="gap:8px">
        <input id="bf_q" value="${esc(f.q)}" placeholder="Filter by name, locality, or website..." style="flex:1;min-width:200px">
        <select id="bf_city"><option value="">All locations</option>${cities.map((c) => `<option ${f.city === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
        <select id="bf_status">
          <option value="">All statuses</option>
          ${["verified_active", "likely_active", "needs_review", "likely_closed", "rejected"].map((s) => `<option value="${s}" ${f.status === s ? "selected" : ""}>${SL[s]}</option>`).join("")}
        </select>
        <select id="bf_prio">
          <option value="">All priorities</option>
          ${["High", "Medium", "Low"].map((p) => `<option ${f.priority === p ? "selected" : ""}>${p}</option>`).join("")}
        </select>
        <select id="bf_suit">
          <option value="">Suitability: Any</option>
          <option value="60" ${f.suitMin === "60" ? "selected" : ""}>Suitability >= 60</option>
          <option value="40" ${f.suitMin === "40" ? "selected" : ""}>Suitability >= 40</option>
        </select>
        <select id="bf_contact">
          <option value="">Contact: Any</option>
          <option value="person" ${f.contact === "person" ? "selected" : ""}>Named owner or manager</option>
          <option value="channel" ${f.contact === "channel" ? "selected" : ""}>Phone or email</option>
          <option value="none" ${f.contact === "none" ? "selected" : ""}>No contact</option>
        </select>
        <select id="bf_sort">
          <option value="rank_asc" ${f.sort === "rank_asc" ? "selected" : ""}>Sort: Rank</option>
          <option value="total_desc" ${f.sort === "total_desc" ? "selected" : ""}>Sort: Total score</option>
          <option value="suit_desc" ${f.sort === "suit_desc" ? "selected" : ""}>Sort: Suitability</option>
          <option value="conf_desc" ${f.sort === "conf_desc" ? "selected" : ""}>Sort: Confidence</option>
          <option value="name_asc" ${f.sort === "name_asc" ? "selected" : ""}>Sort: Name A to Z</option>
        </select>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div><h3 class="card-title">${filtered.length} of ${list.length} businesses</h3><div class="card-sub">S Suitability · F Feasibility · C Contact · V Confidence</div></div>
        <div class="row" style="gap:4px">
          <span class="tag verified">Verified</span><span class="tag estimated">Estimated</span><span class="tag risk">Risk</span><span class="tag missing">Missing</span>
        </div>
      </div>
      ${filtered.length ? `<div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th><th>Business</th><th>Status</th><th>Priority</th><th>Scores</th><th>Total</th><th>Contact</th><th>Evidence Tags</th>
            </tr>
          </thead>
          <tbody>
            ${filtered.map((b) => {
              const p = b.contacts.find((c) => c.channel === "person");
              const ch = b.contacts.find((c) => !["person", "none"].includes(c.channel));
              return `<tr class="click" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
                <td class="num"><b>${b.rank ?? "-"}</b></td>
                <td>
                  <div style="font-weight:600">${esc(b.name)}</div>
                  <div class="card-sub">${esc((b.area || b.city).split(",")[0])}${b.website ? " · " + esc(b.website.replace(/^https?:\/\//, "").slice(0, 32)) : ""}</div>
                </td>
                <td>${pill(b.state)}<div class="card-sub num" style="margin-top:4px">P(live) ${b.p_live ?? "-"}${b.p_closed ? ` · P(closed) ${b.p_closed}` : ""}</div></td>
                <td>${b.priority ? pill(b.priority) : '<span class="mute">-</span>'}</td>
                <td>${barsMini(b)}</td>
                <td class="num"><b style="font-size:14.5px">${b.total ?? "-"}</b></td>
                <td>
                  ${p ? `<div><b>${esc(p.name)}</b> <span class="mute">${esc(p.designation || "")}</span></div>` : `<span class="mute" style="font-size:12px">No named owner</span>`}
                  ${ch ? `<div class="mono sec" style="margin-top:2px">${esc(ch.channel)} ${esc(ch.value)}</div>` : `<div class="mute" style="font-size:11.5px">No channel</div>`}
                </td>
                <td style="max-width:290px">${(b.tags || []).slice(0, 4).map(tagH).join("")}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>` : `<div class="empty">No businesses match the current filters. <button class="btn btn-sm" onclick="resetBizFilters()" style="margin-left:8px">Reset</button></div>`}
    </div>`;

  const bind = (id, key) => {
    const el = $(id);
    if (!el) return;
    el.oninput = el.onchange = () => {
      State.bizFilters[key] = el.value;
      renderBusinesses(m);
    };
  };
  bind("#bf_q", "q");
  bind("#bf_city", "city");
  bind("#bf_status", "status");
  bind("#bf_prio", "priority");
  bind("#bf_suit", "suitMin");
  bind("#bf_contact", "contact");
  bind("#bf_sort", "sort");
}

// ---------- 5 & 6. BUSINESS PROFILE DRAWER ----------
async function openBusinessDrawer(bid, runId) {
  const rid = runId || State.runId;
  const dr = $("#drawer");
  dr.innerHTML = `<div class="skeleton" style="height:26px;width:55%;margin-bottom:14px"></div><div class="skeleton" style="height:110px"></div>`;
  $("#backdrop").classList.add("open");
  dr.classList.add("open");
  $("#searchPop")?.classList.remove("open");

  try {
    const d = await api(`/businesses/${bid}?run_id=${encodeURIComponent(rid)}&env=${encodeURIComponent(State.env)}`);
    const b = d.business;
    const sc = d.detail?.scores;
    const as = d.detail?.assessment;
    const goodTags = d.tags.filter((t) => t.kind === "verified" || t.kind === "estimated");
    const gapTags = d.tags.filter((t) => t.kind === "missing" || t.kind === "risk");
    const labs = {
      suitability: "Recording Suitability",
      confidence: "Business Confidence",
      contact: "Contact Accessibility",
      feasibility: "Deployment Feasibility",
    };

    dr.innerHTML = `
      <div class="between" style="margin-bottom:10px">
        <div>
          <h2 style="margin:0;font-size:19px">${esc(b.name)}</h2>
          <div class="card-sub">${esc(b.industry || "")} · ${esc(b.sub_industry || "")}</div>
        </div>
        <div class="row" style="gap:6px">
          ${d.messages?.length ? `<button class="btn btn-sm" onclick="closeOverlays();State.outreach.bizId='${esc(bid)}';go('outreach')">Open Outreach</button>` : ""}
          <button class="btn btn-sm" onclick="closeOverlays()">${ic("x")} Close</button>
        </div>
      </div>

      <div class="row" style="margin-bottom:14px;gap:6px">
        ${d.score ? `${pill(d.score.qualified ? "qualified" : d.score.state)} ${pill(d.score.priority || "Low")} <span class="pill s-drafted num">Rank #${d.score.rank ?? "-"} · Total ${d.score.total ?? "-"}</span>` : pill("discovered")}
        <span class="pill s-drafted">Outreach: ${esc(d.outreach_state || "new")}</span>
      </div>

      ${d.score && !d.score.qualified && d.score.qualification_reason ? `<div class="banner warn" style="margin-bottom:10px"><b>Excluded from final list:</b> ${esc(d.score.qualification_reason)}</div>` : ""}
      ${d.company_resolution && d.company_resolution.status && d.company_resolution.status !== "canonical" ? `<div class="banner" style="margin-bottom:10px"><b>Company resolution (${esc(d.company_resolution.status)}):</b> ${esc(d.company_resolution.reason || "")}</div>` : ""}

      <div class="drawer-section" style="border-top:0;padding-top:4px">
        <div class="between" style="margin-bottom:8px">
          <h3 class="card-title">Business Overview</h3>
          <label class="row" style="font-size:12px;cursor:pointer;gap:6px">
            <input type="checkbox" ${b.human_checked ? "checked" : ""} onchange="toggleHumanChecked('${esc(bid)}',this.checked)"> Checked by you
          </label>
        </div>
        <div class="grid g-2" style="font-size:12.5px;gap:8px">
          <div><span class="mute">Address:</span> ${esc(b.address || "Not recorded")}</div>
          <div class="row" style="gap:6px">
            <span><span class="mute">Phone:</span> <span class="mono">${esc(b.phone || b.phone_norm || "Not recorded")}</span></span>
            ${b.phone_norm || b.phone ? `<button class="btn btn-sm" style="padding:2px 6px" onclick="copyText('${esc(b.phone_norm || b.phone)}','Phone copied')">${ic("copy")}</button>` : ""}
          </div>
          <div><span class="mute">Website:</span> ${b.website ? `<a href="${esc(b.website)}" target="_blank" rel="noopener" style="color:var(--info)">${esc(b.website)}</a>` : "None found"}</div>
          <div><span class="mute">Area:</span> ${esc(b.area || b.city)}</div>
        </div>
      </div>

      ${as ? `<div class="banner info" style="margin-top:8px"><b>Verification:</b> ${esc(as.reason)}. Independent groups: <b>${esc(as.pos_groups.join(", ") || "none")}</b>.${as.neg_groups.length ? ` Closure signals: <b>${esc(as.neg_groups.join(", "))}</b>.` : ""} <span class="mute">(${esc(as.weights_status)})</span></div>` : ""}
      ${d.website_candidates && d.website_candidates.length ? `<div class="banner" style="margin-top:6px;font-size:12px"><b>Website candidates:</b> ${d.website_candidates.slice(0, 4).map((wc) => `<div><code>${esc(wc.domain || wc.url)}</code> · <b>${esc(wc.status)}</b> (${esc(wc.reason)})</div>`).join("")}</div>` : ""}

      <div class="drawer-section">
        <h3 class="card-title" style="margin-bottom:8px">Why Selected</h3>
        <div style="margin-bottom:10px">${goodTags.length ? goodTags.map(tagH).join("") : `<span class="mute">No positive feature tags yet</span>`}</div>
        <div class="card-sub" style="margin-bottom:4px">Research Gaps</div>
        <div>${gapTags.length ? gapTags.map(tagH).join("") : `<span class="mute">No gaps flagged</span>`}</div>
      </div>

      ${sc ? `
        <div class="drawer-section">
          <h3 class="card-title" style="margin-bottom:8px">Qualification Scores</h3>
          <div class="score-ring-grid">
            ${Object.entries(labs).map(([k, lbl]) => `
              <div class="score-box">
                <span class="card-sub">${lbl}</span>
                <b>${sc[k].score}</b>
                <div class="progress-bar" style="margin-top:6px"><div style="width:${sc[k].score}%"></div></div>
              </div>`).join("")}
          </div>
          ${Object.entries(labs).map(([k, lbl]) => `
            <details style="margin-top:7px">
              <summary style="cursor:pointer;font-size:12.5px;color:var(--text-sec)">${lbl}: <b class="num">${sc[k].score}</b></summary>
              <div style="padding-top:5px">
                ${sc[k].components.map((c) => `
                  <div class="comp-row">
                    <div><b>${esc(c.label)}</b><div class="card-sub">${esc(c.note || "")}</div></div>
                    <span class="tag ${c.basis === "verified" ? "verified" : c.basis === "missing" ? "missing" : "estimated"}">${esc(c.basis)}</span>
                    <b class="mono">${c.points}/${c.max}</b>
                  </div>`).join("")}
              </div>
            </details>`).join("")}
        </div>` : ""}

      <div class="drawer-section">
        <h3 class="card-title" style="margin-bottom:8px">Decision-Makers & Channels</h3>
        ${d.contacts.length ? `<div class="list-rows">${d.contacts.map((c) => `
          <div class="list-row between" style="padding:8px 0">
            <div>${c.channel === "person" ? `<b>${esc(c.name)}</b> <span class="sec">${esc(c.designation || "")}</span>` : `<span class="mono">${esc(c.channel)} · ${esc(c.value)}</span>`}</div>
            <div class="row" style="gap:6px">
              <span class="tag ${c.status === "verified" || c.channel_verified ? "verified" : c.status === "not_found" ? "missing" : "estimated"}">${esc(c.status)}${c.channel !== "person" && c.status === "generic" ? (c.channel_verified ? " · verified" : " · inferred") : ""}</span>
              <span class="card-sub mono">conf ${c.confidence}</span>
              ${c.value ? `<button class="btn btn-sm" style="padding:2px 6px" onclick="copyText('${esc(c.value)}','Copied')">${ic("copy")}</button>` : ""}
            </div>
          </div>`).join("")}</div>` : `<div class="mute">No contacts found</div>`}
      </div>

      ${State.bizCache.length > 1 ? `
        <div class="drawer-section">
          <h3 class="card-title" style="margin-bottom:8px">Compare Ranking</h3>
          <div class="row">
            <select id="cmpTarget" style="flex:1">${State.bizCache.filter((x) => x.business_id !== bid && x.total != null).map((x) => `<option value="${esc(x.business_id)}">${esc(x.name)} (#${x.rank ?? "-"} · ${x.total})</option>`).join("")}</select>
            <button class="btn btn-sm" onclick="runCompare('${esc(bid)}','${esc(rid)}')">Compare</button>
          </div>
          <div id="cmpResult" class="card-sub" style="margin-top:8px"></div>
        </div>` : ""}

      <div class="drawer-section">
        <h3 class="card-title" style="margin-bottom:8px">Evidence Timeline (${d.evidence.length})</h3>
        ${d.evidence.length ? `<div class="list-rows">${d.evidence.map((e) => `
          <div class="list-row" style="padding:9px 0">
            <div class="between">
              <div>
                <span class="tag ${e.polarity === "positive" ? "verified" : e.polarity === "negative" ? "risk" : "missing"}">${esc(e.polarity)}</span>
                <b>${esc(e.claim_type)}</b>: <span class="sec">${esc(e.claim_value)}</span>
              </div>
              <span class="card-sub mono">${e.published_at ? "pub " + esc(e.published_at.slice(0, 10)) : "pub unknown"} · obs ${esc(e.observed_at.slice(0, 10))}</span>
            </div>
            <div class="card-sub mono" style="margin-top:3px">${esc(e.source_name)} (${esc(e.source_type)}) · group ${esc(e.independence_group)} · rel ${e.reliability} · conf ${e.confidence}</div>
            ${e.quote ? `<div class="quote">"${esc(e.quote)}"</div>` : ""}
          </div>`).join("")}</div>` : `<div class="mute">No evidence recorded yet</div>`}
      </div>

      <div class="drawer-section">
        <h3 class="card-title" style="margin-bottom:8px">Add Manual Evidence</h3>
        <div class="grid" style="gap:8px">
          <div class="row">
            <select id="me_t">
              <option>owner</option><option>manager</option><option>phone</option><option>email</option>
              <option>recent_activity</option><option>workforce</option><option>bays</option><option>services</option><option>closure</option><option>note</option>
            </select>
            <input id="me_v" placeholder='Value e.g. {"name":"R. Reddy","designation":"owner"}' style="flex:1;min-width:220px">
          </div>
          <div class="row">
            <input id="me_u" placeholder="Source URL or verification note" style="flex:1">
            <input id="me_d" placeholder="Published YYYY-MM-DD" style="width:165px">
            <button class="btn btn-primary btn-sm" onclick="addManualEv('${esc(bid)}','${esc(rid)}')">Save & Recompute</button>
          </div>
        </div>
      </div>
    `;
    hydrateIcons();
  } catch (e) {
    dr.innerHTML = `<div class="banner err">${esc(e.message)}</div>`;
  }
}

async function toggleHumanChecked(bid, val) {
  try {
    await api(`/businesses/${bid}/edit`, { method: "POST", body: { human_checked: val } });
    toast("Updated verification status", "ok");
  } catch (e) { toast(e.message, "err"); }
}

async function runCompare(bid, rid) {
  const other = $("#cmpTarget")?.value;
  if (!other) return;
  try {
    const r = await api(`/runs/${rid}/compare?a=${encodeURIComponent(bid)}&b=${encodeURIComponent(other)}`);
    $("#cmpResult").textContent = r.text;
  } catch (e) { toast(e.message, "err"); }
}

async function addManualEv(bid, rid) {
  try {
    await api(`/businesses/${bid}/evidence`, {
      method: "POST",
      body: {
        run_id: rid,
        claim_type: $("#me_t").value,
        claim_value: $("#me_v").value,
        source_url: $("#me_u").value || null,
        published_at: $("#me_d").value || null,
      },
    });
    await api(`/runs/${rid}/recompute`, { method: "POST" });
    toast("Evidence added and scores updated", "ok");
    openBusinessDrawer(bid, rid);
  } catch (e) { toast(e.message, "err"); }
}

// ---------- 7. CONTACTS ----------
async function renderContacts(m) {
  const cs = await api(`/runs/${State.runId}/contacts${envParam()}`);
  if (!cs.length) {
    m.innerHTML = `<div class="card empty">No contacts found in this run yet.</div>`;
    return;
  }
  m.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div><h3 class="card-title">Contacts (${cs.length})</h3><div class="card-sub">People and channels extracted from evidence</div></div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Business</th><th>Rank</th><th>Contact</th><th>Channel</th><th>Verification</th><th>Confidence</th><th></th></tr></thead>
          <tbody>
            ${cs.map((c) => `<tr>
              <td><b>${esc(c.business_name)}</b><div class="card-sub">${esc((c.area || c.city).split(",")[0])}</div></td>
              <td class="num">#${c.rank ?? "-"}</td>
              <td>${c.channel === "person" ? `<b>${esc(c.name)}</b> <span class="sec">${esc(c.designation || "")}</span>` : `<span class="mono">${esc(c.value)}</span>`}</td>
              <td><span class="pill s-drafted">${esc(c.channel)}</span></td>
              <td><span class="tag ${c.status === "verified" || c.channel_verified ? "verified" : "estimated"}">${esc(c.status)}${c.channel !== "person" ? (c.channel_verified ? " · verified" : " · inferred") : ""}</span></td>
              <td class="mono">${c.confidence}</td>
              <td class="row" style="gap:6px">
                ${c.value ? `<button class="btn btn-sm" onclick="copyText('${esc(c.value)}','Contact copied')" title="Copy">${ic("copy")}</button>` : ""}
                <button class="btn btn-sm" onclick="openBusinessDrawer('${esc(c.business_id)}','${esc(State.runId)}')">Inspect</button>
              </td>
            </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;
}

// ---------- 8. OUTREACH ----------
async function renderOutreach(m) {
  const [summary, msgs] = await Promise.all([
    api(`/runs/${State.runId}/outreach${envParam()}`),
    api(`/runs/${State.runId}/messages${envParam()}`),
  ]);

  if (!msgs.length) {
    m.innerHTML = `<div class="card empty">No outreach drafts yet. Drafts are created for ranked businesses when a run finishes.</div>`;
    return;
  }

  const byBiz = {};
  msgs.forEach((x) => {
    if (!byBiz[x.business_id]) {
      byBiz[x.business_id] = { id: x.business_id, name: x.business_name, state: x.outreach_state || "drafted", msgs: [] };
    }
    byBiz[x.business_id].msgs.push(x);
  });

  const bizList = Object.values(byBiz).filter((b) => !State.outreach.q || b.name.toLowerCase().includes(State.outreach.q.toLowerCase()));
  if (!State.outreach.bizId || !byBiz[State.outreach.bizId]) {
    State.outreach.bizId = bizList[0]?.id || Object.keys(byBiz)[0];
  }
  const activeBiz = byBiz[State.outreach.bizId];
  if (!State.outreach.msgId || !activeBiz.msgs.some((x) => x.id === State.outreach.msgId)) {
    State.outreach.msgId = activeBiz.msgs[0]?.id;
  }
  const activeMsg = activeBiz.msgs.find((x) => x.id === State.outreach.msgId) || activeBiz.msgs[0];

  m.innerHTML = `
    <div class="banner ${State.env === "demo" ? "info" : summary.test_recipients.length ? "info" : "warn"}">
      ${State.env === "demo"
        ? `<b>DEMO · DRAFT-ONLY:</b> Outreach drafts in Delhi Demo are never sent to real businesses.`
        : `<b>Sending Guard:</b> Test emails send only to <code>TEST_RECIPIENTS</code> (${summary.test_recipients.length ? esc(summary.test_recipients.join(", ")) : "<b>none configured, sending blocked</b>"}).`}
      Mailer: <b>${esc(summary.mailer)}</b>${summary.mailer === "simulated" ? " (writes local outbox files)" : ""}. LinkedIn, calls, and WhatsApp are manual.
    </div>

    <div class="outreach-split">
      <div class="card" style="padding:14px">
        <input id="outSearch" value="${esc(State.outreach.q)}" placeholder="Filter businesses..." class="full" style="margin-bottom:8px">
        <div class="biz-list-col list-rows">
          ${bizList.map((b) => `
            <div class="list-row clickable ${b.id === activeBiz.id ? "selected" : ""}" onclick="State.outreach.bizId='${esc(b.id)}';State.outreach.msgId=null;render()">
              <div class="between"><b>${esc(b.name)}</b>${pill(b.state)}</div>
              <div class="card-sub" style="margin-top:3px">${b.msgs.length} drafts · ${b.msgs.filter((x) => x.status === "sent").length} sent</div>
            </div>`).join("")}
        </div>
      </div>

      <div class="card">
        <div class="between" style="margin-bottom:12px">
          <div>
            <h2 style="margin:0;font-size:17px">${esc(activeBiz.name)}</h2>
            <div class="card-sub" style="margin-top:3px">Status: ${pill(activeBiz.state)}</div>
          </div>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" onclick="copyText($('#msgBody').value,'Draft copied')">${ic("copy")} Copy</button>
            <button class="btn btn-sm" onclick="openBusinessDrawer('${esc(activeBiz.id)}','${esc(State.runId)}')">View Profile</button>
          </div>
        </div>

        <div class="channel-tabs">
          ${activeBiz.msgs.map((x) => `
            <button class="ch-tab ${x.id === activeMsg.id ? "active" : ""}" onclick="State.outreach.msgId='${esc(x.id)}';render()">
              ${esc(x.channel)}${x.kind === "followup" ? ` #${x.sequence}` : ""} · ${esc(x.status)}
            </button>`).join("")}
        </div>

        <div class="between" style="margin-bottom:10px">
          <div class="row" style="gap:6px">
            ${pill(activeMsg.status)}
            ${activeMsg.delivery ? `<span class="tag estimated">${esc(activeMsg.delivery)}</span>` : ""}
            ${activeMsg.edited_by_hand ? `<span class="tag estimated">Edited by hand</span>` : ""}
          </div>
          <span class="card-sub">${esc(activeMsg.review_notes || "")}</span>
        </div>

        ${activeMsg.channel === "email" ? `
          <label class="card-sub" style="display:block;margin-bottom:4px">Subject</label>
          <input id="msgSubj" class="full" value="${esc(activeMsg.subject || "")}" ${activeMsg.status === "sent" ? "disabled" : ""} style="margin-bottom:10px">
        ` : ""}
        <div class="between" style="margin-bottom:4px">
          <label class="card-sub">Message</label>
          <span class="card-sub mono" id="msgCharCount">${activeMsg.body.length}${activeMsg.channel === "linkedin_note" ? " / 300" : ""} chars</span>
        </div>
        <textarea id="msgBody" class="full" rows="11" ${activeMsg.status === "sent" ? "disabled" : ""} style="font-family:var(--font);line-height:1.55">${esc(activeMsg.body)}</textarea>

        <div class="between" style="margin-top:14px">
          <div class="row" style="gap:8px">
            ${activeMsg.status !== "sent" ? `<button class="btn btn-sm" onclick="saveMsgEdit('${esc(activeMsg.id)}',${activeMsg.channel === "email"})">Save Edit</button>` : ""}
            ${["drafted", "flagged"].includes(activeMsg.status) ? `<button class="btn btn-primary btn-sm" onclick="approveMsg('${esc(activeMsg.id)}')">Approve</button>` : ""}
            ${["drafted", "approved"].includes(activeMsg.status) && activeMsg.channel !== "email" ? `<button class="btn btn-success btn-sm" onclick="markManual('${esc(activeMsg.id)}')">Mark Sent Manually</button>` : ""}
          </div>
          <div class="row" style="gap:8px">
            ${activeMsg.status === "approved" && activeMsg.channel === "email" ? `
              <select id="testRecip">${summary.test_recipients.map((r) => `<option>${esc(r)}</option>`).join("") || `<option value="">No TEST_RECIPIENTS set</option>`}</select>
              <button class="btn btn-primary btn-sm" onclick="sendTestMsg('${esc(activeMsg.id)}')">${ic("send")} Send Test</button>
            ` : ""}
            ${activeMsg.status === "sent" && activeMsg.channel === "email" ? `<button class="btn btn-sm" onclick="openReplyModal('${esc(activeMsg.id)}')">Simulate Reply</button>` : ""}
          </div>
        </div>
      </div>
    </div>`;

  const os = $("#outSearch");
  if (os) os.oninput = () => { State.outreach.q = os.value; renderOutreach(m); };
  const mb = $("#msgBody");
  if (mb) mb.oninput = () => {
    const el = $("#msgCharCount");
    if (el) el.textContent = `${mb.value.length}${activeMsg.channel === "linkedin_note" ? " / 300" : ""} chars`;
  };
  hydrateIcons();
}

async function saveMsgEdit(mid, hasSubj) {
  try {
    await api(`/messages/${mid}/edit`, {
      method: "POST",
      body: { subject: hasSubj ? $("#msgSubj").value : null, body: $("#msgBody").value },
    });
    toast("Draft saved", "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

async function approveMsg(mid) {
  try {
    await api(`/messages/${mid}/approve`, { method: "POST" });
    toast("Draft approved", "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

async function markManual(mid) {
  try {
    await api(`/messages/${mid}/mark-manual`, { method: "POST" });
    toast("Logged manual send", "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

async function sendTestMsg(mid) {
  const rec = $("#testRecip")?.value;
  if (!rec) return toast("Set TEST_RECIPIENTS in .env before sending", "err");
  try {
    const r = await api(`/messages/${mid}/send-test`, { method: "POST", body: { recipient: rec } });
    toast(`Sent via ${r.delivery} to ${rec}`, "ok");
    render();
  } catch (e) { toast("Refused: " + e.message, "err"); }
}

function openReplyModal(mid) {
  const modal = $("#modal");
  modal.innerHTML = `
    <div class="between" style="margin-bottom:12px">
      <h2 style="margin:0;font-size:17px">Simulate Test Reply</h2>
      <button class="btn btn-sm" onclick="closeOverlays()">${ic("x")}</button>
    </div>
    <p class="card-sub">Include <b>STOP</b> to verify automatic opt-out and follow-up cancellation.</p>
    <textarea id="repBody" class="full" rows="4" placeholder="e.g. Sounds good, call me tomorrow."></textarea>
    <div class="between" style="margin-top:12px">
      <button class="btn btn-sm" onclick="closeOverlays()">Cancel</button>
      <button class="btn btn-primary btn-sm" onclick="submitSimReply('${esc(mid)}')">Record Reply</button>
    </div>`;
  $("#backdrop").classList.add("open");
  modal.classList.add("open");
  hydrateIcons();
}

async function submitSimReply(mid) {
  try {
    const r = await api(`/messages/${mid}/simulate-reply`, { method: "POST", body: { body: $("#repBody").value } });
    closeOverlays();
    toast(`Reply classified as ${r.classification}`, "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

// ---------- 9. FOLLOW-UPS ----------
async function renderFollowups(m) {
  const [s, msgs] = await Promise.all([
    api(`/runs/${State.runId}/outreach${envParam()}`),
    api(`/runs/${State.runId}/messages${envParam()}`),
  ]);
  const nowIso = new Date().toISOString();
  const cnt = (o, k) => o[k] || 0;

  const byBiz = {};
  msgs.forEach((x) => {
    byBiz[x.business_id] = byBiz[x.business_id] || { id: x.business_id, name: x.business_name, state: x.outreach_state || "drafted", msgs: [] };
    byBiz[x.business_id].msgs.push(x);
  });

  const tabs = [
    ["due", `Upcoming (${s.jobs.filter((j) => j.status === "pending").length})`],
    ["replied", `Replies (${s.inbound.filter((i) => i.classification === "replied").length})`],
    ["waiting", `Waiting (${cnt(s.states, "sent") + cnt(s.states, "followup_due")})`],
    ["completed", `Completed (${cnt(s.states, "completed")})`],
    ["optout", `Opt-outs & Bounced (${cnt(s.states, "opted_out") + cnt(s.states, "bounced") + s.inbound.filter((i) => i.classification !== "replied").length})`],
  ];

  let bodyHtml = "";
  if (State.followupTab === "due") {
    bodyHtml = s.jobs.length
      ? `<div class="list-rows">${s.jobs.map((j) => {
          const overdue = j.status === "pending" && j.due_at <= nowIso;
          return `<div class="list-row clickable" onclick="openBusinessDrawer('${esc(j.business_id)}','${esc(State.runId)}')">
            <div class="between">
              <b>${esc(j.name)} · Follow-up #${j.seq}</b>
              <span class="pill ${overdue ? "s-followup_due" : "s-drafted"}">${overdue ? "Overdue" : esc(j.status)}</span>
            </div>
            <div class="card-sub mono" style="margin-top:3px">Due ${esc(j.due_at.replace("T", " ").slice(0, 16))}</div>
          </div>`;
        }).join("")}</div>`
      : `<div class="empty">No follow-ups scheduled yet. Send an approved email to schedule follow-ups.</div>`;
  } else if (State.followupTab === "replied" || State.followupTab === "optout") {
    const want = State.followupTab === "replied" ? ["replied"] : ["opted_out", "bounced"];
    const items = s.inbound.filter((i) => want.includes(i.classification));
    bodyHtml = items.length
      ? `<div class="list-rows">${items.map((i) => `
        <div class="list-row clickable" onclick="openBusinessDrawer('${esc(i.business_id)}','${esc(State.runId)}')">
          <div class="between"><b>${esc(i.name)}</b>${pill(i.classification)}</div>
          <div class="card-sub mono" style="margin:3px 0">${esc(i.sender)} · ${esc(i.received_at.slice(0, 16))}</div>
          <div class="sec">${esc(i.body.slice(0, 240))}</div>
        </div>`).join("")}</div>`
      : `<div class="empty">No messages in this category.</div>`;
  } else {
    const wantStates = State.followupTab === "waiting" ? ["sent", "followup_due"] : ["completed"];
    const convs = Object.values(byBiz).filter((b) => wantStates.includes(b.state));
    bodyHtml = convs.length
      ? `<div class="list-rows">${convs.map((b) => `
        <div class="list-row clickable" onclick="openBusinessDrawer('${esc(b.id)}','${esc(State.runId)}')">
          <div class="between"><b>${esc(b.name)}</b>${pill(b.state)}</div>
          <div class="card-sub" style="margin-top:3px">${b.msgs.filter((x) => x.status === "sent").length} sent message(s)</div>
        </div>`).join("")}</div>`
      : `<div class="empty">No conversations in this state.</div>`;
  }

  m.innerHTML = `
    <div class="card">
      <div class="between" style="margin-bottom:12px">
        <div><h3 class="card-title">Follow-up Schedule</h3><div class="card-sub">Delays: ${esc((State.cfg?.followup_days || [3, 7]).join(", "))} days · Replies and STOP cancel pending jobs</div></div>
        <div class="row" style="gap:8px">
          <button class="btn btn-sm" onclick="pollMail()">${ic("refresh-cw")} Poll Replies</button>
          <button class="btn btn-primary btn-sm" onclick="runFollowupTick()">Check Due Follow-ups</button>
        </div>
      </div>
      <div class="channel-tabs">
        ${tabs.map(([id, lbl]) => `<button class="ch-tab ${State.followupTab === id ? "active" : ""}" onclick="State.followupTab='${id}';render()">${lbl}</button>`).join("")}
      </div>
      ${bodyHtml}
    </div>`;
  hydrateIcons();
}

async function pollMail() {
  try {
    const r = await api("/mail/poll", { method: "POST" });
    toast(`Polled replies: ${r.new_replies} matched, ${r.unmatched} unmatched`, "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

async function runFollowupTick() {
  try {
    const r = await api("/followups/tick", { method: "POST" });
    toast(`Drafted ${r.drafted.length} due follow-up(s)`, "ok");
    render();
  } catch (e) { toast(e.message, "err"); }
}

// ---------- 10. REPORTS ----------
async function renderReports(m) {
  const d = await api(`/runs/${State.runId}/export${envParam()}`);
  const isDemo = State.env === "demo";
  const sc = State.cfg?.sheets_configured;
  const sr = State.cfg?.sheets_ready;
  const mode = State.cfg?.sheets_auth_mode;
  let sheetsHint = "";
  if (!sr) {
    if (mode === "oauth_pending" && sc) {
      sheetsHint = `<div class="banner">Google OAuth client is configured, but authorization has not been completed yet. Run <code>.venv/bin/python -m bdagent.sheets auth</code> once (external apps in Testing mode expire every 7 days), or download CSV below.</div>`;
    } else {
      sheetsHint = `<div class="banner">Google Sheets push requires <code>GOOGLE_SHEETS_SPREADSHEET_ID</code> and Google OAuth (<code>GOOGLE_SHEETS_OAUTH_CLIENT_FILE</code> + <code>python -m bdagent.sheets auth</code>) in <code>.env</code>. CSV download is always available.</div>`;
    }
  }
  m.innerHTML = `
    <div class="card">
      <div class="between" style="margin-bottom:12px">
        <div>
          <h3 class="card-title">${isDemo ? "Delhi Demo Export" : "Hyderabad Assessment Sheet"} (${d.rows.length} rows, ${d.columns.length} columns)</h3>
          <div class="card-sub">Strictly scoped to ${esc(d.city || (isDemo ? "Delhi" : "Hyderabad"))} (${esc(d.environment || State.env)}). Only qualified ranked leads are exported.</div>
        </div>
        <div class="row" style="gap:8px">
          <a class="btn btn-sm" href="/api/runs/${esc(State.runId)}/export.csv${envParam()}">${ic("download")} Download CSV</a>
          <button class="btn btn-primary btn-sm" onclick="pushSheets()">${ic("file-spreadsheet")} Export to Google Sheets</button>
        </div>
      </div>
      ${sheetsHint}
      ${d.rows.length ? `<div class="table-wrap"><table>
        <thead><tr>${d.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
        <tbody>${d.rows.map((r) => `<tr>${r.map((cell, i) => `<td style="min-width:${[45, 210, 140, 150, 180, 210, 260, 200, 160, 200, 110, 280, 75, 80, 80][i] || 120}px;font-size:12px;white-space:pre-wrap">${esc(String(cell).slice(0, i === 11 ? 260 : 380))}</td>`).join("")}</tr>`).join("")}</tbody>
      </table></div>` : `<div class="empty">No ranked leads ready to export yet.</div>`}
    </div>`;
  hydrateIcons();
}

async function pushSheets() {
  try {
    const r = await api(`/runs/${State.runId}/export-sheets${envParam()}`, { method: "POST", body: {} });
    toast(
      `Exported ${r.rows_exported} rows to ${r.worksheet}`,
      "ok",
      r.url ? { linkUrl: r.url, linkText: "Open Google Sheet", duration: 7000 } : {}
    );
  } catch (e) { toast(e.message, "err"); }
}

// ---------- 11. DATA SOURCES & SETTINGS ----------
async function renderSources(m) {
  const p = State.cfg.providers;
  const q = State.cfg.quotas || {};
  const u = State.cfg.usage || {};
  const sheetsMode = State.cfg.sheets_auth_mode;
  const sheetsStatus = State.cfg.sheets_ready
    ? (sheetsMode === "oauth" ? "Configured (OAuth)" : "Configured (Service Account)")
    : (State.cfg.sheets_configured ? "Needs OAuth consent" : "Not configured");
  const rows = [
    ["OpenStreetMap (Overpass / Nominatim)", true, "osm", "Free ODbL data. Limited phone and website coverage in India.", "Configured"],
    ["Google Places API (New)", p.google_places, "google_places", "Add GOOGLE_PLACES_API_KEY in .env for phones, websites, status, and review dates.", null],
    ["Web Search (Serper / Tavily / Brave)", p.serper || p.tavily || p.brave, "serper", "Add SERPER_API_KEY, TAVILY_API_KEY, or BRAVE_API_KEY for website discovery.", null],
    ["LLM Extractor", !!p.llm, "llm", p.llm ? `Active: ${p.llm}` : "Optional (ANTHROPIC_API_KEY, GEMINI_API_KEY, or OPENROUTER_API_KEY).", null],
    ["Gmail SMTP / IMAP", State.cfg.mailer === "gmail", "gmail", "Add GMAIL_USER and GMAIL_APP_PASSWORD in .env, otherwise local outbox is used.", null],
    ["Google Sheets Export", !!p.google_sheets, "sheets", "Use Desktop OAuth (GOOGLE_SHEETS_OAUTH_CLIENT_FILE + python -m bdagent.sheets auth; external Testing-mode apps expire every 7 days) or service account.", sheetsStatus],
  ];

  m.innerHTML = `
    <div class="card">
      <div class="card-header"><div><h3 class="card-title">Providers & Quotas</h3><div class="card-sub">Unconfigured providers stay disabled without fallback mock data</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>Provider</th><th>Status</th><th>Monthly Usage</th><th>Notes</th></tr></thead>
        <tbody>
          ${rows.map(([name, ok, key, note, statusLbl]) => {
            const used = u[key] || 0;
            const limit = q[key];
            const tagCls = ok ? (statusLbl === "Needs OAuth consent" ? "estimated" : "verified") : "missing";
            const lbl = statusLbl || (ok ? "Configured" : "Not configured");
            return `<tr>
              <td><b>${name}</b></td>
              <td><span class="tag ${tagCls}">${esc(lbl)}</span></td>
              <td class="mono">${limit ? `${used} / ${limit}` : "n/a"}</td>
              <td class="sec">${esc(note)}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table></div>
    </div>`;
}

async function renderSettings(m) {
  const c = State.cfg;
  m.innerHTML = `
    <div class="grid g-2">
      <div class="card">
        <div class="card-header"><div><h3 class="card-title">Scoring Weights</h3><div class="card-sub">${esc(c.weights_status)}</div></div></div>
        ${Object.entries(c.weights).map(([k, v]) => `
          <div class="comp-row">
            <span style="text-transform:capitalize">${esc(k)}</span>
            <div class="progress-bar" style="width:160px"><div style="width:${Math.round(v * 100)}%"></div></div>
            <b class="mono">${Math.round(v * 100)}%</b>
          </div>`).join("")}
      </div>

      <div class="card">
        <div class="card-header"><div><h3 class="card-title">Outreach & Safety</h3><div class="card-sub">Configured via .env and enforced in code</div></div></div>
        <div class="comp-row"><span>Sender Name</span><b>${esc(c.sender_name)}</b></div>
        <div class="comp-row"><span>Mailer Mode</span><span class="pill s-drafted">${esc(c.mailer)}</span></div>
        <div class="comp-row"><span>Follow-up Delays (days)</span><b class="mono">${esc(c.followup_days.join(", "))}</b></div>
        <div class="comp-row"><span>Test Recipients</span><b class="mono">${c.test_recipients.length ? esc(c.test_recipients.join(", ")) : "None (sending blocked)"}</b></div>
      </div>
    </div>`;
}

// ---------- 12. INTERACTIVE DELHI DEMO WORKSPACE (PHASE 2) ----------
async function runDemoStage(stage, tabAfter) {
  if (!State.runId) return;
  try {
    await api(`/runs/${State.runId}/stages/${encodeURIComponent(stage)}${envParam()}`, { method: "POST" });
    if (tabAfter) State.demoTab = tabAfter;
    toast(`Stage '${stage.replace(/_/g, " ")}' started`, "ok");
    await renderDemoWorkspace($("#main"), false);
  } catch (e) {
    toast(e.message, "err");
  }
}

async function renderDemoWorkspace(m, quiet) {
  if (State.env !== "demo") {
    switchEnvironment("demo");
    return;
  }
  if (!State.runId) {
    m.innerHTML = `
      <div class="card empty">
        <h3 class="card-title" style="margin-bottom:6px">No Active Delhi Demo Run</h3>
        <p class="card-sub" style="margin-bottom:14px">Click <b>Start Delhi Demo Run</b> to create an isolated Delhi research run that you control stage by stage. Existing Hyderabad assessment data will remain locked.</p>
        <div class="row" style="justify-content:center;gap:10px">
          <button class="btn btn-primary" onclick="openNewResearchModal()">${ic("play")} Start Delhi Demo Run</button>
          <button class="btn" onclick="switchEnvironment('assessment')">View Assessment · Hyderabad</button>
        </div>
      </div>`;
    return;
  }

  const [d, bizList, csList, msgs] = await Promise.all([
    api(`/runs/${State.runId}?after=${State.lastEv}&env=demo`),
    api(`/runs/${State.runId}/businesses?env=demo`),
    api(`/runs/${State.runId}/contacts?env=demo`),
    api(`/runs/${State.runId}/messages?env=demo`),
  ]);
  State.bizCache = bizList;
  if (d.events.length) {
    State.evLog = State.evLog.concat(d.events);
    State.lastEv = d.events[d.events.length - 1].id;
  }
  const r = d.run, c = d.counters, st = d.stages || {}, deps = d.stage_deps || {};
  const demoStages = d.demo_stages || ["discover", "verify_websites", "collect_evidence", "verify", "contacts", "qualify", "outreach"];
  const doneCount = demoStages.filter((s) => st[s]?.status === "done").length;
  const pct = Math.round((doneCount / demoStages.length) * 100);

  const stageDone = (s) => st[s]?.status === "done";
  const missingDep = (s) => (deps[s] || []).find((dep) => !stageDone(dep)) || null;

  const STAGE_CARDS = [
    {
      num: "1", id: "discover", label: "Discover Businesses", tab: "discovered",
      desc: "Search Delhi independent car workshops via OSM / Serper Places / Google Places.",
      metric: `${c.businesses_discovered} businesses found`,
    },
    {
      num: "2", id: "verify_websites", label: "Verify Websites", tab: "websites",
      desc: "Verify domain ownership, reject directories/aggregators, check identity match.",
      metric: `${c.validated_websites} accepted · ${c.rejected_website_candidates} rejected`,
    },
    {
      num: "3", id: "collect_evidence", label: "Collect Evidence", tab: "evidence",
      desc: "Extract dated service signals, quotes, and URLs into append-only evidence.",
      metric: `${c.evidence_collected} evidence rows`,
    },
    {
      num: "4", id: "verify", label: "Verify Business Activity", tab: "activity",
      desc: "Score independence groups, P(live), and fresh operational activity <= 365 days.",
      metric: `${c.verified_active ?? (c.states?.verified_active || 0)} verified active · ${c.fresh_activity_count} fresh`,
    },
    {
      num: "5", id: "contacts", label: "Verify Contacts", tab: "contacts",
      desc: "Classify phones, emails, WhatsApp as verified, inferred, or unverified directory.",
      metric: `${c.verified_contacts} verified · ${c.inferred_contacts} inferred`,
    },
    {
      num: "6", id: "qualify", label: "Qualify Leads", tab: "qualify",
      desc: "Resolve duplicate companies, apply strict qualification gates, rank & score.",
      metric: `${c.qualified} qualified · ${c.held_for_review} held`,
    },
    {
      num: "7", id: "outreach", label: "Generate Outreach Drafts", tab: "outreach",
      desc: "Prepare draft-only personalized outreach scripts. Never sends automatically.",
      metric: `${c.drafted} drafts · 0 sent`,
    },
  ];

  const exportReady = stageDone("qualify");
  const wcs = d.website_candidates || [];
  const evRows = d.evidence_rows || [];
  const qualifiedRows = bizList.filter((b) => b.qualified);
  const heldRows = bizList.filter((b) => !b.qualified);

  const tabs = [
    ["discovered", `Discovered (${bizList.length})`],
    ["websites", `Websites (${wcs.length})`],
    ["evidence", `Evidence (${evRows.length})`],
    ["activity", `Activity (${bizList.filter((b) => b.state && b.state !== "discovered").length})`],
    ["contacts", `Contacts (${csList.length})`],
    ["qualify", `Qualification (${qualifiedRows.length} qual / ${heldRows.length} held)`],
    ["outreach", `Drafts (${msgs.length})`],
    ["logs", `Logs & Providers`],
  ];

  let tabBody = "";
  if (State.demoTab === "discovered") {
    tabBody = bizList.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Business</th><th>Area / Address</th><th>Phone</th><th>Status</th></tr></thead>
      <tbody>${bizList.slice(0, 30).map((b) => `<tr class="click" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
        <td><b>${esc(b.name)}</b></td>
        <td class="sec">${esc(b.address || b.area || b.city)}</td>
        <td class="mono">${esc(b.phone_norm || "-")}</td>
        <td>${pill(b.state)}</td>
      </tr>`).join("")}</tbody></table></div>` : `<div class="empty">Click <b>Discover Businesses</b> to populate real Delhi candidates.</div>`;
  } else if (State.demoTab === "websites") {
    tabBody = wcs.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Business</th><th>Candidate Domain</th><th>Decision</th><th>Reason</th><th>Source</th></tr></thead>
      <tbody>${wcs.map((w) => `<tr class="click" onclick="openBusinessDrawer('${esc(w.business_id)}','${esc(State.runId)}')">
        <td><b>${esc(w.business_name)}</b></td>
        <td class="mono">${esc(w.domain || w.url)}</td>
        <td><span class="tag ${w.status === "validated" ? "verified" : "risk"}">${esc(w.status)}</span></td>
        <td class="sec">${esc(w.reason)}</td>
        <td class="mono mute">${esc(w.source_provider || "-")}</td>
      </tr>`).join("")}</tbody></table></div>` : `<div class="empty">Run <b>Verify Websites</b> to inspect accepted vs rejected candidate domains.</div>`;
  } else if (State.demoTab === "evidence") {
    tabBody = evRows.length ? `<div class="list-rows">${evRows.map((e) => `
      <div class="list-row clickable" onclick="openBusinessDrawer('${esc(e.business_id)}','${esc(State.runId)}')">
        <div class="between">
          <div><span class="tag ${e.polarity === "positive" ? "verified" : e.polarity === "negative" ? "risk" : "missing"}">${esc(e.polarity)}</span> <b>${esc(e.business_name)}</b> · ${esc(e.claim_type)}: <span class="sec">${esc(e.claim_value)}</span></div>
          <span class="card-sub mono">${e.published_at ? "pub " + esc(e.published_at.slice(0, 10)) : "pub unknown"} · obs ${esc((e.observed_at || "").slice(0, 10))}</span>
        </div>
        <div class="card-sub mono" style="margin-top:3px">${esc(e.source_name)} (${esc(e.source_type)}) · group ${esc(e.independence_group)} · ${e.source_url ? esc(e.source_url) : "no URL"}</div>
        ${e.quote ? `<div class="quote">"${esc(e.quote)}"</div>` : ""}
      </div>`).join("")}</div>` : `<div class="empty">Run <b>Collect Evidence</b> to inspect source URLs, dates, excerpts, and attribution.</div>`;
  } else if (State.demoTab === "activity") {
    tabBody = bizList.length ? `<div class="list-rows">${bizList.filter((b) => b.state && b.state !== "discovered").slice(0, 30).map((b) => `
      <div class="list-row clickable" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
        <div class="between">
          <b>${esc(b.name)}</b>
          <div class="row" style="gap:6px">${pill(b.state)}<span class="num mute">P(live) ${b.p_live ?? "-"}</span><span class="tag ${b.has_fresh_activity ? "verified" : "missing"}">${b.has_fresh_activity ? "Fresh activity <=365d" : "No fresh activity"}</span></div>
        </div>
        <div class="card-sub" style="margin-top:4px">Groups (${b.n_independent}): ${(b.independent_groups || []).join(", ") || "none"} · ${esc(b.qualification_reason || "pending qualification")}</div>
      </div>`).join("")}</div>` : `<div class="empty">Run <b>Verify Business Activity</b> first.</div>`;
  } else if (State.demoTab === "contacts") {
    tabBody = csList.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Business</th><th>Channel</th><th>Value</th><th>Trust Level</th><th>Attribution</th></tr></thead>
      <tbody>${csList.map((c) => `<tr class="click" onclick="openBusinessDrawer('${esc(c.business_id)}','${esc(State.runId)}')">
        <td><b>${esc(c.business_name)}</b></td>
        <td><span class="pill s-drafted">${esc(c.channel)}</span></td>
        <td class="mono">${esc(c.channel === "person" ? `${c.name || ""} ${c.designation || ""}` : c.value)}</td>
        <td><span class="tag ${c.channel_verified || c.status === "verified" ? "verified" : c.status === "unverified_directory" ? "risk" : "estimated"}">${c.channel_verified || c.status === "verified" ? "verified" : c.status === "unverified_directory" ? "unverified" : "inferred"}</span></td>
        <td class="sec">${esc(c.confidence_reason || c.attribution_type || c.status)}</td>
      </tr>`).join("")}</tbody></table></div>` : `<div class="empty">Run <b>Verify Contacts</b> to classify channels.</div>`;
  } else if (State.demoTab === "qualify") {
    tabBody = bizList.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Rank</th><th>Business</th><th>Score &amp; Priority</th><th>Outcome</th><th>Qualification / Exclusion Reason</th></tr></thead>
      <tbody>${bizList.slice(0, 35).map((b) => `<tr class="click" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
        <td class="num"><b>${b.rank ?? "-"}</b></td>
        <td><b>${esc(b.name)}</b><div class="card-sub">${esc(b.website || "(no validated website)")}</div></td>
        <td><b class="num">${b.total ?? "-"}</b> ${b.priority ? pill(b.priority) : ""}</td>
        <td><span class="tag ${b.qualified ? "verified" : "missing"}">${b.qualified ? "Qualified" : "Held / Excluded"}</span></td>
        <td class="sec">${esc(b.qualification_reason || "Run Qualify Leads")}</td>
      </tr>`).join("")}</tbody></table></div>` : `<div class="empty">Run <b>Qualify Leads</b> to rank and explain qualification decisions.</div>`;
  } else if (State.demoTab === "outreach") {
    tabBody = msgs.length ? `
      <div class="banner info" style="margin-bottom:10px"><b>Draft-Only Safety:</b> ${msgs.length} outreach drafts prepared for qualified Delhi leads. <b>${msgs.filter((x) => x.sent_at).length} sent.</b></div>
      <div class="list-rows">${msgs.slice(0, 12).map((x) => `
        <div class="list-row clickable" onclick="State.outreach.bizId='${esc(x.business_id)}';State.outreach.msgId='${esc(x.id)}';go('outreach')">
          <div class="between"><b>${esc(x.business_name)} · ${esc(x.channel)}${x.kind === "followup" ? ` #${x.sequence}` : ""}</b>${pill(x.status)}</div>
          ${x.subject ? `<div class="sec" style="margin-top:3px"><b>Subject:</b> ${esc(x.subject)}</div>` : ""}
          <div class="card-sub" style="margin-top:3px">${esc((x.body || "").slice(0, 180))}...</div>
        </div>`).join("")}</div>` : `<div class="empty">Run <b>Generate Outreach Drafts</b> after qualification to preview drafts.</div>`;
  } else {
    const provs = d.provider_usage || [];
    tabBody = `
      ${provs.length ? `<div class="table-wrap" style="margin-bottom:12px"><table>
        <thead><tr><th>Provider</th><th>Operation</th><th>OK</th><th>Calls / Units</th><th>Error</th></tr></thead>
        <tbody>${provs.map((p) => `<tr><td><b>${esc(p.provider)}</b></td><td class="mono">${esc(p.op)}</td><td><span class="tag ${p.ok ? "verified" : "risk"}">${p.ok ? "ok" : "failed"}</span></td><td class="mono">${p.calls} / ${p.units}</td><td class="sec">${esc(p.error || "-")}</td></tr>`).join("")}</tbody>
      </table></div>` : ""}
      <div class="log-stream" id="demoLogBox">${State.evLog.slice(-60).map((e) => `<div class="log-row ${esc(e.level)}"><span class="log-ts">${esc(e.ts.slice(11, 19))}</span><span class="log-stg">[${esc(e.stage)}]</span><span>${esc(e.message)}</span></div>`).join("") || `<div class="mute">No stage events yet.</div>`}</div>`;
  }

  m.innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div class="between" style="margin-bottom:10px">
        <div>
          <div class="row" style="gap:8px">
            <span class="env-pill demo">DEMO · DELHI</span>
            <h2 style="margin:0;font-size:17px">${esc(r.city)}${r.locality ? ", " + esc(r.locality) : ""}</h2>
            <span class="mono mute" style="font-size:12px">${esc(r.id)}</span>
            ${pill(r.status)}
            ${d.active ? `<span class="spin"></span>` : ""}
          </div>
          <div class="card-sub" style="margin-top:4px">${esc(r.sub_industry)} · Target ${r.target} · ${doneCount}/${demoStages.length} stages complete (${pct}%)</div>
        </div>
        <div class="row" style="gap:8px">
          <button class="btn btn-primary btn-sm" onclick="openNewResearchModal()" ${d.active ? "disabled" : ""}>${ic("plus")} Start Delhi Demo Run</button>
          <button class="btn btn-sm" onclick="switchEnvironment('assessment')">Back to Assessment · Hyderabad</button>
          <button class="btn btn-sm btn-danger" onclick="confirmResetDemo()" ${d.active ? "disabled" : ""}>Reset Demo</button>
        </div>
      </div>
      ${r.error ? `<div class="banner err"><b>Stage Error:</b> ${esc(r.error)}</div>` : ""}
      ${c.degraded ? `<div class="banner warn"><b>Degraded Provider State:</b> ${esc(c.degraded_reason || "Provider quota exhausted.")} Remaining providers continued honestly without fabricated results.</div>` : ""}
      <div class="progress-bar" style="margin-bottom:12px"><div style="width:${pct}%"></div></div>

      <div class="stage-deck">
        ${STAGE_CARDS.map((sc) => {
          const cur = st[sc.id]?.status || (d.active && st[sc.id]?.status === "running" ? "running" : "pending");
          const dep = missingDep(sc.id);
          const blocked = Boolean(dep) || d.active;
          const cardCls = cur === "done" ? "is-done" : cur === "running" ? "is-running" : cur === "failed" ? "is-failed" : "";
          const reqTxt = d.active && cur === "running"
            ? "Running stage..."
            : dep ? `Requires: ${STAGE_CARDS.find((x) => x.id === dep)?.label || dep}`
            : cur === "done" ? `Done · ${sc.metric}`
            : `Ready · ${sc.metric}`;
          return `
            <div class="stage-card ${cardCls}">
              <div>
                <div class="stage-card-head">
                  <span class="stage-num">Stage ${sc.num}</span>
                  <span class="tag ${cur === "done" ? "verified" : cur === "running" ? "estimated" : cur === "failed" ? "risk" : "missing"}">${esc(cur)}</span>
                </div>
                <div style="font-weight:700;font-size:13.5px;margin:4px 0">${esc(sc.label)}</div>
                <div class="card-sub">${esc(sc.desc)}</div>
              </div>
              <div>
                <div class="stage-req" style="margin-bottom:6px">${esc(reqTxt)}</div>
                <div class="row" style="gap:6px">
                  <button class="btn btn-sm ${!blocked && cur !== "done" ? "btn-primary" : ""}" style="flex:1" onclick="runDemoStage('${sc.id}','${sc.tab}')" ${blocked ? "disabled" : ""}>
                    ${cur === "done" ? "Re-run" : sc.label}
                  </button>
                  <button class="btn btn-sm" onclick="State.demoTab='${sc.tab}';renderDemoWorkspace($('#main'),false)">View</button>
                </div>
              </div>
            </div>`;
        }).join("")}
        <div class="stage-card ${exportReady ? "is-done" : ""}">
          <div>
            <div class="stage-card-head">
              <span class="stage-num">Stage 8</span>
              <span class="tag ${exportReady ? "verified" : "missing"}">${exportReady ? "ready" : "blocked"}</span>
            </div>
            <div style="font-weight:700;font-size:13.5px;margin:4px 0">Export Delhi Leads</div>
            <div class="card-sub">Download 15-column CSV scoped strictly to Delhi Demo (${c.qualified} qualified rows).</div>
          </div>
          <div>
            <div class="stage-req" style="margin-bottom:6px">${exportReady ? `Ready · ${c.qualified} qualified Delhi rows` : "Requires: Qualify Leads"}</div>
            <div class="row" style="gap:6px">
              <a class="btn btn-sm ${exportReady ? "btn-primary" : ""}" style="flex:1;${exportReady ? "" : "pointer-events:none;opacity:0.4"}" href="/api/runs/${esc(State.runId)}/export.csv?env=demo">${ic("download")} Export Delhi Leads</a>
              <button class="btn btn-sm" onclick="go('reports')">Preview</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="channel-tabs">
        ${tabs.map(([id, lbl]) => `<button class="ch-tab ${State.demoTab === id ? "active" : ""}" onclick="State.demoTab='${id}';renderDemoWorkspace($('#main'),false)">${lbl}</button>`).join("")}
      </div>
      ${tabBody}
    </div>
  `;
  hydrateIcons();
  if (d.active) {
    clearInterval(State.timer);
    State.timer = setInterval(() => renderDemoWorkspace($("#main"), true), 1600);
  }
}

// ---------- 13. ABOUT / HOW IT WORKS (PHASE 3) ----------
async function renderAbout(m) {
  const STAGES_DOC = [
    ["1. Discovery", "OpenStreetMap Overpass/Nominatim, Serper Places, Google Places API", "Queries automotive repair categories across target city grid/localities; normalizes raw candidates into businesses + source_records.", "Discovered candidate rows with geo, phone, address, provider refs.", "Google Places HTTP 429 daily quota; Overpass server timeouts.", "Identity Resolution & Website Verification read source_records and phone/domain seeds."],
    ["2. Identity Resolution", "bdagent/store.py (pre + post enrichment)", "Prevents the same garage from ranking twice using strict match rules (shared phone + name/geo, shared validated domain, geo proximity); flags ambiguous pairs as needs_duplicate_review.", "Canonical company_id mappings, duplicate_branch links, review clusters.", "Over-aggressive merging is blocked when owners differ or shared domains are directories.", "Qualification excludes duplicate branches while preserving canonical slots."],
    ["3. Website Verification", "bdagent/pipeline.py + bdagent/normalize.py", "Checks candidate URLs against 40+ directory/aggregator domains, social profiles, and search mirrors; fetches HTML and checks brand, city, and phone alignment.", "Validated official first-party URLs vs rejected website_candidates with explicit reasons.", "Unreachable sites, JS SPAs blocking text, conflicting phones, redirect traps.", "Evidence Collection only treats validated domains as first_party_site."],
    ["4. Evidence Collection", "bdagent/fetcher.py + bdagent/extract.py + Gemini LLM", "Extracts rule-based workshop service categories, phone/email/WhatsApp, dated updates, and optional Gemini structured claims into append-only SQLite evidence.", "Immutable evidence rows tagged with independence_group, polarity, published_at, quote, lineage.", "SQLite evidence_no_update/delete triggers block silent mutation; brochure sites may lack dates.", "Activity Verification and Contact Validation compute purely over valid_evidence_for()."],
    ["5. Activity Verification", "bdagent/verify.py", "Evaluates independence groups (excluding directory-aggregate inflation), checks dated operational updates <= 365 days, and computes P(live) / P(closed).", "verified_active, likely_active, needs_review, likely_closed, or rejected with exact reason.", "Stale >365d activity, brand-comparison SEO guides, appointment calendar widgets.", "Qualification requires state == 'verified_active' and non-null fresh_activity."],
    ["6. Contact Validation", "bdagent/contacts.py", "Classifies channels into first_party verified, verified_listing (provider API), directory unverified, or inferred; filters out directory operator emails.", "Ranked contacts table with channel_verified flag and attribution_type.", "Directory-only scraped emails/phones are downgraded to unverified_directory.", "Qualification requires a non-directory usable channel; Scoring awards verified channels higher points."],
    ["7. Qualification Gate", "bdagent/pipeline.py (stage_qualify)", "Applies hard gates: canonical company, non-OEM/non-chain, verified_active, <=365d fresh activity, valid contact channel, credible workshop work, no contradiction.", "qualified (0/1) and explicit human-readable qualification_reason / exclusion reason.", "Zero padding: runs below target report exact shortfall honestly.", "Prioritisation & Export include only qualified ranked companies."],
    ["8. Prioritisation", "bdagent/scoring.py + bdagent/tags.py", "Scores Suitability (35%), Feasibility (25%), Contact Accessibility (20%), Confidence (20%) with High/Medium/Low priority and rule tags.", "Transparent component breakdowns and feature/risk tags per business.", "Weights are uncalibrated initial assumptions until outreach outcomes are labelled.", "Outreach Drafting selects qualified leads in rank order."],
    ["9. Outreach Drafting", "bdagent/outreach.py + bdagent/sender.py", "Generates grounded 5-touch outreach drafts (email + LinkedIn/WhatsApp) using only observed facts; never sends without explicit human approval & TEST_RECIPIENTS.", "Draft messages (status='drafted', sent_at=NULL) ready for review.", "Unapproved or non-allowlisted sends raise SendRefused (HTTP 403).", "Export embeds opening drafts into the 15-column assessment sheet."],
    ["10. Scoped Export", "bdagent/export.py + bdagent/sheets.py", "Exports 15-column CSV or Google Sheets via Desktop OAuth (user consent, no service-account key needed), verifying environment & city match.", "Environment-specific CSV or Google Sheet tab (e.g. Demo - Delhi vs Hyderabad).", "Missing OAuth consent falls back cleanly to CSV export.", "Final deliverable for evaluator/BD handoff."],
  ];

  m.innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div class="card-header">
        <div>
          <h2 class="card-title" style="font-size:17px">Human Archive · BD Research Agent</h2>
          <div class="card-sub">Evidence-backed B2B discovery, identity verification, qualification, and draft-only outreach</div>
        </div>
        <div class="row" style="gap:8px">
          <button class="btn btn-primary btn-sm" onclick="switchEnvironment('demo')">Open Delhi Demo</button>
          <button class="btn btn-sm" onclick="switchEnvironment('assessment')">Open Hyderabad Assessment</button>
        </div>
      </div>
      <div class="grid g-2">
        <div class="score-box">
          <span class="stage-num">What We Built</span>
          <p class="sec" style="margin:6px 0 0">An end-to-end BD research pipeline that discovers local businesses, rejects directories and duplicate listings, extracts dated operational proof into an append-only SQLite ledger, validates first-party contacts, enforces strict qualification gates without padding, and drafts personalized outreach.</p>
        </div>
        <div class="score-box">
          <span class="stage-num">Why It Solves a Real Problem</span>
          <p class="sec" style="margin:6px 0 0">Scraping business names from Maps or Justdial is trivial, but results in dead shops, duplicate branches, OEM franchises, and scraped directory contacts. Separating verified active prospects with real operational work from unverified listings requires strict attribution and independent corroboration.</p>
        </div>
      </div>
      <div class="banner info" style="margin-top:12px">
        <b>Strict Environment Isolation:</b> <code>ASSESSMENT · HYDERABAD</code> (locked research record) and <code>DEMO · DELHI</code> (interactive showcase) are separated across database <code>environment</code> &amp; <code>city</code> columns, API query guards, company deduplication scope, and CSV/Sheets exports.
      </div>
    </div>

    <div class="pipe-grid">
      ${STAGES_DOC.map(([title, prov, what, prod, fail, next]) => `
        <div class="pipe-card">
          <div class="between">
            <h3 class="card-title">${esc(title)}</h3>
            <span class="tag verified" style="max-width:55%;overflow:hidden;text-overflow:ellipsis">${esc(prov)}</span>
          </div>
          <div style="font-size:12px"><b class="sec">What it does:</b> <span class="sec">${esc(what)}</span></div>
          <div style="font-size:12px"><b class="sec">Produces:</b> <span class="sec">${esc(prod)}</span></div>
          <div style="font-size:12px"><b class="sec">Failure / edge modes:</b> <span class="sec">${esc(fail)}</span></div>
          <div style="font-size:12px"><b class="sec">Feeds next stage:</b> <span class="sec">${esc(next)}</span></div>
        </div>
      `).join("")}
    </div>
  `;
  hydrateIcons();
}

// Interactive Global Search & Keyboard Shortcut
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    $("#globalSearch")?.focus();
  }
  if (e.key === "Escape") closeOverlays();
});

const gs = $("#globalSearch");
gs.addEventListener("input", () => {
  const pop = $("#searchPop");
  const q = gs.value.trim().toLowerCase();
  if (!q || !State.bizCache.length) {
    pop.classList.remove("open");
    return;
  }
  const matches = State.bizCache.filter((b) => (b.name + " " + (b.area || b.city)).toLowerCase().includes(q)).slice(0, 6);
  if (!matches.length) {
    pop.innerHTML = `<div class="search-pop-item mute">No matching businesses</div>`;
  } else {
    pop.innerHTML = matches.map((b) => `
      <div class="search-pop-item between" onclick="openBusinessDrawer('${esc(b.business_id)}','${esc(State.runId)}')">
        <span><b>${esc(b.name)}</b> <span class="mute">${esc((b.area || b.city).split(",")[0])}</span></span>
        ${b.rank ? `<span class="mute num">#${b.rank}</span>` : ""}
      </div>`).join("");
  }
  pop.classList.add("open");
});

gs.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    $("#searchPop")?.classList.remove("open");
    State.bizFilters.q = e.target.value.trim();
    go("businesses");
  }
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-box")) $("#searchPop")?.classList.remove("open");
});

render();
