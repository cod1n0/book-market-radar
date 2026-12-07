"use strict";

const SESSION_KEY = "book_market_radar_pw_v1";
const DATA_URL = "./data/latest.enc.json";
const PAGE_SIZE = 50;
const PUB_STATS_PREVIEW = 20;

const GRANULARITY_LABELS = {
  daily: "일별",
  weekly: "주별",
  monthly: "월별",
};

const PREV_LABEL_PREFIX = {
  daily: "전일",
  weekly: "전주",
  monthly: "전월",
};

const METRIC_META = {
  avg_yes24_sales: { label: "평균 YES24 판매지수", unit: "", short: "평균 판매지수" },
  total_books: { label: "통합 수집 도서 수", unit: "권", short: "통합 도서 수" },
  overlap3_count: { label: "3사 교차 진입 권수", unit: "권", short: "3사 교차 권수" },
};

const MATRIX_RANK_METRICS = [
  { key: "rank", label: "3사 통합 순위" },
  { key: "kyobo_rank", label: "교보문고 순위" },
  { key: "yes24_rank", label: "YES24 순위" },
  { key: "aladin_rank", label: "알라딘 순위" },
];

const MATRIX_SALES_METRICS = [
  { key: "yes24_sales", label: "YES24 판매지수" },
  { key: "aladin_sales_point", label: "알라딘 세일즈포인트" },
];

const state = {
  root: null, // decrypted payload; the IT category, with the 종합 category under root.overall
  data: null, // the category currently shown (root or root.overall)
  category: "it",
  granularity: "daily",
  periodKey: null,
  rankingView: "standard",
  userPickedRankingView: false,
  matrixRankMetric: "rank",
  matrixSalesMetric: "yes24_sales",
  matrixWindow: "12",
  statsMetric: "avg_yes24_sales",
  showAllPublishers: false,
  activeTab: "unified",
  rawStore: "kyobo",
  search: "",
  publisher: "",
  overlap: "all",
  topic: "",
  sortKey: "rank",
  sortDir: "asc",
  page: 1,
};

// Chart palette, kept in sync with :root tokens in styles.css
const COLORS = {
  ink: "#231f20",
  muted: "#57585a",
  faint: "#a8a9ad",
  band: "#e6e7e9",
  paper: "#ffffff",
  leaf: "#8db33a",
  leafDeep: "#5f7f1f",
  rust: "#b0602c",
  slate: "#5b6f8c",
  blue: "#2f6db5",
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtNum(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return Number(val).toLocaleString("ko-KR");
}

function fmtPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return `${Number(val).toFixed(1)}%`;
}

function base64ToBytes(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes;
}

async function decryptEnvelope(envelope, password) {
  if (!window.crypto || !window.crypto.subtle) {
    throw new Error("Web Crypto API를 사용할 수 없는 환경입니다. HTTPS로 접속해 주세요.");
  }
  const enc = new TextEncoder();
  const salt = base64ToBytes(envelope.salt);
  const iv = base64ToBytes(envelope.iv);
  const ct = base64ToBytes(envelope.ct);
  const iterations = Number(envelope.iter || 200000);

  const keyMaterial = await window.crypto.subtle.importKey(
    "raw",
    enc.encode(password),
    "PBKDF2",
    false,
    ["deriveKey"]
  );

  const aesKey = await window.crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations, hash: "SHA-256" },
    keyMaterial,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );

  const plainBuffer = await window.crypto.subtle.decrypt(
    { name: "AES-GCM", iv },
    aesKey,
    ct
  );
  let bytes = plainBuffer;
  if (envelope.z === "gzip") {
    if (typeof DecompressionStream === "undefined") {
      throw new Error("이 브라우저는 압축 해제를 지원하지 않습니다. 최신 Chrome·Edge·Safari·Firefox로 접속해 주세요.");
    }
    const stream = new Blob([plainBuffer]).stream().pipeThrough(new DecompressionStream("gzip"));
    bytes = await new Response(stream).arrayBuffer();
  } else if (envelope.z) {
    throw new Error(`지원하지 않는 압축 형식입니다: ${envelope.z}`);
  }
  const decoded = new TextDecoder().decode(bytes);
  return JSON.parse(decoded);
}

/* Re-expand the compact transport shape written by build_dataset.compact_latest_payload */
function hydratePayload(payload) {
  if (!payload || !payload.compact || !payload.catalog || !payload.periods) return payload;
  const catalog = payload.catalog;
  const LIST_KEYS = ["rising", "rising_sales", "rising_rank", "new_entries"];
  Object.values(payload.periods).forEach((bucket) => {
    Object.values(bucket.items || {}).forEach((p) => {
      p.rankings = (p.rankings || []).map((r) => ({ ...(catalog[r.id] || {}), ...r }));
      const byId = new Map(p.rankings.map((r) => [r.id, r]));
      LIST_KEYS.forEach((key) => {
        if (!Array.isArray(p[key])) return;
        p[key] = p[key]
          .map((entry) => (typeof entry === "string" ? byId.get(entry) : { ...(catalog[entry.id] || {}), ...entry }))
          .filter(Boolean);
      });
    });
  });
  delete payload.catalog;
  delete payload.compact;
  return payload;
}

let cachedEnvelope = null;

async function fetchEncryptedBundle() {
  if (cachedEnvelope) return cachedEnvelope;
  const resp = await fetch(`${DATA_URL}?t=${Date.now()}`, { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`데이터 번들을 불러오지 못했습니다 (HTTP ${resp.status}).`);
  }
  cachedEnvelope = await resp.json();
  return cachedEnvelope;
}

function showGateError(message) {
  const el = $("gate-error");
  if (!message) {
    el.hidden = true;
    el.textContent = "";
  } else {
    el.hidden = false;
    el.textContent = message;
  }
}

function showView(name) {
  $("loading-view").hidden = name !== "loading";
  $("gate-view").hidden = name !== "gate";
  $("app-view").hidden = name !== "app";
}

function storageGet(key) {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function storageSet(key, value) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    /* storage unavailable (private mode etc.) — session simply won't persist */
  }
}

async function tryUnlock(password, { silentFail = false } = {}) {
  const btn = $("unlock-btn");
  btn.disabled = true;
  btn.textContent = "여는 중…";
  showGateError("");

  let payload;
  try {
    const envelope = await fetchEncryptedBundle();
    payload = await decryptEnvelope(envelope, password);
  } catch (err) {
    storageSet(SESSION_KEY, null);
    showView("gate");
    if (!silentFail) {
      const msg =
        err && err.name === "OperationError"
          ? "비밀번호가 맞지 않습니다. 다시 확인해 주세요."
          : err?.message || "데이터를 열지 못했습니다. 잠시 후 다시 시도해 주세요.";
      showGateError(msg);
      $("password-input").focus();
    }
    return false;
  } finally {
    btn.disabled = false;
    btn.textContent = "잠금 해제";
  }

  // Decryption succeeded: the password is right even if rendering fails below.
  const root = normalizePayload(hydratePayload(payload));
  if (root.overall) root.overall = normalizePayload(hydratePayload(root.overall));
  state.root = root;
  state.category = "it";
  state.data = root;
  storageSet(SESSION_KEY, password);
  $("password-input").value = "";
  showView("app");
  try {
    initDashboard();
    recordView({ replace: true });
  } catch (err) {
    console.error(err);
    const main = document.querySelector("#app-view .main");
    const box = document.createElement("div");
    box.className = "notice is-error";
    box.textContent = `화면을 그리는 중 오류가 났습니다: ${err?.message || err}. 새로 고침해 보세요.`;
    main.prepend(box);
  }
  return true;
}

function logout() {
  storageSet(SESSION_KEY, null);
  state.root = null;
  state.data = null;
  state.category = "it";
  cachedEnvelope = null;
  Object.assign(state, {
    activeTab: "unified",
    rankingView: "standard",
    userPickedRankingView: false,
    search: "",
    publisher: "",
    overlap: "all",
    topic: "",
    sortKey: "rank",
    sortDir: "asc",
    page: 1,
  });
  $("search-input").value = "";
  $("overlap-select").value = "all";
  showView("gate");
  showGateError("");
  $("password-input").focus();
}

/* Fallback normalization if a v1 payload is ever loaded */
function normalizePayload(payload) {
  if (payload && payload.periods && payload.periods.daily) {
    return payload;
  }
  const dateKst = payload.date_kst || "unknown";
  const rankings = (payload.unified || []).map((b) => ({
    ...b,
    rank: b.unified_rank,
    prev_rank: b.delta_rank !== null && b.delta_rank !== undefined ? b.unified_rank + b.delta_rank : null,
    days_in_period: 1,
    avg_rank: b.unified_rank,
    best_rank: b.unified_rank,
    score: b.composite_score,
    topics: b.tags || ["IT 일반"],
    links: { yes24: b.yes24_url, kyobo: b.kyobo_url, aladin: b.aladin_url },
  }));
  const byId = new Map(rankings.map((r) => [r.id, r]));
  const fallbackPeriod = {
    period: dateKst,
    label: dateKst,
    granularity: "daily",
    days_count: 1,
    start_date: dateKst,
    end_date: dateKst,
    has_prev: Boolean(payload.has_prev_day),
    prev_period: payload.prev_date_kst || null,
    prev_label: payload.prev_date_kst || null,
    kpi: {
      total_books: rankings.length,
      three_store_overlap: payload.kpi?.three_store_overlap || 0,
      two_plus_overlap: payload.kpi?.two_plus_overlap || 0,
      new_entries_count: payload.kpi?.new_entries_count || 0,
      recent_releases_count: payload.kpi?.recent_releases_count || 0,
      watched_count: payload.kpi?.watched_count || 0,
      avg_yes24_sales: null,
      top_highlight: payload.kpi?.top_highlight
        ? { ...payload.kpi.top_highlight, rank: payload.kpi.top_highlight.unified_rank }
        : null,
    },
    rankings,
    rising: (payload.rising_ids || []).map((id) => byId.get(id)).filter(Boolean),
    new_entries: (payload.new_entry_ids || []).map((id) => byId.get(id)).filter(Boolean),
    topic_stats: [],
    publisher_stats: [],
  };
  return {
    ...payload,
    periods: {
      daily: { order: [dateKst], latest: dateKst, items: { [dateKst]: fallbackPeriod } },
      weekly: { order: [dateKst], latest: dateKst, items: { [dateKst]: { ...fallbackPeriod, granularity: "weekly" } } },
      monthly: { order: [dateKst], latest: dateKst, items: { [dateKst]: { ...fallbackPeriod, granularity: "monthly" } } },
    },
    series: { daily: [], weekly: [], monthly: [] },
    book_trends: {},
  };
}

function getPeriodBucket(granularity = state.granularity) {
  return (state.data && state.data.periods && state.data.periods[granularity]) || { order: [], latest: null, items: {} };
}

function getActivePeriod() {
  const bucket = getPeriodBucket();
  const key = state.periodKey && bucket.items[state.periodKey] ? state.periodKey : bucket.latest;
  return (key && bucket.items[key]) || null;
}

function getBookTopics(book) {
  return book.topics || book.tags || [];
}

function getBookRank(book) {
  return book.rank !== undefined ? book.rank : book.unified_rank;
}

function getBookScore(book) {
  return book.score !== undefined ? book.score : book.composite_score;
}

function getBookLinks(book) {
  if (book.links) return book.links;
  return {
    yes24: book.yes24_url || null,
    kyobo: book.kyobo_url || null,
    aladin: book.aladin_url || null,
  };
}

// A week/month built from the stores' own weekly (Mon–Sun) or monthly lists rather than averaged days.
const STORE_LIST_TEXT = { store_weekly: "주간 베스트", store_monthly: "월간 베스트" };
function isStoreList(pObj) {
  return Boolean(pObj && STORE_LIST_TEXT[pObj.source]);
}

// Periods whose scores average several daily snapshots (shows "N/M일" entry counts).
function isAveragedPeriod(pObj) {
  return state.granularity !== "daily" && !isStoreList(pObj);
}

function periodSpanText(pObj) {
  if (!isStoreList(pObj)) return `${pObj.days_count}일 누적`;
  return `서점 ${STORE_LIST_TEXT[pObj.source]}${pObj.provisional ? " · 잠정" : ""}`;
}

function formatPeriodOptionLabel(granularity, pObj, isLatest) {
  if (granularity === "daily") {
    return isLatest ? `${pObj.label} (최신)` : pObj.label;
  }
  if (!isStoreList(pObj)) return `${pObj.label} (${pObj.days_count}일 누적)`;
  return `${pObj.label} · ${STORE_LIST_TEXT[pObj.source]}${pObj.provisional ? " (잠정)" : ""}`;
}

/* Dashboard Initialization */
function initDashboard() {
  renderCategoryChrome();
  state.granularity = "daily";
  state.periodKey = getPeriodBucket("daily").latest;
  state.page = 1;
  state.showAllPublishers = false;
  syncPeriodControls();
  refreshForActivePeriod();
}

// Header meta, store badges and footer for the category being shown.
function renderCategoryChrome() {
  syncCategoryControls();
  const d = state.data;
  $("meta-date").textContent = d.date_kst || "—";
  if (d.fetched_at) {
    // date_kst is the sales day the daily lists cover (the day before the run).
    const timePart = d.fetched_at.slice(11, 16);
    $("meta-fetched").textContent = `판매분 · ${d.fetched_at.slice(5, 10).replace("-", "/")} ${timePart} 수집`;
  }

  renderStoreBadges(d.status || {});

  const retentionDays = d.history_retention_days || 365;
  const wCount = (d.series?.weekly || []).length;
  const mCount = (d.series?.monthly || []).length;
  $("footer-history-info").textContent = `누적 일별 ${d.history_days_count || 1}일 (최대 ${retentionDays}일 보관) · 주별 ${wCount}주 · 월별 ${mCount}개월`;
}

/* Browser history: every view change made with the dashboard's own buttons and selects gets a
   history entry, so the back button walks back through them (category, 일별/주별/월별, period,
   tab, ranking view, filters, sort, page) instead of leaving the site. */
const VIEW_KEYS = [
  "category", "granularity", "periodKey", "rankingView", "userPickedRankingView",
  "matrixRankMetric", "matrixSalesMetric", "matrixWindow", "statsMetric", "showAllPublishers",
  "activeTab", "rawStore", "search", "publisher", "overlap", "topic", "sortKey", "sortDir", "page",
];

function viewSnapshot() {
  return Object.fromEntries(VIEW_KEYS.map((k) => [k, state[k]]));
}

function sameView(a, b) {
  return !!a && !!b && VIEW_KEYS.every((k) => a[k] === b[k]);
}

function recordView({ replace = false } = {}) {
  if (!state.data) return;
  const view = viewSnapshot();
  const cur = history.state || {};
  if (replace || !cur.view) {
    history.replaceState({ ...cur, view }, "");
  } else if (!sameView(cur.view, view)) {
    history.pushState({ view }, "");
  }
}

function applyView(view) {
  if (!state.root || !view) return;
  if (view.category !== state.category) {
    const data = categoryData(view.category);
    if (!data) return;
    state.category = view.category;
    state.data = data;
    renderCategoryChrome();
  }
  Object.assign(state, view);
  $("search-input").value = state.search;
  $("overlap-select").value = state.overlap;
  syncPeriodControls();
  refreshForActivePeriod();
}

function renderStoreBadges(status) {
  const labels = { yes24: "YES24", kyobo: "교보", aladin: "알라딘" };
  const html = ["kyobo", "yes24", "aladin"]
    .map((key) => {
      const st = status[key] || { ok: false, count: 0 };
      const cls = st.ok ? "store-badge" : "store-badge is-err";
      const text = st.ok ? `${labels[key]} ${st.count}` : `${labels[key]} 실패`;
      const title = st.error ? `오류: ${st.error}` : `${st.count}권 수집 완료`;
      return `<span class="${cls}" title="${escapeHtml(title)}"><span class="dot"></span>${escapeHtml(text)}</span>`;
    })
    .join("");
  $("store-badges").innerHTML = html;
}

function syncPeriodControls() {
  document.querySelectorAll(".period-seg-btn").forEach((btn) => {
    const active = btn.dataset.granularity === state.granularity;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const bucket = getPeriodBucket();
  const sel = $("period-select");
  const orderDesc = [...(bucket.order || [])].reverse();
  if (!state.periodKey || !bucket.items[state.periodKey]) {
    state.periodKey = bucket.latest || orderDesc[0] || null;
  }

  sel.innerHTML = orderDesc
    .map((key, idx) => {
      const pObj = bucket.items[key];
      const text = formatPeriodOptionLabel(state.granularity, pObj, idx === 0 && orderDesc.length > 1);
      return `<option value="${escapeHtml(key)}">${escapeHtml(text)}</option>`;
    })
    .join("");

  if (state.periodKey) {
    sel.value = state.periodKey;
  }

  const period = getActivePeriod();
  const badge = $("period-badge");
  badge.hidden = false;
  if (!period) {
    badge.textContent = "데이터 없음";
  } else if (state.granularity === "daily") {
    // The selected date already says which sales day it is; no comparison note.
    badge.textContent = "";
    badge.hidden = true;
  } else {
    badge.textContent = period.has_prev
      ? `${periodSpanText(period)} · ${PREV_LABEL_PREFIX[state.granularity]}(${period.prev_period}) 비교`
      : `${periodSpanText(period)} · 첫 ${GRANULARITY_LABELS[state.granularity]} 기준`;
  }
}

function refreshForActivePeriod() {
  const period = getActivePeriod();
  if (!period) return;

  // Reset days_in_period sort if returning to daily view
  if (!isAveragedPeriod(period) && state.sortKey === "days_in_period") {
    state.sortKey = "rank";
    state.sortDir = "asc";
  }

  renderKpis(period);
  populateFilters(period);
  renderActiveTab();
}

function renderKpis(period) {
  const kpi = period.kpi || {};
  const gran = state.granularity;
  const prevPrefix = PREV_LABEL_PREFIX[gran];

  $("kpi-total").textContent = `${fmtNum(kpi.total_books)}권`;
  $("kpi-total-sub").textContent =
    gran === "daily"
      ? `${period.label} · 3사 ${catText().top} 통합`
      : `${period.label} · ${periodSpanText(period)}`;

  $("kpi-overlap").textContent = `${fmtNum(kpi.three_store_overlap)}권`;
  $("kpi-overlap-sub").textContent = `2사 이상 교차 ${fmtNum(kpi.two_plus_overlap)}권`;

  const top = kpi.top_highlight;
  if (period.has_prev && top && top.delta_rank > 0) {
    $("kpi-top-label").textContent = `${prevPrefix} 대비 급상승 1위 (통합 100위 안)`;
    $("kpi-top-title").textContent = top.title;
    $("kpi-top-sub").textContent = `통합 ${top.rank}위 (▲${top.delta_rank}) · ${top.publisher}`;
  } else if (top) {
    $("kpi-top-label").textContent = `${GRANULARITY_LABELS[gran]} 통합 1위`;
    $("kpi-top-title").textContent = top.title;
    $("kpi-top-sub").textContent = `3사 통합 ${top.rank}위 · ${top.publisher}`;
  } else {
    $("kpi-top-label").textContent = "주목 도서";
    $("kpi-top-title").textContent = "—";
    $("kpi-top-sub").textContent = "데이터 없음";
  }

  if (period.has_prev) {
    $("kpi-new-label").textContent = `${prevPrefix} 대비 신규 진입`;
    $("kpi-new").textContent = `${fmtNum(kpi.new_entries_count)}권`;
    $("kpi-new-sub").textContent = `비교 기준 ${period.prev_period}`;
  } else {
    const nextHint =
      gran === "daily"
        ? "전일 비교는 2일 차부터 표시"
        : gran === "weekly"
        ? "전주 비교는 2주 차부터 표시"
        : "전월 비교는 2개월 차부터 표시";
    $("kpi-new-label").textContent = "최근 60일 신간";
    $("kpi-new").textContent = `${fmtNum(kpi.recent_releases_count)}권`;
    $("kpi-new-sub").textContent = nextHint;
  }

  $("kpi-watched").textContent = `${fmtNum(kpi.watched_count)}권`;
}

function populateFilters(period) {
  const pubStats = period.publisher_stats || [];
  const pubSelect = $("publisher-select");
  const validPubs = new Set(pubStats.map((p) => p.publisher));
  if (state.publisher && !validPubs.has(state.publisher)) {
    state.publisher = "";
  }
  pubSelect.innerHTML = `<option value="">전체 출판사</option>`;
  pubStats.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.publisher;
    opt.textContent = `${p.publisher} (${p.book_count})`;
    pubSelect.appendChild(opt);
  });
  pubSelect.value = state.publisher;

  const topicStats = period.topic_stats || [];
  const validTopics = new Set(topicStats.map((t) => t.topic));
  if (state.topic && !validTopics.has(state.topic)) {
    state.topic = "";
  }
  const pills = $("topic-pills");
  const allPill = `<button type="button" class="topic-pill ${state.topic === "" ? "is-active" : ""}" data-topic="">전체 주제</button>`;
  const topicBtns = topicStats
    .map(
      (t) =>
        `<button type="button" class="topic-pill ${state.topic === t.topic ? "is-active" : ""}" data-topic="${escapeHtml(t.topic)}">${escapeHtml(t.topic)} (${t.book_count})</button>`
    )
    .join("");
  pills.innerHTML = allPill + topicBtns;
}

/* Filtering & Sorting */
function filterBooks(books) {
  const q = state.search.trim().toLowerCase();
  return books.filter((b) => {
    if (state.publisher && b.publisher !== state.publisher) return false;
    if (state.overlap === "3" && b.store_count < 3) return false;
    if (state.overlap === "2" && b.store_count < 2) return false;
    if (state.topic && !getBookTopics(b).includes(state.topic)) return false;
    if (q) {
      const hay = `${b.title} ${b.subtitle || ""} ${b.author || ""} ${b.publisher || ""} ${b.isbn || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function sortBooks(books) {
  const key = state.sortKey;
  const dir = state.sortDir === "asc" ? 1 : -1;
  return [...books].sort((a, b) => {
    const va = a[key];
    const vb = b[key];
    const aNull = va === null || va === undefined;
    const bNull = vb === null || vb === undefined;
    if (aNull || bNull) return aNull === bNull ? 0 : aNull ? 1 : -1;
    if (typeof va === "string") {
      return va.localeCompare(vb, "ko") * dir;
    }
    return (va - vb) * dir;
  });
}

const CATEGORY_TEXT = {
  it: { noun: "IT 도서", top: "IT Top 300", limit: 300 },
  overall: { noun: "종합", top: "종합 Top 300", limit: 300 },
};

function catText() {
  return CATEGORY_TEXT[state.category] || CATEGORY_TEXT.it;
}

// Kyobo's IT list includes exam-prep books, which have their own category. In the IT
// category, scores use the rank among general books; show it next to the real rank.
function kyoboAdjNote(b) {
  if (state.category !== "it") return "";
  const adj = b.kyobo_rank_adj;
  return adj && b.kyobo_rank ? `수험서 제외 ${adj}위` : "";
}

// IT is the payload root; the all-subject 종합 list rides along under root.overall.
// (컴퓨터 수험서 is collected into the history but not sent to the dashboard.)
function categoryData(category) {
  if (!state.root) return null;
  return category === "it" ? state.root : state.root[category] || null;
}

function syncCategoryControls() {
  $("category-bar").hidden = !categoryData("overall");
  document.querySelectorAll(".category-seg-btn").forEach((btn) => {
    const active = btn.dataset.category === state.category;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  // IT topic tags say little about the all-subject list: hide the topic filter and tags.
  $("app-view").classList.toggle("is-overall", state.category === "overall");
}

function setCategory(category) {
  if (!state.root || category === state.category) return;
  const data = categoryData(category);
  if (!data) return;
  state.category = category;
  state.data = data;
  // Filters refer to the other category's publishers and topics, so start clean.
  Object.assign(state, { search: "", publisher: "", overlap: "all", topic: "", sortKey: "rank", sortDir: "asc", page: 1 });
  $("search-input").value = "";
  $("overlap-select").value = "all";
  initDashboard();
}

function renderDeltaBadge(delta, isNew) {
  if (isNew) return `<span class="delta-badge delta-new">NEW</span>`;
  if (delta === null || delta === undefined) return `<span class="delta-badge delta-flat">—</span>`;
  if (delta > 0) return `<span class="delta-badge delta-up">▲${delta}</span>`;
  if (delta < 0) return `<span class="delta-badge delta-down">▼${Math.abs(delta)}</span>`;
  return `<span class="delta-badge delta-flat">0</span>`;
}

function renderInlineDelta(delta, suffix = "") {
  if (delta === null || delta === undefined || delta === 0) return "";
  if (delta > 0) return `<span class="store-cell-delta is-up">▲${fmtNum(delta)}${suffix}</span>`;
  return `<span class="store-cell-delta is-down">▼${fmtNum(Math.abs(delta))}${suffix}</span>`;
}

function formatShortPeriodHeader(granularity, pObj) {
  if (!pObj) return { main: "—", sub: "" };
  if (granularity === "daily") {
    return { main: pObj.period.slice(5).replace("-", "/"), sub: pObj.period.slice(0, 4) };
  }
  if (granularity === "weekly") {
    const m = pObj.label.match(/\(([^)]+)\)/);
    return { main: pObj.period.replace(/^\d{4}-/, ""), sub: m ? m[1] : `${pObj.days_count}일` };
  }
  return { main: pObj.period, sub: `${pObj.days_count}일` };
}

function getVisibleMatrixPeriods(granularity = state.granularity, selectedKey = state.periodKey) {
  const bucket = getPeriodBucket(granularity);
  const allOrder = bucket.order || [];
  if (!allOrder.length) return [];
  if (state.matrixWindow === "all") return [...allOrder];
  const limit = Number(state.matrixWindow) || 12;
  if (allOrder.length <= limit) return [...allOrder];

  const selIdx = allOrder.indexOf(selectedKey);
  if (selIdx < 0 || selIdx >= allOrder.length - 1) {
    return allOrder.slice(-limit);
  }
  // Keep selected period visible, preferring historical context before it
  let end = Math.min(allOrder.length, Math.max(limit, selIdx + 2));
  let start = Math.max(0, end - limit);
  return allOrder.slice(start, end);
}

function buildMatrixLookup(granularity, periodKeys) {
  const bucket = getPeriodBucket(granularity);
  const lookup = new Map();
  periodKeys.forEach((pKey) => {
    const pObj = bucket.items[pKey];
    const map = new Map();
    if (pObj && Array.isArray(pObj.rankings)) {
      pObj.rankings.forEach((r) => map.set(r.id, r));
    }
    lookup.set(pKey, map);
  });
  return lookup;
}

function renderInlineSparkline(points, { invert = true, color = COLORS.ink, unit = "위" } = {}) {
  // points: [{ label, value: number|null, isActive: boolean }]
  const valid = points.filter((p) => p.value !== null && p.value !== undefined);
  if (!valid.length) {
    return `<span class="cell-empty">—</span>`;
  }

  const w = 78;
  const h = 24;
  const padX = 6;
  const padY = 4;
  const innerW = w - padX * 2;
  const innerH = h - padY * 2;

  const vals = valid.map((p) => p.value);
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);
  const span = Math.max(1, maxV - minV);

  const tooltip = points
    .map((p) => `${p.label}: ${p.value !== null && p.value !== undefined ? `${fmtNum(p.value)}${unit}` : "순위 외"}`)
    .join(" → ");

  if (valid.length === 1) {
    const cx = w / 2;
    const cy = h / 2;
    return `
      <svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${escapeHtml(tooltip)}">
        <line x1="${padX}" y1="${cy}" x2="${w - padX}" y2="${cy}" stroke="${COLORS.band}" stroke-dasharray="2,2" />
        <circle cx="${cx}" cy="${cy}" r="3" fill="${color}" />
        <title>${escapeHtml(tooltip)}</title>
      </svg>
    `;
  }

  const coords = [];
  const total = points.length;
  points.forEach((p, idx) => {
    if (p.value === null || p.value === undefined) return;
    const x = padX + (idx / Math.max(1, total - 1)) * innerW;
    let norm = (p.value - minV) / span;
    if (maxV === minV) norm = 0.5;
    const y = invert
      ? padY + norm * innerH
      : padY + (1 - norm) * innerH;
    coords.push({ x, y, isActive: p.isActive, label: p.label, value: p.value });
  });

  const polyline =
    coords.length >= 2
      ? `<polyline fill="none" stroke="${color}" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" points="${coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ")}" />`
      : "";
  const dots = coords
    .map((c) =>
      c.isActive
        ? `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.2" fill="${COLORS.leaf}" stroke="${color}" stroke-width="1.2" />`
        : `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="1.8" fill="${color}" opacity="0.65" />`
    )
    .join("");

  return `
    <svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${escapeHtml(tooltip)}">
      ${polyline}
      ${dots}
      <title>${escapeHtml(tooltip)}</title>
    </svg>
  `;
}

/* Tab 1: Unified Ranking & Period Matrix */
function syncRankingToolbar() {
  document.querySelectorAll(".view-seg-btn").forEach((btn) => {
    const active = btn.dataset.view === state.rankingView;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const isMatrix = state.rankingView !== "standard";
  $("matrix-controls").hidden = !isMatrix;
  $("standard-table-wrap").hidden = isMatrix;
  $("matrix-table-wrap").hidden = !isMatrix;

  if (isMatrix) {
    const sel = $("matrix-metric-select");
    const opts = state.rankingView === "rank-matrix" ? MATRIX_RANK_METRICS : MATRIX_SALES_METRICS;
    const curVal = state.rankingView === "rank-matrix" ? state.matrixRankMetric : state.matrixSalesMetric;
    sel.innerHTML = opts
      .map((o) => `<option value="${escapeHtml(o.key)}">${escapeHtml(o.label)}</option>`)
      .join("");
    sel.value = curVal;
    $("matrix-window-select").value = state.matrixWindow;
  }
}

function renderUnifiedTab() {
  const period = getActivePeriod();
  if (!period) return;
  syncRankingToolbar();

  if (state.rankingView === "standard") {
    renderStandardRankingTable(period);
  } else {
    renderMatrixRankingTable(period);
  }
}

function renderStandardRankingTable(period) {
  const isMultiDayMode = isAveragedPeriod(period);
  $("matrix-hint-banner").hidden = true;
  $("th-period-days").hidden = !isMultiDayMode;
  $("unified-section-title").textContent = `3사 통합 ${catText().noun} 베스트셀러 랭킹 · ${period.label}`;
  $("unified-section-desc").textContent = period.source === "store_weekly"
    ? `세 서점의 주간 베스트(${period.range_start}~${period.range_end}, 월~일)를 그대로 써서 일간과 같은 방식으로 통합점수를 계산합니다. 교보는 같은 기간의 주간 베스트를 뽑아 맞췄습니다. 이전 기간 순위 대조는 상단 '순위 변동표'에서 확인할 수 있습니다.`
    : period.source === "store_monthly"
    ? `세 서점의 월간 베스트(${period.range_start}~${period.range_end})로 일간과 같은 방식으로 통합점수를 계산합니다. YES24 월별 베스트는 당월이 계속 누적되므로 끝난 달만 쓰고, 월말 뒤 5일이 지나기 전에 받은 달은 '잠정'으로 표시한 뒤 그 뒤 확정 목록으로 다시 받습니다. 이전 기간 순위 대조는 상단 '순위 변동표'에서 확인할 수 있습니다.`
    : isMultiDayMode
    ? `${GRANULARITY_LABELS[state.granularity]} 평균 통합점수 기준 정렬(${period.days_count}일 누적 · 미진입일은 0점으로 평균 · 동점 시 진입일수 및 최대 판매지수 우선). 이전 기간 순위 대조는 상단 '순위 변동표'에서 확인할 수 있습니다.`
    : state.category === "overall"
    ? "각 서점 국내도서 종합 베스트 순위 점수(1~300위, 세 서점 같은 가중치)와 다중 서점 교차 진입 가산점을 합산해 100점 만점으로 산출합니다. 행을 클릭하면 상세 추이를 볼 수 있습니다."
    : "각 서점 순위 점수(1~300위, 알라딘은 판매 규모를 감안해 0.7 가중)와 다중 서점 교차 진입 가산점을 합산해 100점 만점으로 산출합니다. 교보 목록에 섞인 컴퓨터 수험서는 통합 순위에서 빼고, 교보 점수는 수험서를 제외한 순위로 계산합니다. 행을 클릭하면 상세 추이를 볼 수 있습니다.";

  const allRows = period.rankings || [];
  const filtered = sortBooks(filterBooks(allRows));
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  if (state.page > totalPages) state.page = 1;
  const start = (state.page - 1) * PAGE_SIZE;
  const pageRows = filtered.slice(start, start + PAGE_SIZE);

  const totalPeriodBooks = period.kpi?.total_books ?? allRows.length;
  $("unified-count").textContent =
    allRows.length < totalPeriodBooks
      ? `표시 ${fmtNum(filtered.length)}권 / 상위 ${fmtNum(allRows.length)}권 (기간 전체 ${fmtNum(totalPeriodBooks)}권)`
      : `표시 ${fmtNum(filtered.length)}권 / 전체 ${fmtNum(allRows.length)}권`;

  document.querySelectorAll("#unified-table thead th.sortable").forEach((th) => {
    th.classList.remove("sort-asc", "sort-desc");
    if (th.dataset.sort === state.sortKey) {
      th.classList.add(state.sortDir === "asc" ? "sort-asc" : "sort-desc");
    }
  });

  const colSpan = isMultiDayMode ? 9 : 8;
  const tbody = $("unified-tbody");
  if (!pageRows.length) {
    tbody.innerHTML = `<tr><td colspan="${colSpan}"><div class="empty-state"><strong>조건에 맞는 도서가 없습니다.</strong>검색어 또는 필터를 조정해 보세요.</div></td></tr>`;
    $("unified-pagination").innerHTML = "";
    return;
  }

  const visiblePeriods = getVisibleMatrixPeriods(state.granularity, period.period);
  const lookup = buildMatrixLookup(state.granularity, visiblePeriods);

  tbody.innerHTML = pageRows
    .map((b) => {
      const rank = getBookRank(b);
      const score = getBookScore(b);
      const rankCls = rank <= 10 ? "rank-num rank-top" : "rank-num";
      const rowCls = b.is_watched ? "clickable-row is-watched-row" : "clickable-row";
      const watchBadge = b.is_watched ? `<span class="mini-tag watch-tag">자사·관심</span>` : "";
      const tagsHtml = getBookTopics(b)
        .map((t) => `<span class="mini-tag">${escapeHtml(t)}</span>`)
        .join("");

      const periodDaysCell = isMultiDayMode
        ? `<td class="col-period-days"><span class="period-days-main">${b.days_in_period}/${period.days_count}일</span><span class="store-cell-sub">평균 ${b.avg_rank !== null && b.avg_rank !== undefined ? Number(b.avg_rank).toFixed(1) : "—"} · 최고 ${b.best_rank ? `${b.best_rank}위` : "—"}</span></td>`
        : "";

      const sparkPts = visiblePeriods.map((pk) => {
        const rec = lookup.get(pk)?.get(b.id);
        return {
          label: pk,
          value: rec ? getBookRank(rec) : null,
          isActive: pk === period.period,
        };
      });
      const sparkHtml = renderInlineSparkline(sparkPts, { invert: true, color: COLORS.ink, unit: "위" });

      const yCell = b.yes24_rank
        ? `<span class="store-cell-rank">${b.yes24_rank}위</span>${renderInlineDelta(b.yes24_delta)}<span class="store-cell-sub">${b.yes24_sales !== null && b.yes24_sales !== undefined ? fmtNum(b.yes24_sales) : "—"}${renderInlineDelta(b.yes24_sales_delta)}</span>`
        : `<span class="cell-empty">—</span>`;

      const kCell = b.kyobo_rank
        ? `<span class="store-cell-rank">${b.kyobo_rank}위</span>${renderInlineDelta(b.kyobo_delta)}${kyoboAdjNote(b) ? `<span class="store-cell-sub">${kyoboAdjNote(b)}</span>` : ""}<span class="store-cell-sub">${b.kyobo_rating ? `★ ${b.kyobo_rating}` : "—"}${b.kyobo_reviews ? ` (${fmtNum(b.kyobo_reviews)})` : ""}</span>`
        : `<span class="cell-empty">—</span>`;

      const aCell = b.aladin_rank
        ? `<span class="store-cell-rank">${b.aladin_rank}위</span>${renderInlineDelta(b.aladin_delta)}<span class="store-cell-sub">${b.aladin_sales_point !== null && b.aladin_sales_point !== undefined ? fmtNum(b.aladin_sales_point) : "—"}${renderInlineDelta(b.aladin_sales_delta)}</span>`
        : `<span class="cell-empty">—</span>`;

      return `
        <tr class="${rowCls}" data-book-id="${escapeHtml(b.id)}" tabindex="0">
          <td class="col-rank"><span class="${rankCls}">${rank}</span></td>
          <td class="col-delta">${renderDeltaBadge(b.delta_rank, b.is_new)}</td>
          ${periodDaysCell}
          <td class="col-book">
            <div class="book-title-line">
              <span class="book-title">${escapeHtml(b.title)}</span>
              ${watchBadge}
            </div>
            <div class="book-meta">${escapeHtml(b.author || "저자 미상")} · ${escapeHtml(b.publisher || "출판사 미상")}${b.pub_date ? ` · ${escapeHtml(b.pub_date)}` : ""}</div>
            <div class="book-tags">${tagsHtml}</div>
          </td>
          <td class="col-spark">${sparkHtml}</td>
          <td class="col-store">${kCell}</td>
          <td class="col-store">${yCell}</td>
          <td class="col-store">${aCell}</td>
          <td class="col-score">
            <div class="score-wrap">
              <span class="score-num">${Number(score).toFixed(1)}</span>
              <div class="score-bar-track"><div class="score-bar-fill" style="width:${Math.min(100, score)}%"></div></div>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  renderPagination(totalPages);
}

function renderMatrixRankingTable(period) {
  const gran = state.granularity;
  const granLabel = GRANULARITY_LABELS[gran];
  const isSales = state.rankingView === "sales-matrix";
  const metricKey = isSales ? state.matrixSalesMetric : state.matrixRankMetric;
  const metricLabel = (
    (isSales ? MATRIX_SALES_METRICS : MATRIX_RANK_METRICS).find((m) => m.key === metricKey) || { label: "" }
  ).label;

  $("unified-section-title").textContent = `${granLabel} ${isSales ? "판매지수" : "순위"} 변동표 · ${period.label} 기준 (${metricLabel})`;
  $("unified-section-desc").textContent = `선택한 기간(${period.label}) 1위 기준으로 정렬합니다. 표 상단의 다른 기간 열 헤더를 클릭하면 해당 기간 1위 기준으로 즉시 재정렬됩니다.`;

  const bucket = getPeriodBucket(gran);
  const visiblePeriods = getVisibleMatrixPeriods(gran, period.period);
  const lookup = buildMatrixLookup(gran, visiblePeriods);

  const hintEl = $("matrix-hint-banner");
  if (visiblePeriods.length <= 1) {
    hintEl.hidden = false;
    hintEl.innerHTML = `<strong>${escapeHtml(granLabel)} 1개 기간 누적 중 (${escapeHtml(period.label)})</strong> — 매일 06:43 KST 스냅샷이 쌓이면 이전 ${escapeHtml(granLabel)} 순위·판매지수 열과 추이 그래프가 자동으로 옆으로 펼쳐지며, 원하는 기간 열을 클릭해 해당 기간 1위 기준으로 정렬할 수 있습니다.`;
  } else {
    hintEl.hidden = true;
  }

  // Sort books strictly by the selected period's chosen metric (1위 -> N위)
  const baseRows = filterBooks(period.rankings || []);
  const sorted = [...baseRows].sort((a, b) => {
    if (isSales) {
      // In sales-matrix, default sort by selected period unified rank (1위 -> N위) so order matches rank-matrix
      const ra = getBookRank(a);
      const rb = getBookRank(b);
      if (ra !== rb) return ra - rb;
      return (b[metricKey] || 0) - (a[metricKey] || 0);
    }
    const va = a[metricKey];
    const vb = b[metricKey];
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    if (va !== vb) return va - vb;
    return getBookRank(a) - getBookRank(b);
  });

  const totalPages = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE));
  if (state.page > totalPages) state.page = 1;
  const start = (state.page - 1) * PAGE_SIZE;
  const pageRows = sorted.slice(start, start + PAGE_SIZE);

  const totalPeriodBooks = period.kpi?.total_books ?? (period.rankings || []).length;
  $("unified-count").textContent = `표시 ${fmtNum(sorted.length)}권 / 기간 전체 ${fmtNum(totalPeriodBooks)}권 · 비교 열 ${visiblePeriods.length}개`;

  const periodColsHtml = visiblePeriods
    .map((pKey) => {
      const pObj = bucket.items[pKey];
      const hdr = formatShortPeriodHeader(gran, pObj);
      const isSelected = pKey === period.period;
      return `
        <th class="matrix-period-th ${isSelected ? "is-selected-period" : ""}" data-select-period="${escapeHtml(pKey)}" title="클릭하여 '${escapeHtml(pObj?.label || pKey)}' 1위 기준으로 정렬">
          ${escapeHtml(hdr.main)}
          <span class="th-sub">${isSelected ? "★ 기준 정렬" : escapeHtml(hdr.sub)}</span>
        </th>
      `;
    })
    .join("");

  $("matrix-thead").innerHTML = `
    <tr>
      <th class="col-rank">순위</th>
      <th class="matrix-book-col">도서 · 출판사</th>
      <th class="col-delta">${isSales ? "증감" : "변동"}</th>
      <th class="matrix-topic-col">주제</th>
      <th class="col-spark">추이</th>
      ${periodColsHtml}
    </tr>
  `;

  const colSpan = 5 + visiblePeriods.length;
  const tbody = $("matrix-tbody");
  if (!pageRows.length) {
    tbody.innerHTML = `<tr><td colspan="${colSpan}"><div class="empty-state"><strong>조건에 맞는 도서가 없습니다.</strong>검색어 또는 필터를 조정해 보세요.</div></td></tr>`;
    $("unified-pagination").innerHTML = "";
    return;
  }

  tbody.innerHTML = pageRows
    .map((b, idx) => {
      const displayRank = isSales
        ? getBookRank(b)
        : b[metricKey] !== null && b[metricKey] !== undefined
        ? b[metricKey]
        : start + idx + 1;
      const rankCls = displayRank <= 10 ? "rank-num rank-top" : "rank-num";
      const rowCls = b.is_watched ? "clickable-row is-watched-row" : "clickable-row";
      const watchBadge = b.is_watched ? `<span class="mini-tag watch-tag">자사·관심</span>` : "";
      const primaryTopic = getBookTopics(b)[0] || "IT 일반";

      let deltaHtml = "";
      if (isSales) {
        const sDelta = metricKey === "yes24_sales" ? b.yes24_sales_delta : b.aladin_sales_delta;
        deltaHtml = sDelta !== null && sDelta !== undefined ? renderInlineDelta(sDelta) : `<span class="delta-badge delta-flat">—</span>`;
      } else {
        const rDelta =
          metricKey === "rank"
            ? b.delta_rank
            : metricKey === "yes24_rank"
            ? b.yes24_delta
            : metricKey === "kyobo_rank"
            ? b.kyobo_delta
            : b.aladin_delta;
        deltaHtml = renderDeltaBadge(rDelta, b.is_new);
      }

      const sparkPts = visiblePeriods.map((pk) => {
        const rec = lookup.get(pk)?.get(b.id);
        const val = rec ? rec[metricKey] : null;
        return {
          label: pk,
          value: val !== undefined ? val : null,
          isActive: pk === period.period,
        };
      });
      const sparkHtml = renderInlineSparkline(sparkPts, {
        invert: !isSales,
        color: isSales ? COLORS.leafDeep : COLORS.ink,
        unit: isSales ? "" : "위",
      });

      const cellsHtml = visiblePeriods
        .map((pk) => {
          const rec = lookup.get(pk)?.get(b.id);
          const val = rec ? rec[metricKey] : null;
          const isSelected = pk === period.period;
          const cls = [
            "matrix-cell",
            isSales ? "matrix-cell-sales" : "",
            isSelected ? "is-selected-period" : "",
          ]
            .filter(Boolean)
            .join(" ");

          if (val === null || val === undefined) {
            return `<td class="${cls}"><span class="matrix-cell-out">순위 외</span></td>`;
          }
          if (isSales) {
            return `<td class="${cls}">${fmtNum(val)}</td>`;
          }
          const numCls = val <= 10 ? "matrix-cell-top" : "";
          return `<td class="${cls}"><span class="${numCls}">${val}</span></td>`;
        })
        .join("");

      return `
        <tr class="${rowCls}" data-book-id="${escapeHtml(b.id)}" tabindex="0">
          <td class="col-rank"><span class="${rankCls}">${displayRank}</span></td>
          <td class="matrix-book-col">
            <div class="book-title-line">
              <span class="book-title">${escapeHtml(b.title)}</span>
              ${watchBadge}
            </div>
            <div class="book-meta">${escapeHtml(b.publisher || "출판사 미상")}${isAveragedPeriod(period) ? ` · ${b.days_in_period}/${period.days_count}일` : ""}</div>
          </td>
          <td class="col-delta">${deltaHtml}</td>
          <td class="matrix-topic-col"><span class="mini-tag">${escapeHtml(primaryTopic)}</span></td>
          <td class="col-spark">${sparkHtml}</td>
          ${cellsHtml}
        </tr>
      `;
    })
    .join("");

  renderPagination(totalPages);
  freezeMatrixColumns();
  scrollMatrixToSelected();
}

// Freeze panes: the header row sticks on vertical scroll (CSS), and every column up to 추이
// sticks on horizontal scroll. Column widths depend on content, so the left offsets are
// measured after rendering. Returns the frozen width.
const MATRIX_FROZEN_COLS = 5; // 순위, 도서, 변동, 주제, 추이
function freezeMatrixColumns() {
  const table = $("matrix-table");
  const headCells = [...table.querySelectorAll("thead tr:first-child th")].slice(0, MATRIX_FROZEN_COLS);
  table.querySelectorAll(".is-frozen").forEach((el) => {
    el.classList.remove("is-frozen", "is-frozen-last");
    el.style.left = "";
  });
  let left = 0;
  const lefts = headCells.map((th) => {
    const at = left;
    left += th.offsetWidth; // hidden (display:none) columns measure 0
    return at;
  });
  const lastVisible = headCells.reduce((last, th, i) => (th.offsetWidth ? i : last), -1);
  table.querySelectorAll("tr").forEach((tr) => {
    [...tr.children].slice(0, MATRIX_FROZEN_COLS).forEach((cell, i) => {
      if (cell.colSpan > 1) return;
      cell.classList.add("is-frozen");
      if (i === lastVisible) cell.classList.add("is-frozen-last");
      cell.style.left = `${lefts[i]}px`;
    });
  });
  return left;
}

function scrollMatrixToSelected() {
  const wrap = $("matrix-table-wrap");
  const th = wrap.querySelector("th.is-selected-period");
  if (!th) return;
  // columns up to 추이 are frozen on the left edge
  const stickyRight = [...wrap.querySelectorAll("thead th.is-frozen")].reduce((sum, el) => sum + el.offsetWidth, 0);
  const thLeft = th.offsetLeft;
  const thRight = thLeft + th.offsetWidth;
  if (thRight > wrap.scrollLeft + wrap.clientWidth) {
    wrap.scrollLeft = thRight - wrap.clientWidth + 24;
  } else if (thLeft < wrap.scrollLeft + stickyRight) {
    wrap.scrollLeft = Math.max(0, thLeft - stickyRight - 24);
  }
}

function renderPagination(totalPages) {
  const el = $("unified-pagination");
  if (totalPages <= 1) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `
    <button type="button" class="text-btn" id="prev-page-btn" ${state.page <= 1 ? "disabled" : ""}>이전</button>
    <span class="page-info">${state.page} / ${totalPages} 페이지</span>
    <button type="button" class="text-btn" id="next-page-btn" ${state.page >= totalPages ? "disabled" : ""}>다음</button>
  `;
  const goTo = (page) => {
    state.page = page;
    renderUnifiedTab();
    const top = $("panel-unified").getBoundingClientRect().top + window.scrollY - 12;
    window.scrollTo({ top, behavior: "smooth" });
  };
  $("prev-page-btn").onclick = () => goTo(Math.max(1, state.page - 1));
  $("next-page-btn").onclick = () => goTo(Math.min(totalPages, state.page + 1));
}

/* Tab 2: Movers & New Entries */
function renderMoversTab() {
  const period = getActivePeriod();
  if (!period) return;

  const gran = state.granularity;
  const prevPrefix = PREV_LABEL_PREFIX[gran];
  const allFiltered = filterBooks(period.rankings || []);
  const banner = $("day1-banner");

  if (!period.has_prev) {
    $("movers-new-block").hidden = true;
    const unitHint =
      gran === "daily"
        ? "전일 비교 데이터는 2일 차 수집부터 자동으로 누적됩니다."
        : gran === "weekly"
        ? "전주 비교 데이터는 2주 차 스냅샷이 누적되면 자동으로 표시됩니다."
        : "전월 비교 데이터는 다음 달 스냅샷이 누적되면 자동으로 표시됩니다.";
    banner.hidden = false;
    banner.innerHTML = `<strong>첫 ${GRANULARITY_LABELS[gran]} 기준 기간 (${escapeHtml(period.label)} · ${periodSpanText(period)})</strong> — ${unitHint} 현재 기간의 <strong>YES24 판매지수 상위 도서</strong>와 <strong>최근 60일 신간 베스트</strong>를 먼저 확인할 수 있습니다.`;

    $("movers-left-title").textContent = "YES24 판매지수 상위 TOP 30";
    $("movers-left-desc").textContent = `${period.label} 기준 시장 수요가 가장 높은 ${catText().noun}`;
    $("movers-left-thead").innerHTML = `<tr><th class="col-rank">순위</th><th>도서명 · 출판사</th><th class="num-col">YES24 판매지수</th><th>교보 / 알라딘</th></tr>`;

    const topSales = [...allFiltered]
      .filter((b) => b.yes24_sales !== null && b.yes24_sales !== undefined)
      .sort((a, b) => (b.yes24_sales || 0) - (a.yes24_sales || 0))
      .slice(0, 30);

    $("movers-left-tbody").innerHTML = topSales.length
      ? topSales
          .map(
            (b, i) => `
          <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
            <td class="col-rank"><strong>${i + 1}</strong></td>
            <td>
              <div class="book-title">${escapeHtml(b.title)}</div>
              <div class="book-meta">${escapeHtml(b.publisher)} · 통합 ${getBookRank(b)}위${isAveragedPeriod(period) ? ` · ${b.days_in_period}일 진입` : ""}</div>
            </td>
            <td class="num-col strong">${fmtNum(b.yes24_sales)}</td>
            <td class="book-meta">교보 ${b.kyobo_rank ? `${b.kyobo_rank}위${kyoboAdjNote(b) ? ` (${kyoboAdjNote(b)})` : ""}` : "—"} / 알라딘 ${b.aladin_rank ? `${b.aladin_rank}위` : "—"}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="cell-empty">표시할 도서가 없습니다.</td></tr>`;

    $("movers-right-title").textContent = "최근 60일 신간 베스트";
    $("movers-right-desc").textContent = `최근 출간되어 빠르게 3사 ${catText().noun} 순위권에 진입한 신간`;
    $("movers-right-thead").innerHTML = `<tr><th class="col-rank">통합</th><th>도서명 · 출판사</th><th>출간일</th><th>진입 서점</th></tr>`;
    const recents = allFiltered.filter((b) => b.is_recent_release).slice(0, 30);
    $("movers-right-tbody").innerHTML = recents.length
      ? recents
          .map(
            (b) => `
          <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
            <td class="col-rank"><strong>${getBookRank(b)}</strong></td>
            <td>
              <div class="book-title">${escapeHtml(b.title)}</div>
              <div class="book-meta">${escapeHtml(b.author)} · ${escapeHtml(b.publisher)}</div>
            </td>
            <td style="white-space:nowrap">${escapeHtml(b.pub_date || "—")}</td>
            <td class="book-meta">${b.store_count}개 서점</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="cell-empty">조건에 맞는 신간이 없습니다.</td></tr>`;
    return;
  }

  banner.hidden = true;
  const daysNote = (b) => (isAveragedPeriod(period) ? ` · ${b.days_in_period}/${period.days_count}일` : "");
  const LIMIT = 30;

  // 이전 아카이브처럼 rising_sales/rising_rank가 없는 기간은 rankings에서 직접 계산
  const salesSource =
    period.rising_sales ||
    (period.rankings || [])
      .filter((b) => !b.is_new && b.yes24_sales_delta > 0)
      .sort((a, b) => b.yes24_sales_delta - a.yes24_sales_delta || a.rank - b.rank);
  const rankSource =
    period.rising_rank ||
    (period.rankings || [])
      .filter((b) => !b.is_new && b.delta_rank > 0)
      .sort((a, b) => b.delta_rank - a.delta_rank || (b.yes24_sales_delta || 0) - (a.yes24_sales_delta || 0) || a.rank - b.rank);

  // 왼쪽: 판매지수 급상승
  $("movers-left-title").textContent = "판매지수 급상승";
  $("movers-left-desc").textContent = `${period.prev_label} 대비 YES24 판매지수 증가폭이 큰 순`;
  $("movers-left-thead").innerHTML = `<tr><th class="col-rank">#</th><th>도서명 · 출판사</th><th class="num-col">YES24 판매지수</th><th class="num-col">증감 (증가율)</th><th class="num-col">알라딘 SP 증감</th></tr>`;
  const salesList = filterBooks(salesSource).slice(0, LIMIT);
  $("movers-left-tbody").innerHTML = salesList.length
    ? salesList
        .map(
          (b, i) => `
        <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
          <td class="col-rank"><strong>${i + 1}</strong></td>
          <td>
            <div class="book-title">${escapeHtml(b.title)}</div>
            <div class="book-meta">${escapeHtml(b.publisher)} · 통합 ${getBookRank(b)}위${daysNote(b)}</div>
          </td>
          <td class="num-col">${fmtNum(b.yes24_sales)}</td>
          <td class="num-col">${renderInlineDelta(b.yes24_sales_delta)}${
            b.yes24_sales_delta_pct !== null && b.yes24_sales_delta_pct !== undefined
              ? `<span class="delta-pct">+${b.yes24_sales_delta_pct}%</span>`
              : ""
          }</td>
          <td class="num-col">${b.aladin_sales_delta ? renderInlineDelta(b.aladin_sales_delta) : "—"}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="cell-empty">${prevPrefix} 대비 판매지수가 오른 도서가 없습니다.</td></tr>`;

  // 오른쪽: 순위 급상승
  $("movers-right-title").textContent = "순위 급상승";
  $("movers-right-desc").textContent = `${period.prev_label} 대비 3사 통합 순위 상승폭이 큰 순`;
  $("movers-right-thead").innerHTML = `<tr><th class="col-rank">#</th><th class="col-delta">통합 변동</th><th>도서명 · 출판사</th><th class="num-col">이전 → 현재</th><th>교보 / YES24 / 알라딘</th></tr>`;
  const rankList = filterBooks(rankSource).slice(0, LIMIT);
  $("movers-right-tbody").innerHTML = rankList.length
    ? rankList
        .map(
          (b, i) => `
        <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
          <td class="col-rank"><strong>${i + 1}</strong></td>
          <td class="col-delta">${renderDeltaBadge(b.delta_rank, false)}</td>
          <td>
            <div class="book-title">${escapeHtml(b.title)}</div>
            <div class="book-meta">${escapeHtml(b.publisher)}${daysNote(b)}</div>
          </td>
          <td class="num-col" style="white-space:nowrap">${b.prev_rank ?? "—"} → <strong>${getBookRank(b)}</strong></td>
          <td class="book-meta" style="white-space:nowrap">${renderDeltaBadge(b.kyobo_delta, false)} ${renderDeltaBadge(b.yes24_delta, false)} ${renderDeltaBadge(b.aladin_delta, false)}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="cell-empty">${prevPrefix} 대비 순위가 오른 도서가 없습니다.</td></tr>`;

  // 아래: 신규 진입
  $("movers-new-block").hidden = false;
  $("movers-new-title").textContent = "신규 진입 도서 (NEW)";
  $("movers-new-desc").textContent = `${period.prev_label}에 없었다가 ${period.label}에 새로 진입한 도서`;
  $("movers-new-thead").innerHTML = `<tr><th class="col-rank">통합</th><th>도서명 · 출판사</th><th>교보 / YES24 / 알라딘</th></tr>`;

  const newList = filterBooks(period.new_entries || []);
  $("movers-new-tbody").innerHTML = newList.length
    ? newList
        .map(
          (b) => `
        <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
          <td class="col-rank"><strong>${getBookRank(b)}</strong></td>
          <td>
            <div class="book-title">${escapeHtml(b.title)}</div>
            <div class="book-meta">${escapeHtml(b.author)} · ${escapeHtml(b.publisher)}</div>
          </td>
          <td class="book-meta">${b.kyobo_rank || "—"} / ${b.yes24_rank || "—"} / ${b.aladin_rank || "—"}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="3" class="cell-empty">신규 진입 도서가 없습니다.</td></tr>`;
}

/* Tab 3: Period Statistics (Trend Chart · Topic Stats · Publisher Stats) */
function renderStatsTab() {
  const period = getActivePeriod();
  if (!period) return;

  const gran = state.granularity;
  const granLabel = GRANULARITY_LABELS[gran];
  const series = (state.data.series && state.data.series[gran]) || [];

  $("stats-trend-title").textContent = `${granLabel} 시장 추이 (${METRIC_META[state.statsMetric].label})`;
  $("stats-topic-title").textContent = `세부 주제별 시장 현황 · ${period.label}`;
  $("stats-pub-title").textContent = `출판사별 시장 점유율 · ${period.label}`;

  document.querySelectorAll(".metric-seg-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.metric === state.statsMetric);
  });

  renderPeriodTrendChart(series, period);
  renderTopicStatsTable(period.topic_stats || []);
  renderPublisherStatsTable(period.publisher_stats || []);
}

function renderPeriodTrendChart(series, activePeriod) {
  const box = $("stats-trend-chart");
  const summaryEl = $("stats-trend-summary");
  const metricKey = state.statsMetric;
  const meta = METRIC_META[metricKey];

  const activePoint =
    series.find((pt) => pt.period === activePeriod.period) ||
    series[series.length - 1] ||
    null;

  if (activePoint) {
    summaryEl.innerHTML = `
      <div class="stats-summary-item">
        <span class="stats-summary-label">선택 기간 평균 YES24 판매지수</span>
        <span class="stats-summary-val">${activePoint.avg_yes24_sales !== null && activePoint.avg_yes24_sales !== undefined ? fmtNum(activePoint.avg_yes24_sales) : "—"}</span>
      </div>
      <div class="stats-summary-item">
        <span class="stats-summary-label">최대 점수 점유 주제</span>
        <span class="stats-summary-val">${activePoint.top_topic ? `${escapeHtml(activePoint.top_topic)} (${fmtPct(activePoint.top_topic_share)})` : "—"}</span>
      </div>
      <div class="stats-summary-item">
        <span class="stats-summary-label">누적 ${GRANULARITY_LABELS[state.granularity]} 기간 수</span>
        <span class="stats-summary-val">${fmtNum(series.length)}개 기간 (선택: ${periodSpanText(activePoint)})</span>
      </div>
    `;
  } else {
    summaryEl.innerHTML = "";
  }

  if (!series.length) {
    box.innerHTML = `<div class="empty-state"><strong>추이 데이터가 아직 없습니다.</strong></div>`;
    return;
  }

  // Show up to the latest 30 points for readability
  const displaySeries = series.slice(-30);
  const values = displaySeries.map((pt) => Number(pt[metricKey] ?? 0));
  const maxVal = Math.max(1, ...values);
  const yMax = Math.ceil(maxVal * 1.15);

  const width = 920;
  const height = 220;
  const pad = { top: 24, right: 24, bottom: 38, left: 66 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;

  const yPos = (v) => pad.top + innerH - (v / yMax) * innerH;
  const ticks = [0, Math.round(yMax / 2), yMax];

  const gridSvg = ticks
    .map((tv) => {
      const y = yPos(tv).toFixed(1);
      return `
        <line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="${tv === 0 ? COLORS.ink : COLORS.band}" stroke-dasharray="${tv === 0 ? "" : "3,3"}" />
        <text x="${pad.left - 10}" y="${Number(y) + 4}" text-anchor="end" font-size="11" fill="${COLORS.muted}">${fmtNum(tv)}</text>
      `;
    })
    .join("");

  const count = displaySeries.length;
  const stepX = innerW / Math.max(1, count);
  const barW = count === 1 ? Math.min(84, innerW * 0.14) : Math.max(8, Math.min(42, stepX * 0.56));
  const selectableItems = getPeriodBucket().items || {};

  const barsSvg = [];
  const linePts = [];
  const xLabelsSvg = [];
  const labelStride = count <= 10 ? 1 : Math.ceil(count / 8);

  displaySeries.forEach((pt, idx) => {
    const val = Number(pt[metricKey] ?? 0);
    const cx = count === 1 ? pad.left + innerW / 2 : pad.left + stepX * idx + stepX / 2;
    const x = cx - barW / 2;
    const y = yPos(val);
    const h = Math.max(2, pad.top + innerH - y);
    const isActive = pt.period === activePeriod.period;
    const isSelectable = Boolean(selectableItems[pt.period]);
    const fill = isActive ? COLORS.leaf : COLORS.band;

    linePts.push({ x: cx, y, val, pt });

    const tooltip = `${pt.label} (${periodSpanText(pt)}) · ${meta.label}: ${fmtNum(val)}${meta.unit} · 대표주제: ${pt.top_topic || "—"}`;
    const dataAttr = isSelectable ? `data-select-period="${escapeHtml(pt.period)}" class="chart-bar-hit"` : "";

    barsSvg.push(`
      <g ${dataAttr}>
        <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${fill}">
          <title>${escapeHtml(tooltip)}</title>
        </rect>
        ${
          count <= 12 || isActive
            ? `<text x="${cx.toFixed(1)}" y="${Math.max(14, y - 6).toFixed(1)}" text-anchor="middle" font-size="11" font-weight="${isActive ? "700" : "500"}" fill="${isActive ? COLORS.ink : COLORS.muted}">${fmtNum(val)}${meta.unit}</text>`
            : ""
        }
      </g>
    `);

    if (idx % labelStride === 0 || idx === count - 1) {
      const shortLabel = state.granularity === "daily" ? pt.period.slice(5) : pt.period;
      xLabelsSvg.push(
        `<text x="${cx.toFixed(1)}" y="${height - 12}" text-anchor="middle" font-size="11" fill="${isActive ? COLORS.ink : COLORS.muted}" font-weight="${isActive ? "700" : "400"}">${escapeHtml(shortLabel)}</text>`
      );
    }
  });

  const trendLineSvg =
    linePts.length >= 2
      ? `<polyline fill="none" stroke="${COLORS.ink}" stroke-width="1.5" points="${linePts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" />` +
        linePts
          .map(
            (p) =>
              `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3" fill="${COLORS.ink}" stroke="${COLORS.paper}" stroke-width="1.5"><title>${escapeHtml(p.pt.label)}: ${fmtNum(p.val)}${meta.unit}</title></circle>`
          )
          .join("")
      : "";

  const singleNote =
    count === 1
      ? `<div class="stats-single-note">현재 <strong>${escapeHtml(displaySeries[0].label)}</strong> 1개 기간 데이터가 누적되어 있습니다. 매일 06:43 KST 스냅샷이 쌓이면 2개 기간 이상부터 자동으로 막대·추이선 비교 차트로 확장됩니다.</div>`
      : "";

  box.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="${escapeHtml(meta.label)} 기간별 추이 차트">
      ${gridSvg}
      ${barsSvg.join("")}
      ${trendLineSvg}
      ${xLabelsSvg.join("")}
    </svg>
    ${singleNote}
  `;
}

function renderShareBar(pct, alt = false) {
  const w = Math.max(0, Math.min(100, Number(pct || 0)));
  return `
    <div class="share-cell">
      <span class="share-pct">${fmtPct(pct)}</span>
      <div class="share-bar-track"><div class="share-bar-fill ${alt ? "share-bar-fill-alt" : ""}" style="width:${w}%"></div></div>
    </div>
  `;
}

function renderTopicStatsTable(topicStats) {
  $("stats-topic-count").textContent = `총 ${fmtNum(topicStats.length)}개 주제`;
  const tbody = $("topic-stats-tbody");
  if (!topicStats.length) {
    tbody.innerHTML = `<tr><td colspan="8"><div class="empty-state"><strong>주제별 통계 데이터가 없습니다.</strong></div></td></tr>`;
    return;
  }

  tbody.innerHTML = topicStats
    .map(
      (t) => `
      <tr class="clickable-row" data-filter-topic="${escapeHtml(t.topic)}" title="클릭하여 '${escapeHtml(t.topic)}' 도서 랭킹 보기">
        <td><strong>${escapeHtml(t.topic)}</strong></td>
        <td class="num-col">${fmtNum(t.book_count)}권</td>
        <td class="share-col">${renderShareBar(t.book_share_pct, false)}</td>
        <td class="num-col">${fmtNum(Number(t.total_score).toFixed(1))}</td>
        <td class="share-col">${renderShareBar(t.score_share_pct, true)}</td>
        <td><span class="book-title" style="font-size:13px">${escapeHtml(t.top_book || "—")}</span></td>
        <td class="book-meta" style="margin-top:0">${escapeHtml(t.top_publisher || "—")}</td>
        <td class="num-col strong">${t.max_yes24_sales !== null && t.max_yes24_sales !== undefined ? fmtNum(t.max_yes24_sales) : "—"}</td>
      </tr>`
    )
    .join("");
}

function renderPublisherStatsTable(pubStats) {
  $("stats-pub-count").textContent = `상위 ${fmtNum(pubStats.length)}개 출판사`;
  const tbody = $("publisher-stats-tbody");
  const moreWrap = $("publisher-stats-more");

  if (!pubStats.length) {
    tbody.innerHTML = `<tr><td colspan="7"><div class="empty-state"><strong>출판사별 통계 데이터가 없습니다.</strong></div></td></tr>`;
    moreWrap.innerHTML = "";
    return;
  }

  const visible = state.showAllPublishers ? pubStats : pubStats.slice(0, PUB_STATS_PREVIEW);
  tbody.innerHTML = visible
    .map(
      (p, i) => `
      <tr class="clickable-row" data-filter-publisher="${escapeHtml(p.publisher)}" title="클릭하여 '${escapeHtml(p.publisher)}' 도서 랭킹 보기">
        <td class="col-rank"><span class="${i < 5 ? "rank-num rank-top" : "rank-num"}">${i + 1}</span></td>
        <td><strong>${escapeHtml(p.publisher)}</strong></td>
        <td class="num-col">${fmtNum(p.book_count)}권</td>
        <td class="share-col">${renderShareBar(p.book_share_pct, false)}</td>
        <td class="num-col">${fmtNum(Number(p.total_score).toFixed(1))}</td>
        <td class="num-col">${fmtPct(p.score_share_pct)}</td>
        <td><span class="book-title" style="font-size:13px">${escapeHtml(p.top_book || "—")}</span></td>
      </tr>`
    )
    .join("");

  if (pubStats.length > PUB_STATS_PREVIEW) {
    moreWrap.innerHTML = `<button type="button" id="toggle-pub-more-btn" class="button">${
      state.showAllPublishers
        ? `상위 ${PUB_STATS_PREVIEW}개만 보기`
        : `출판사 전체 보기 (${pubStats.length}개)`
    }</button>`;
    $("toggle-pub-more-btn").onclick = () => {
      state.showAllPublishers = !state.showAllPublishers;
      renderPublisherStatsTable(pubStats);
    };
  } else {
    moreWrap.innerHTML = "";
  }
}

/* Tab 4: Raw Store Rankings */
function renderRawTab() {
  const d = state.data;
  const period = getActivePeriod();
  const noteEl = $("raw-period-note");
  const isLatestDaily = state.granularity === "daily" && period && period.period === d.date_kst;
  if (!isLatestDaily) {
    noteEl.hidden = false;
    noteEl.innerHTML = `<strong>최신 원본 기준 (${escapeHtml(d.date_kst)})</strong> — 서점별 원본 ${escapeHtml(catText().top)} 목록은 최신 판매일의 일간 베스트를 표시합니다. 기간별 통합 순위와 통계는 <strong>3사 통합 랭킹</strong> 및 <strong>기간별 통계</strong> 탭에서 확인하세요.`;
  } else {
    noteEl.hidden = true;
  }

  const store = state.rawStore;
  const list = (d.raw && d.raw[store]) || [];
  const q = state.search.trim().toLowerCase();
  const filtered = list.filter((b) => {
    if (state.publisher && b.publisher !== state.publisher) return false;
    if (q) {
      const hay = `${b.title} ${b.subtitle || ""} ${b.author || ""} ${b.publisher || ""} ${b.isbn || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  $("raw-count").textContent =
    `표시 ${fmtNum(filtered.length)}권 / 원본 ${fmtNum(list.length)}권` +
    (state.category === "it" && store === "kyobo" ? " · 교보 원본은 수험서 포함 (통합 순위에서는 제외)" : "");

  const metricHead =
    store === "yes24"
      ? "판매지수"
      : store === "kyobo"
      ? "평점 (리뷰)"
      : "세일즈포인트";

  $("raw-thead").innerHTML = `
    <tr>
      <th class="col-rank">순위</th>
      <th>도서명 · 저자</th>
      <th>출판사</th>
      <th>출간일</th>
      <th class="num-col">${metricHead}</th>
      <th class="col-link">링크</th>
    </tr>
  `;

  $("raw-tbody").innerHTML = filtered.length
    ? filtered
        .map((b) => {
          let metric = "—";
          if (store === "yes24") {
            metric = b.sales_index !== null && b.sales_index !== undefined ? fmtNum(b.sales_index) : "—";
          } else if (store === "kyobo") {
            metric = b.rating ? `★ ${b.rating}${b.review_count ? ` (${fmtNum(b.review_count)})` : ""}` : "—";
          } else {
            metric = b.sales_point !== null && b.sales_point !== undefined ? fmtNum(b.sales_point) : "—";
          }
          const link = b.url
            ? `<a class="ext-link is-small" href="${escapeHtml(b.url)}" target="_blank" rel="noopener noreferrer">보기 ↗</a>`
            : "—";
          return `
            <tr>
              <td class="col-rank"><span class="rank-num">${b.rank}</span></td>
              <td>
                <div class="book-title">${escapeHtml(b.title)}</div>
                <div class="book-meta">${escapeHtml(b.author || "—")}</div>
              </td>
              <td>${escapeHtml(b.publisher || "—")}</td>
              <td style="white-space:nowrap">${escapeHtml(b.pub_date || "—")}</td>
              <td class="num-col" style="font-weight:600">${metric}</td>
              <td class="col-link">${link}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="6"><div class="empty-state"><strong>수집된 데이터가 없거나 검색 결과가 없습니다.</strong></div></td></tr>`;
}

/* Tab 5: Watchlist */
function renderWatchlistTab() {
  const period = getActivePeriod();
  if (!period) return;
  const isMultiDay = isAveragedPeriod(period);

  $("watchlist-section-title").textContent = `자사·관심 도서 모니터링 · ${period.label}`;

  const cfg = state.data.watchlist_config || { publishers: [], titles: [], isbns: [] };
  const ruleChips = [];
  (cfg.publishers || []).forEach((p) => ruleChips.push(`<span class="rule-chip">출판사: ${escapeHtml(p)}</span>`));
  (cfg.titles || []).forEach((t) => {
    const kw = typeof t === "string" ? t : t.keyword;
    ruleChips.push(`<span class="rule-chip">도서명: ${escapeHtml(kw)}</span>`);
  });
  (cfg.isbns || []).forEach((isbn) => ruleChips.push(`<span class="rule-chip">ISBN: ${escapeHtml(isbn)}</span>`));
  $("watchlist-rules").innerHTML = ruleChips.length
    ? ruleChips.join("")
    : `<span class="meta-label">등록된 Watchlist 규칙이 없습니다.</span>`;

  const watched = (period.rankings || []).filter((b) => b.is_watched);
  const container = $("watchlist-content");

  if (!watched.length) {
    container.innerHTML = `
      <div class="empty-state">
        <strong>${escapeHtml(period.label)} 3사 ${escapeHtml(catText().top)} 내 매칭된 자사·관심 도서가 없습니다.</strong>
        설정한 출판사/도서가 ${escapeHtml(catText().noun)} 베스트셀러 ${catText().limit}위권에 진입하면 자동으로 이 탭에 고정 표시됩니다.
      </div>
    `;
    return;
  }

  container.innerHTML = `
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th class="col-rank">통합순위</th>
            <th class="col-delta">변동</th>
            ${isMultiDay ? `<th class="col-period-days">진입일수<span class="th-sub">평균 · 최고순위</span></th>` : ""}
            <th>도서 정보 · 매칭 사유</th>
            <th class="col-store">교보문고</th>
            <th class="col-store">YES24</th>
            <th class="col-store">알라딘</th>
            <th class="col-score">통합점수</th>
          </tr>
        </thead>
        <tbody>
          ${watched
            .map(
              (b) => `
            <tr class="clickable-row is-watched-row" data-book-id="${escapeHtml(b.id)}" tabindex="0">
              <td class="col-rank"><span class="rank-num rank-top">${getBookRank(b)}</span></td>
              <td class="col-delta">${renderDeltaBadge(b.delta_rank, b.is_new)}</td>
              ${
                isMultiDay
                  ? `<td class="col-period-days"><span class="period-days-main">${b.days_in_period}/${period.days_count}일</span><span class="store-cell-sub">평균 ${b.avg_rank !== null && b.avg_rank !== undefined ? Number(b.avg_rank).toFixed(1) : "—"} · 최고 ${b.best_rank ? `${b.best_rank}위` : "—"}</span></td>`
                  : ""
              }
              <td>
                <div class="book-title-line">
                  <span class="book-title">${escapeHtml(b.title)}</span>
                  <span class="mini-tag watch-tag">${escapeHtml(b.watch_reason || "관심 도서")}</span>
                </div>
                <div class="book-meta">${escapeHtml(b.author)} · ${escapeHtml(b.publisher)} · ${escapeHtml(b.pub_date || "")}</div>
              </td>
              <td class="col-store">${b.kyobo_rank ? `${b.kyobo_rank}위${kyoboAdjNote(b) ? `<span class="store-cell-sub">${kyoboAdjNote(b)}</span>` : ""}` : "—"}</td>
              <td class="col-store">${b.yes24_rank ? `${b.yes24_rank}위 (${fmtNum(b.yes24_sales)})` : "—"}</td>
              <td class="col-store">${b.aladin_rank ? `${b.aladin_rank}위 (${fmtNum(b.aladin_sales_point)})` : "—"}</td>
              <td class="col-score"><strong>${Number(getBookScore(b)).toFixed(1)}</strong></td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

function goToTab(tab) {
  state.activeTab = tab;
  renderActiveTab();
}

function renderActiveTab() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === state.activeTab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  $("panel-unified").hidden = state.activeTab !== "unified";
  $("panel-movers").hidden = state.activeTab !== "movers";
  $("panel-stats").hidden = state.activeTab !== "stats";
  $("panel-raw").hidden = state.activeTab !== "raw";
  $("panel-watchlist").hidden = state.activeTab !== "watchlist";

  $("filter-bar").hidden = state.activeTab === "watchlist" || state.activeTab === "stats";
  $("overlap-select").hidden = state.activeTab === "raw";
  $("topic-pills").hidden = state.activeTab === "raw";

  if (state.activeTab === "unified") renderUnifiedTab();
  else if (state.activeTab === "movers") renderMoversTab();
  else if (state.activeTab === "stats") renderStatsTab();
  else if (state.activeTab === "raw") renderRawTab();
  else if (state.activeTab === "watchlist") renderWatchlistTab();
}

/* Detail Modal & Minimal SVG Trend Chart */
function findBookForModal(bookId) {
  const period = getActivePeriod();
  if (period) {
    const found =
      (period.rankings || []).find((b) => b.id === bookId) ||
      (period.rising || []).find((b) => b.id === bookId) ||
      (period.rising_sales || []).find((b) => b.id === bookId) ||
      (period.rising_rank || []).find((b) => b.id === bookId) ||
      (period.new_entries || []).find((b) => b.id === bookId);
    if (found) return found;
  }
  return (state.data.unified || []).find((b) => b.id === bookId) || null;
}

function findBookTrend(bookId) {
  const todayBook = (state.data.unified || []).find((b) => b.id === bookId);
  if (todayBook && Array.isArray(todayBook.trend)) return todayBook.trend;
  if (state.data.book_trends && Array.isArray(state.data.book_trends[bookId])) {
    return state.data.book_trends[bookId];
  }
  return [];
}

function openBookModal(bookId) {
  const book = findBookForModal(bookId);
  if (!book) return;
  const period = getActivePeriod();

  const rank = getBookRank(book);
  const score = getBookScore(book);
  const badges = [];
  badges.push(`<span class="mini-tag is-strong">${escapeHtml(period ? period.label : "")} · 통합 ${rank}위 · ${Number(score).toFixed(1)}점</span>`);
  if (isAveragedPeriod(period) && book.days_in_period) {
    badges.push(`<span class="mini-tag">진입 ${book.days_in_period}/${period?.days_count || book.days_in_period}일 · 평균 ${book.avg_rank ?? "—"} · 최고 ${book.best_rank ? `${book.best_rank}위` : "—"}</span>`);
  }
  if (book.is_watched) {
    badges.push(`<span class="mini-tag watch-tag">${escapeHtml(book.watch_reason || "자사·관심 도서")}</span>`);
  }
  getBookTopics(book).forEach((t) => badges.push(`<span class="mini-tag">${escapeHtml(t)}</span>`));
  $("modal-badges").innerHTML = badges.join("");

  $("modal-title").textContent = book.title;
  $("modal-subtitle").textContent = book.subtitle || "";
  $("modal-subtitle").hidden = !book.subtitle;
  $("modal-meta").textContent = [
    book.author || "저자 미상",
    book.publisher || "출판사 미상",
    book.pub_date ? `출간 ${book.pub_date}` : null,
    book.isbn ? `ISBN ${book.isbn}` : null,
  ]
    .filter(Boolean)
    .join(" · ");

  $("modal-stores").innerHTML = `
    <div class="modal-store-box">
      <div class="modal-store-name">교보문고 (컴퓨터/IT)</div>
      <div class="modal-store-rank">${book.kyobo_rank ? `${book.kyobo_rank}위` : "순위권 외"} ${renderInlineDelta(book.kyobo_delta)}</div>
      ${kyoboAdjNote(book) ? `<div class="modal-store-extra">${kyoboAdjNote(book)} (통합 점수 기준)</div>` : ""}
      <div class="modal-store-extra">${book.kyobo_rating ? `평점 ★ ${book.kyobo_rating} (${fmtNum(book.kyobo_reviews)}건)` : "평점 정보 없음"}</div>
    </div>
    <div class="modal-store-box">
      <div class="modal-store-name">YES24 (IT모바일)</div>
      <div class="modal-store-rank">${book.yes24_rank ? `${book.yes24_rank}위` : "순위권 외"} ${renderInlineDelta(book.yes24_delta)}</div>
      <div class="modal-store-extra">판매지수 ${book.yes24_sales !== null && book.yes24_sales !== undefined ? fmtNum(book.yes24_sales) : "—"} ${renderInlineDelta(book.yes24_sales_delta)}</div>
    </div>
    <div class="modal-store-box">
      <div class="modal-store-name">알라딘 (컴퓨터/모바일)</div>
      <div class="modal-store-rank">${book.aladin_rank ? `${book.aladin_rank}위` : "순위권 외"} ${renderInlineDelta(book.aladin_delta)}</div>
      <div class="modal-store-extra">세일즈포인트 ${book.aladin_sales_point !== null && book.aladin_sales_point !== undefined ? fmtNum(book.aladin_sales_point) : "—"} ${renderInlineDelta(book.aladin_sales_delta)}</div>
    </div>
  `;

  renderBookTrends(book.id);

  const linksObj = getBookLinks(book);
  const links = [];
  if (linksObj.kyobo) links.push(`<a class="ext-link" href="${escapeHtml(linksObj.kyobo)}" target="_blank" rel="noopener noreferrer">교보문고 상품 페이지 ↗</a>`);
  if (linksObj.yes24) links.push(`<a class="ext-link" href="${escapeHtml(linksObj.yes24)}" target="_blank" rel="noopener noreferrer">YES24 상품 페이지 ↗</a>`);
  if (linksObj.aladin) links.push(`<a class="ext-link" href="${escapeHtml(linksObj.aladin)}" target="_blank" rel="noopener noreferrer">알라딘 상품 페이지 ↗</a>`);
  $("modal-links").innerHTML = links.join("");

  lastFocusBeforeModal = document.activeElement;
  $("detail-modal").hidden = false;
  document.body.style.overflow = "hidden";
  document.querySelector("#detail-modal .modal-sheet").scrollTop = 0;
  $("modal-close-btn").focus();
  if (!(history.state && history.state.modal)) {
    history.pushState({ view: viewSnapshot(), modal: true }, "");
  }
}

let lastFocusBeforeModal = null;

// Closing through the UI steps back over the modal's history entry, so the browser's back button
// and the close button leave the same history behind. popstate then hides the modal.
function closeBookModal() {
  if (history.state && history.state.modal) {
    history.back();
    return;
  }
  hideBookModal();
}

function hideBookModal() {
  $("chart-tip").hidden = true;
  if ($("detail-modal").hidden) return;
  $("detail-modal").hidden = true;
  document.body.style.overflow = "";
  if (lastFocusBeforeModal && document.contains(lastFocusBeforeModal)) {
    lastFocusBeforeModal.focus({ preventScroll: true });
  }
}

// Book detail trend in the unit being viewed: days (daily snapshots), or the stores' weekly /
// monthly lists. Returns the book's points, the period axis from its first record to the latest
// period (so out-of-list periods can be drawn), and how to label a period.
const TREND_UNIT = {
  daily: { title: "일자별", prev: "전일" },
  weekly: { title: "주별", prev: "전주" },
  monthly: { title: "월별", prev: "전월" },
};

function getBookTrendView(bookId, gran = state.granularity) {
  if (gran === "daily") {
    const points = findBookTrend(bookId);
    const axis = [];
    if (points.length) {
      const first = points[0].d;
      const days = new Set(points.map((pt) => pt.d));
      ((state.data.series && state.data.series.daily) || []).forEach((pt) => {
        if (pt.period && pt.period >= first) days.add(pt.period);
      });
      axis.push(...[...days].sort());
    }
    return { points, axis, label: (k) => k, short: (k) => k.slice(5).replace("-", "/") };
  }
  const src = (state.data.period_trends || {})[gran];
  const rows = (src && src.books && src.books[bookId]) || [];
  const keys = (src && src.keys) || [];
  const points = rows.map((r) => ({ d: keys[r[0]], ur: r[1], yr: r[2], kr: r[3], ka: r[4], ar: r[5], ys: r[6], ap: r[7] }));
  const axis = rows.length ? keys.slice(rows[0][0]) : [];
  const items = getPeriodBucket(gran).items || {};
  return {
    points,
    axis,
    label: (k) => (items[k] && items[k].label) || k,
    short: (k) => (gran === "weekly" ? k.replace(/^\d{4}-/, "") : k),
  };
}

// Transparent hover columns, one per period on the x axis, each carrying its tooltip lines.
// tipOf(i) returns the lines for period i, or null for a period with nothing to show.
const TIP_SEP = String.fromCharCode(10); // newline; the tooltip keeps line breaks (pre-line)

function chartHitColumns(count, xPos, top, height, tipOf) {
  const out = [];
  for (let i = 0; i < count; i += 1) {
    const lines = tipOf(i);
    if (!lines) continue;
    const left = i === 0 ? xPos(0) - 8 : (xPos(i - 1) + xPos(i)) / 2;
    const right = i === count - 1 ? xPos(i) + 8 : (xPos(i) + xPos(i + 1)) / 2;
    out.push(
      `<rect class="chart-hit" x="${left.toFixed(1)}" y="${top.toFixed(1)}" width="${Math.max(1, right - left).toFixed(1)}" height="${height.toFixed(1)}" data-tip="${escapeHtml(lines.join(TIP_SEP))}" />`
    );
  }
  return out.join("");
}

function showChartTip(e) {
  const hit = e.target instanceof Element ? e.target.closest(".chart-hit") : null;
  const tip = $("chart-tip");
  if (!hit) {
    tip.hidden = true;
    return;
  }
  tip.textContent = hit.dataset.tip;
  tip.hidden = false;
  const gap = 14;
  const { offsetWidth: w, offsetHeight: h } = tip;
  let left = e.clientX + gap;
  let top = e.clientY + gap;
  if (left + w > window.innerWidth - 8) left = e.clientX - gap - w;
  if (top + h > window.innerHeight - 8) top = e.clientY - gap - h;
  tip.style.left = `${Math.max(8, left)}px`;
  tip.style.top = `${Math.max(8, top)}px`;
}

function renderTrendChart(view) {
  const legend = $("chart-legend");
  const box = $("modal-chart");
  const { points: trend, axis: dates, label } = view;

  const series = [
    { key: "ur", label: "통합순위", color: COLORS.ink },
    { key: "kr", label: "교보", color: COLORS.leafDeep }, // store brand colors: Kyobo green,
    { key: "yr", label: "YES24", color: COLORS.blue }, // YES24 blue
    { key: "ar", label: "알라딘", color: COLORS.rust },
  ];

  legend.innerHTML = series
    .map(
      (s) =>
        `<span class="legend-item"><span class="legend-dot" style="background:${s.color}"></span>${s.label}</span>`
    )
    .join("");

  if (!trend.length) {
    box.innerHTML = `<p class="meta-label">누적 추이 데이터가 아직 없습니다.</p>`;
    return;
  }

  const byDate = new Map(trend.map((pt) => [pt.d, pt]));
  const width = 640;
  const height = 196;
  const pad = { top: 18, right: 20, bottom: 28, left: 52 };
  const innerW = width - pad.left - pad.right;
  const outGap = 16; // space between the lowest rank shown and the "순위 밖" floor
  const rankH = height - pad.top - pad.bottom - outGap;

  const allRanks = [];
  trend.forEach((pt) => {
    series.forEach((s) => {
      if (typeof pt[s.key] === "number") allRanks.push(pt[s.key]);
    });
  });

  const minRank = 1;
  const maxRank = Math.max(20, ...allRanks);
  const xPos = (i) => (dates.length === 1 ? pad.left + innerW / 2 : pad.left + (i / (dates.length - 1)) * innerW);
  const yPos = (rank) => pad.top + ((rank - minRank) / Math.max(1, maxRank - minRank)) * rankH;
  const yOut = pad.top + rankH + outGap;

  const yTicks = [minRank, Math.round((minRank + maxRank) / 2), maxRank];
  const gridSvg =
    yTicks
      .map((rk) => {
        const y = yPos(rk).toFixed(1);
        return `
        <line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="${COLORS.band}" stroke-dasharray="3,3" />
        <text x="${pad.left - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="11" fill="${COLORS.muted}">${rk}위</text>
      `;
      })
      .join("") +
    `<line x1="${pad.left}" y1="${yOut}" x2="${width - pad.right}" y2="${yOut}" stroke="${COLORS.faint}" />
     <text x="${pad.left - 8}" y="${yOut + 4}" text-anchor="end" font-size="11" fill="${COLORS.muted}">순위 밖</text>`;

  // A store's line runs over every period: ranked ones at their rank, the others on the floor.
  const pathsSvg = series
    .map((s) => {
      if (!trend.some((pt) => typeof pt[s.key] === "number")) return "";
      const pts = dates.map((d, i) => {
        const r = (byDate.get(d) || {})[s.key];
        const ranked = typeof r === "number";
        return { x: xPos(i), y: ranked ? yPos(r) : yOut, r: ranked ? r : null, d };
      });
      const line =
        pts.length > 1
          ? `<polyline fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" points="${pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" />`
          : "";
      const dots = pts
        .map((p) =>
          p.r !== null
            ? `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.5" fill="${s.color}" />`
            : `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="2.5" fill="${COLORS.paper}" stroke="${s.color}" />`
        )
        .join("");
      return line + dots;
    })
    .join("");

  const shown = series.filter((s) => trend.some((pt) => typeof pt[s.key] === "number"));
  const hitsSvg = chartHitColumns(dates.length, xPos, pad.top, yOut + 6 - pad.top, (i) => {
    const pt = byDate.get(dates[i]) || {};
    return [label(dates[i]), ...shown.map((s) => `${s.label} ${typeof pt[s.key] === "number" ? `${pt[s.key]}위` : "순위 밖"}`)];
  });

  const firstDate = label(dates[0]);
  const lastDate = label(dates[dates.length - 1]);
  const xLabels =
    dates.length === 1
      ? `<text x="${xPos(0)}" y="${height - 6}" text-anchor="middle" font-size="11" fill="${COLORS.muted}">${escapeHtml(firstDate)}</text>`
      : `<text x="${pad.left}" y="${height - 6}" text-anchor="start" font-size="11" fill="${COLORS.muted}">${escapeHtml(firstDate)}</text>
         <text x="${width - pad.right}" y="${height - 6}" text-anchor="end" font-size="11" fill="${COLORS.muted}">${escapeHtml(lastDate)}</text>`;

  box.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="순위 추이 차트">
      ${gridSvg}
      ${pathsSvg}
      ${xLabels}
      ${hitsSvg}
    </svg>
  `;
}

// Sales-index trend: YES24 판매지수 and Aladin 세일즈포인트 on their own scales (the two indexes
// are not comparable), on the same period axis as the rank chart. Periods without a value are
// skipped and the line joins the recorded values; after the last value the line just stops.
function renderSalesTrendChart(view, gran = state.granularity) {
  const box = $("modal-sales-chart");
  const { points: trend, axis, label, short } = view;
  const prevWord = TREND_UNIT[gran].prev;
  const panels = [
    { key: "ys", label: "YES24 판매지수", color: COLORS.blue },
    { key: "ap", label: "알라딘 세일즈포인트", color: COLORS.rust },
  ];
  const indexOf = new Map(axis.map((k, i) => [k, i]));

  const html = panels
    .map((panel) => {
      const pts = trend
        .filter((pt) => typeof pt[panel.key] === "number" && indexOf.has(pt.d))
        .map((pt) => ({ d: pt.d, n: indexOf.get(pt.d), v: pt[panel.key] }));
      if (!pts.length) {
        return `<div class="sales-panel"><div class="sales-panel-head"><span class="legend-item"><span class="legend-dot" style="background:${panel.color}"></span>${panel.label}</span><span class="meta-label">기록 없음</span></div></div>`;
      }
      const first = pts[0];
      const last = pts[pts.length - 1];
      const change = last.v - first.v;
      const changeTxt =
        pts.length > 1
          ? ` · ${escapeHtml(short(first.d))} 대비 <span class="${change >= 0 ? "is-up" : "is-down"}">${change >= 0 ? "▲" : "▼"}${fmtNum(Math.abs(change))}</span>`
          : "";

      const width = 640;
      const height = 120;
      const pad = { top: 12, right: 20, bottom: 22, left: 64 };
      const innerW = width - pad.left - pad.right;
      const innerH = height - pad.top - pad.bottom;
      const maxN = axis.length - 1;
      let minV = Math.min(...pts.map((p) => p.v));
      let maxV = Math.max(...pts.map((p) => p.v));
      if (minV === maxV) {
        minV = Math.max(0, minV - 1);
        maxV += 1;
      }
      const x = (n) => (maxN === 0 ? pad.left + innerW / 2 : pad.left + (n / maxN) * innerW);
      const y = (v) => pad.top + (1 - (v - minV) / (maxV - minV)) * innerH;

      const lines =
        pts.length > 1
          ? `<polyline fill="none" stroke="${panel.color}" stroke-width="2" stroke-linejoin="round" points="${pts.map((p) => `${x(p.n).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")}" />`
          : "";
      const dots = pts
        .map((p) => `<circle cx="${x(p.n).toFixed(1)}" cy="${y(p.v).toFixed(1)}" r="3" fill="${panel.color}" />`)
        .join("");
      const byN = new Map(pts.map((p, i) => [p.n, i]));
      const hits = chartHitColumns(axis.length, x, pad.top, innerH, (n) => {
        if (!byN.has(n)) return null;
        const i = byN.get(n);
        const p = pts[i];
        const prev = i > 0 ? pts[i - 1] : null;
        const lines = [label(p.d), `${panel.label} ${fmtNum(p.v)}`];
        if (prev) {
          const since = p.n - prev.n === 1 ? prevWord : `${short(prev.d)} 대비`;
          lines.push(`${since} ${p.v - prev.v >= 0 ? "+" : ""}${fmtNum(p.v - prev.v)}`);
        }
        return lines;
      });
      const grid = [maxV, minV]
        .map((v) => {
          const yy = y(v).toFixed(1);
          return `<line x1="${pad.left}" y1="${yy}" x2="${width - pad.right}" y2="${yy}" stroke="${COLORS.band}" stroke-dasharray="3,3" />
            <text x="${pad.left - 8}" y="${Number(yy) + 4}" text-anchor="end" font-size="11" fill="${COLORS.muted}">${fmtNum(v)}</text>`;
        })
        .join("");
      const xLabels =
        maxN === 0
          ? `<text x="${x(0)}" y="${height - 6}" text-anchor="middle" font-size="11" fill="${COLORS.muted}">${escapeHtml(label(axis[0]))}</text>`
          : `<text x="${pad.left}" y="${height - 6}" text-anchor="start" font-size="11" fill="${COLORS.muted}">${escapeHtml(label(axis[0]))}</text>
             <text x="${width - pad.right}" y="${height - 6}" text-anchor="end" font-size="11" fill="${COLORS.muted}">${escapeHtml(label(axis[maxN]))}</text>`;
      return `
        <div class="sales-panel">
          <div class="sales-panel-head">
            <span class="legend-item"><span class="legend-dot" style="background:${panel.color}"></span>${panel.label}</span>
            <span class="sales-panel-val">${fmtNum(last.v)} <span class="meta-label">(${escapeHtml(short(last.d))})</span>${changeTxt}</span>
          </div>
          <svg viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="${panel.label} 추이">${grid}${lines}${dots}${xLabels}${hits}</svg>
        </div>`;
    })
    .join("");
  box.innerHTML = html;
}

function renderBookTrends(bookId) {
  const gran = state.granularity;
  const unit = TREND_UNIT[gran];
  $("trend-chart-title").textContent = `${unit.title} 순위 추이`;
  $("sales-chart-title").textContent = `${unit.title} 판매지수 추이`;
  $("sales-chart-note").textContent =
    gran === "daily"
      ? "서점 일간 베스트 300위 안에 든 날만 기록되고, 빈 날은 앞뒤 기록을 이어 그립니다"
      : `그 ${gran === "weekly" ? "주" : "달"} 목록을 받은 시점의 판매지수입니다. 지난 기간을 소급해 받은 목록은 당시 값이 없어 비어 있습니다`;
  const view = getBookTrendView(bookId, gran);
  renderTrendChart(view);
  renderSalesTrendChart(view, gran);
}

/* Event Wiring */
function bindEvents() {
  document.querySelectorAll(".category-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setCategory(btn.dataset.category));
  });

  $("unlock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pw = $("password-input").value.trim();
    if (!pw) {
      showGateError("비밀번호를 입력해 주세요.");
      return;
    }
    await tryUnlock(pw);
  });

  $("toggle-pw-btn").addEventListener("click", () => {
    const inp = $("password-input");
    const isPw = inp.type === "password";
    inp.type = isPw ? "text" : "password";
    $("toggle-pw-btn").textContent = isPw ? "숨김" : "표시";
  });

  $("logout-btn").addEventListener("click", logout);

  // Period granularity segmented toggle
  document.querySelectorAll(".period-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextGran = btn.dataset.granularity;
      if (!nextGran || nextGran === state.granularity) return;
      state.granularity = nextGran;
      state.periodKey = getPeriodBucket(nextGran).latest;
      if (!state.userPickedRankingView) {
        state.rankingView = nextGran === "daily" ? "standard" : "rank-matrix";
      }
      state.page = 1;
      state.showAllPublishers = false;
      syncPeriodControls();
      refreshForActivePeriod();
    });
  });

  // Ranking view mode switcher (기본 랭킹 / 순위 변동표 / 판매지수 변동표)
  document.querySelectorAll(".view-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextView = btn.dataset.view;
      if (!nextView || nextView === state.rankingView) return;
      state.rankingView = nextView;
      state.userPickedRankingView = true;
      state.page = 1;
      renderUnifiedTab();
    });
  });

  // Matrix metric & window selectors
  $("matrix-metric-select").addEventListener("change", (e) => {
    if (state.rankingView === "rank-matrix") {
      state.matrixRankMetric = e.target.value;
    } else {
      state.matrixSalesMetric = e.target.value;
    }
    state.page = 1;
    renderUnifiedTab();
  });

  $("matrix-window-select").addEventListener("change", (e) => {
    state.matrixWindow = e.target.value;
    renderUnifiedTab();
  });

  // Clicking any period column header in the matrix switches active period & sorts 1위->N위 by that period
  $("matrix-thead").addEventListener("click", (e) => {
    const th = e.target.closest("th[data-select-period]");
    if (!th) return;
    const pKey = th.dataset.selectPeriod;
    if (!pKey || pKey === state.periodKey) return;
    if (getPeriodBucket().items[pKey]) {
      state.periodKey = pKey;
      state.page = 1;
      syncPeriodControls();
      refreshForActivePeriod();
    }
  });

  // Period dropdown picker
  $("period-select").addEventListener("change", (e) => {
    state.periodKey = e.target.value;
    state.page = 1;
    state.showAllPublishers = false;
    syncPeriodControls();
    refreshForActivePeriod();
  });

  // Trend chart metric switcher
  document.querySelectorAll(".metric-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.statsMetric = btn.dataset.metric;
      renderStatsTab();
    });
  });

  // Clicking a bar in the period trend chart switches to that period
  $("stats-trend-chart").addEventListener("click", (e) => {
    const hit = e.target.closest("[data-select-period]");
    if (!hit) return;
    const pKey = hit.dataset.selectPeriod;
    if (!pKey || pKey === state.periodKey) return;
    if (getPeriodBucket().items[pKey]) {
      state.periodKey = pKey;
      state.page = 1;
      syncPeriodControls();
      refreshForActivePeriod();
    }
  });

  // Clicking a topic or publisher row in stats jumps to filtered unified tab
  $("topic-stats-tbody").addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-filter-topic]");
    if (!row) return;
    state.topic = row.dataset.filterTopic || "";
    state.publisher = "";
    state.page = 1;
    populateFilters(getActivePeriod());
    goToTab("unified");
  });

  $("publisher-stats-tbody").addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-filter-publisher]");
    if (!row) return;
    state.publisher = row.dataset.filterPublisher || "";
    state.topic = "";
    state.page = 1;
    populateFilters(getActivePeriod());
    goToTab("unified");
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      goToTab(btn.dataset.tab);
    });
  });

  $("kpi-watch-card").addEventListener("click", () => {
    goToTab("watchlist");
  });
  $("kpi-watch-card").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      goToTab("watchlist");
    }
  });

  $("search-input").addEventListener("input", (e) => {
    state.search = e.target.value;
    state.page = 1;
    renderActiveTab();
  });

  $("publisher-select").addEventListener("change", (e) => {
    state.publisher = e.target.value;
    state.page = 1;
    renderActiveTab();
  });

  $("overlap-select").addEventListener("change", (e) => {
    state.overlap = e.target.value;
    state.page = 1;
    renderActiveTab();
  });

  $("topic-pills").addEventListener("click", (e) => {
    const btn = e.target.closest(".topic-pill");
    if (!btn) return;
    state.topic = btn.dataset.topic || "";
    state.page = 1;
    populateFilters(getActivePeriod());
    renderActiveTab();
  });

  $("reset-filters-btn").addEventListener("click", () => {
    state.search = "";
    state.publisher = "";
    state.overlap = "all";
    state.topic = "";
    state.page = 1;
    $("search-input").value = "";
    $("publisher-select").value = "";
    $("overlap-select").value = "all";
    populateFilters(getActivePeriod());
    renderActiveTab();
  });

  document.querySelectorAll("#unified-table thead th.sortable").forEach((th) => {
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      if (state.sortKey === key) {
        state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.sortKey = key;
        state.sortDir =
          key === "score" || key === "delta_rank" || key === "days_in_period" ? "desc" : "asc";
      }
      state.page = 1;
      renderUnifiedTab();
    });
  });

  document.querySelectorAll(".store-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.rawStore = btn.dataset.store;
      document.querySelectorAll(".store-seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderRawTab();
    });
  });

  // Row clicks -> open detail modal
  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-book-id]");
    if (!row || e.target.closest("a")) return;
    openBookModal(row.dataset.bookId);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const row = e.target.closest && e.target.closest("tr[data-book-id]");
    if (row) openBookModal(row.dataset.bookId);
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!$("matrix-table-wrap").hidden) {
        freezeMatrixColumns();
        scrollMatrixToSelected();
      }
    }, 150);
  });

  $("modal-close-btn").addEventListener("click", closeBookModal);
  $("detail-modal").addEventListener("click", (e) => {
    if (e.target === $("detail-modal")) closeBookModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("detail-modal").hidden) {
      closeBookModal();
    }
  });

  ["modal-chart", "modal-sales-chart"].forEach((id) => {
    $(id).addEventListener("pointermove", showChartTip);
    $(id).addEventListener("pointerdown", showChartTip);
    $(id).addEventListener("pointerleave", () => {
      $("chart-tip").hidden = true;
    });
  });
  $("detail-modal").addEventListener("scroll", () => ($("chart-tip").hidden = true), true);

  // Handlers run first; record the resulting view once they are done. Clicks inside the book
  // detail change nothing in the view, so they add no entry. The search box records on change
  // (Enter or leaving the box), not on every keystroke.
  const recordAfter = (e) => {
    if (e.target instanceof Element && e.target.closest("#detail-modal, #gate-view")) return;
    setTimeout(recordView, 0);
  };
  document.addEventListener("click", recordAfter);
  document.addEventListener("change", recordAfter);
  window.addEventListener("popstate", (e) => {
    const st = e.state || {};
    if (!st.modal) hideBookModal();
    if (st.view && !sameView(st.view, viewSnapshot())) applyView(st.view);
  });
}

async function bootstrap() {
  bindEvents();
  const savedPw = storageGet(SESSION_KEY);
  if (savedPw) {
    showView("loading");
    await tryUnlock(savedPw, { silentFail: true });
  } else {
    showView("gate");
    $("password-input").focus();
  }
}

document.addEventListener("DOMContentLoaded", bootstrap);
