"use strict";

const SESSION_KEY = "book_market_radar_pw_v1";
const DATA_URL = "./data/latest.enc.json";
const PAGE_SIZE = 50;

const state = {
  data: null,
  activeTab: "unified",
  rawStore: "yes24",
  search: "",
  publisher: "",
  overlap: "all",
  topic: "",
  sortKey: "unified_rank",
  sortDir: "asc",
  page: 1,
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
  const decoded = new TextDecoder().decode(plainBuffer);
  return JSON.parse(decoded);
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

async function tryUnlock(password, { silentFail = false } = {}) {
  const btn = $("unlock-btn");
  btn.disabled = true;
  btn.textContent = "복호화 중...";
  showGateError("");

  try {
    const envelope = await fetchEncryptedBundle();
    const payload = await decryptEnvelope(envelope, password);
    state.data = payload;
    sessionStorage.setItem(SESSION_KEY, password);
    $("password-input").value = "";
    $("gate-view").hidden = true;
    $("app-view").hidden = false;
    initDashboard();
    return true;
  } catch (err) {
    sessionStorage.removeItem(SESSION_KEY);
    if (!silentFail) {
      const msg =
        err && err.name === "OperationError"
          ? "비밀번호가 일치하지 않습니다. 다시 확인해 주세요."
          : err?.message || "복호화에 실패했습니다. 비밀번호를 확인해 주세요.";
      showGateError(msg);
    }
    return false;
  } finally {
    btn.disabled = false;
    btn.textContent = "잠금 해제";
  }
}

function logout() {
  sessionStorage.removeItem(SESSION_KEY);
  state.data = null;
  cachedEnvelope = null;
  $("app-view").hidden = true;
  $("gate-view").hidden = false;
  showGateError("");
  $("password-input").focus();
}

/* Dashboard Initialization */
function initDashboard() {
  const d = state.data;
  $("meta-date").textContent = d.date_kst || "—";
  if (d.fetched_at) {
    const timePart = d.fetched_at.slice(11, 16);
    $("meta-fetched").textContent = `${timePart} 수집`;
  }

  renderStoreBadges(d.status || {});
  renderKpis(d);
  populateFilters(d);
  $("footer-history-info").textContent = `누적 히스토리 ${d.history_days_count || 1}일 (최대 90일 보관)`;

  renderActiveTab();
}

function renderStoreBadges(status) {
  const labels = { yes24: "YES24", kyobo: "교보", aladin: "알라딘" };
  const html = ["yes24", "kyobo", "aladin"]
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

function renderKpis(d) {
  const kpi = d.kpi || {};
  $("kpi-total").textContent = `${fmtNum(kpi.total_unique_books)}권`;
  $("kpi-total-sub").textContent = "3사 IT Top 200 중복 통합";

  $("kpi-overlap").textContent = `${fmtNum(kpi.three_store_overlap)}권`;
  $("kpi-overlap-sub").textContent = `2사 이상 교차 ${fmtNum(kpi.two_plus_overlap)}권`;

  const top = kpi.top_highlight;
  if (d.has_prev_day && top && top.delta_rank > 0) {
    $("kpi-top-label").textContent = "오늘의 급상승 1위";
    $("kpi-top-title").textContent = top.title;
    $("kpi-top-sub").textContent = `통합 ${top.unified_rank}위 (▲${top.delta_rank}) · ${top.publisher}`;
  } else if (top) {
    $("kpi-top-label").textContent = "오늘의 통합 1위";
    $("kpi-top-title").textContent = top.title;
    $("kpi-top-sub").textContent = `3사 통합 1위 · ${top.publisher}`;
  } else {
    $("kpi-top-title").textContent = "—";
    $("kpi-top-sub").textContent = "데이터 없음";
  }

  if (d.has_prev_day) {
    $("kpi-new-label").textContent = "전일 대비 신규 진입";
    $("kpi-new").textContent = `${fmtNum(kpi.new_entries_count)}권`;
    $("kpi-new-sub").textContent = `비교 기준일 ${d.prev_date_kst}`;
  } else {
    $("kpi-new-label").textContent = "최근 60일 신간";
    $("kpi-new").textContent = `${fmtNum(kpi.recent_releases_count)}권`;
    $("kpi-new-sub").textContent = "전일 비교는 2일 차부터 표시";
  }

  $("kpi-watched").textContent = `${fmtNum(kpi.watched_count)}권`;
}

function populateFilters(d) {
  const pubSelect = $("publisher-select");
  const currentPub = state.publisher;
  pubSelect.innerHTML = `<option value="">전체 출판사</option>`;
  (d.publishers || []).forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.name;
    opt.textContent = `${p.name} (${p.count})`;
    pubSelect.appendChild(opt);
  });
  pubSelect.value = currentPub;

  const pills = $("topic-pills");
  const allPill = `<button type="button" class="topic-pill ${state.topic === "" ? "is-active" : ""}" data-topic="">전체 주제</button>`;
  const topicBtns = (d.topics || [])
    .map(
      (t) =>
        `<button type="button" class="topic-pill ${state.topic === t.name ? "is-active" : ""}" data-topic="${escapeHtml(t.name)}">${escapeHtml(t.name)} (${t.count})</button>`
    )
    .join("");
  pills.innerHTML = allPill + topicBtns;
}

/* Filtering & Sorting */
function filterUnifiedBooks(books) {
  const q = state.search.trim().toLowerCase();
  return books.filter((b) => {
    if (state.publisher && b.publisher !== state.publisher) return false;
    if (state.overlap === "3" && b.store_count < 3) return false;
    if (state.overlap === "2" && b.store_count < 2) return false;
    if (state.topic && !(b.tags || []).includes(state.topic)) return false;
    if (q) {
      const hay = `${b.title} ${b.subtitle || ""} ${b.author || ""} ${b.publisher || ""} ${b.isbn || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function sortUnifiedBooks(books) {
  const key = state.sortKey;
  const dir = state.sortDir === "asc" ? 1 : -1;
  return [...books].sort((a, b) => {
    const va = a[key];
    const vb = b[key];
    if (va === null || va === undefined) return 1;
    if (vb === null || vb === undefined) return -1;
    if (typeof va === "string") {
      return va.localeCompare(vb, "ko") * dir;
    }
    return (va - vb) * dir;
  });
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
  if (delta > 0) return `<span class="store-cell-delta" style="color:var(--up)">▲${fmtNum(delta)}${suffix}</span>`;
  return `<span class="store-cell-delta" style="color:var(--down)">▼${fmtNum(Math.abs(delta))}${suffix}</span>`;
}

/* Tab 1: Unified */
function renderUnifiedTab() {
  const filtered = sortUnifiedBooks(filterUnifiedBooks(state.data.unified || []));
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  if (state.page > totalPages) state.page = 1;
  const start = (state.page - 1) * PAGE_SIZE;
  const pageRows = filtered.slice(start, start + PAGE_SIZE);

  $("unified-count").textContent = `표시 ${fmtNum(filtered.length)}권 / 전체 ${fmtNum((state.data.unified || []).length)}권`;

  // Update header sort indicators
  document.querySelectorAll("#unified-table thead th.sortable").forEach((th) => {
    th.classList.remove("sort-asc", "sort-desc");
    if (th.dataset.sort === state.sortKey) {
      th.classList.add(state.sortDir === "asc" ? "sort-asc" : "sort-desc");
    }
  });

  const tbody = $("unified-tbody");
  if (!pageRows.length) {
    tbody.innerHTML = `<tr><td colspan="7"><div class="empty-state"><strong>조건에 맞는 도서가 없습니다.</strong>검색어 또는 필터를 조정해 보세요.</div></td></tr>`;
    $("unified-pagination").innerHTML = "";
    return;
  }

  tbody.innerHTML = pageRows
    .map((b) => {
      const rankCls = b.unified_rank <= 10 ? "rank-num rank-top" : "rank-num";
      const rowCls = b.is_watched ? "clickable-row is-watched-row" : "clickable-row";
      const watchBadge = b.is_watched
        ? `<span class="mini-tag watch-tag">자사·관심</span>`
        : "";
      const tagsHtml = (b.tags || [])
        .map((t) => `<span class="mini-tag">${escapeHtml(t)}</span>`)
        .join("");

      const yCell = b.yes24_rank
        ? `<span class="store-cell-rank">${b.yes24_rank}위</span>${renderInlineDelta(b.yes24_delta)}<span class="store-cell-sub">${b.yes24_sales !== null ? fmtNum(b.yes24_sales) : "—"}${renderInlineDelta(b.yes24_sales_delta)}</span>`
        : `<span class="cell-empty">—</span>`;

      const kCell = b.kyobo_rank
        ? `<span class="store-cell-rank">${b.kyobo_rank}위</span>${renderInlineDelta(b.kyobo_delta)}<span class="store-cell-sub">${b.kyobo_rating ? `★ ${b.kyobo_rating}` : "—"}${b.kyobo_reviews ? ` (${fmtNum(b.kyobo_reviews)})` : ""}</span>`
        : `<span class="cell-empty">—</span>`;

      const aCell = b.aladin_rank
        ? `<span class="store-cell-rank">${b.aladin_rank}위</span>${renderInlineDelta(b.aladin_delta)}<span class="store-cell-sub">${b.aladin_sales_point !== null ? fmtNum(b.aladin_sales_point) : "—"}${renderInlineDelta(b.aladin_sales_delta)}</span>`
        : `<span class="cell-empty">—</span>`;

      return `
        <tr class="${rowCls}" data-book-id="${escapeHtml(b.id)}">
          <td class="col-rank"><span class="${rankCls}">${b.unified_rank}</span></td>
          <td class="col-delta">${renderDeltaBadge(b.delta_rank, b.is_new)}</td>
          <td class="col-book">
            <div class="book-title-line">
              <span class="book-title">${escapeHtml(b.title)}</span>
              ${watchBadge}
            </div>
            <div class="book-meta">${escapeHtml(b.author || "저자 미상")} · ${escapeHtml(b.publisher || "출판사 미상")}${b.pub_date ? ` · ${escapeHtml(b.pub_date)}` : ""}</div>
            <div class="book-tags">${tagsHtml}</div>
          </td>
          <td class="col-store">${yCell}</td>
          <td class="col-store">${kCell}</td>
          <td class="col-store">${aCell}</td>
          <td class="col-score">
            <div class="score-wrap">
              <span class="score-num">${Number(b.composite_score).toFixed(1)}</span>
              <div class="score-bar-track"><div class="score-bar-fill" style="width:${Math.min(100, b.composite_score)}%"></div></div>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  renderPagination(totalPages);
}

function renderPagination(totalPages) {
  const el = $("unified-pagination");
  if (totalPages <= 1) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `
    <button type="button" class="outline-btn" id="prev-page-btn" ${state.page <= 1 ? "disabled" : ""}>이전</button>
    <span class="page-info">${state.page} / ${totalPages} 페이지</span>
    <button type="button" class="outline-btn" id="next-page-btn" ${state.page >= totalPages ? "disabled" : ""}>다음</button>
  `;
  $("prev-page-btn").onclick = () => {
    state.page = Math.max(1, state.page - 1);
    renderUnifiedTab();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  $("next-page-btn").onclick = () => {
    state.page = Math.min(totalPages, state.page + 1);
    renderUnifiedTab();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
}

/* Tab 2: Movers & New Entries */
function renderMoversTab() {
  const d = state.data;
  const allFiltered = filterUnifiedBooks(d.unified || []);
  const byId = new Map(allFiltered.map((b) => [b.id, b]));
  const banner = $("day1-banner");

  if (!d.has_prev_day) {
    banner.hidden = false;
    banner.innerHTML = `<strong>1일 차 기준 스냅샷 (${escapeHtml(d.date_kst)})</strong> — 전일 비교 데이터는 내일 오전 07:00 KST 수집부터 자동으로 누적됩니다. 오늘은 <strong>YES24 판매지수 상위 도서</strong>와 <strong>최근 60일 신간 베스트</strong>를 먼저 확인할 수 있습니다.`;

    // Left: Top YES24 sales index
    $("movers-left-title").textContent = "YES24 판매지수 상위 TOP 30";
    $("movers-left-desc").textContent = "판매지수 기준 현재 시장 수요가 가장 높은 IT 도서";
    $("movers-left-thead").innerHTML = `<tr><th class="col-rank">순위</th><th>도서명 · 출판사</th><th style="text-align:right">YES24 판매지수</th><th>교보/알라딘</th></tr>`;
    const topSales = [...allFiltered]
      .filter((b) => b.yes24_sales !== null)
      .sort((a, b) => (b.yes24_sales || 0) - (a.yes24_sales || 0))
      .slice(0, 30);

    $("movers-left-tbody").innerHTML = topSales.length
      ? topSales
          .map(
            (b, i) => `
          <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}">
            <td class="col-rank"><strong>${i + 1}</strong></td>
            <td>
              <div class="book-title">${escapeHtml(b.title)}</div>
              <div class="book-meta">${escapeHtml(b.publisher)} · 통합 ${b.unified_rank}위</div>
            </td>
            <td style="text-align:right;font-weight:700;color:var(--navy)">${fmtNum(b.yes24_sales)}</td>
            <td class="book-meta">교보 ${b.kyobo_rank ? `${b.kyobo_rank}위` : "—"} / 알라딘 ${b.aladin_rank ? `${b.aladin_rank}위` : "—"}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="cell-empty">표시할 도서가 없습니다.</td></tr>`;

    // Right: Recent releases within 60 days
    $("movers-right-title").textContent = "최근 60일 신간 베스트";
    $("movers-right-desc").textContent = "최근 출간되어 빠르게 3사 IT 순위권에 진입한 신간";
    $("movers-right-thead").innerHTML = `<tr><th class="col-rank">통합</th><th>도서명 · 출판사</th><th>출간일</th><th>진입 서점</th></tr>`;
    const recents = allFiltered.filter((b) => b.is_recent_release).slice(0, 30);
    $("movers-right-tbody").innerHTML = recents.length
      ? recents
          .map(
            (b) => `
          <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}">
            <td class="col-rank"><strong>${b.unified_rank}</strong></td>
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
  $("movers-left-title").textContent = "전일 대비 급상승 도서";
  $("movers-left-desc").textContent = `${d.prev_date_kst} 대비 통합 순위 또는 판매지수가 크게 오른 도서`;
  $("movers-left-thead").innerHTML = `<tr><th class="col-rank">통합</th><th class="col-delta">변동</th><th>도서명 · 출판사</th><th style="text-align:right">판매지수 증감</th></tr>`;

  const risingList = (d.rising_ids || []).map((id) => byId.get(id)).filter(Boolean);
  $("movers-left-tbody").innerHTML = risingList.length
    ? risingList
        .map(
          (b) => `
        <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}">
          <td class="col-rank"><strong>${b.unified_rank}</strong></td>
          <td class="col-delta">${renderDeltaBadge(b.delta_rank, false)}</td>
          <td>
            <div class="book-title">${escapeHtml(b.title)}</div>
            <div class="book-meta">${escapeHtml(b.publisher)}</div>
          </td>
          <td style="text-align:right">${b.yes24_sales_delta !== null ? renderInlineDelta(b.yes24_sales_delta) : "—"}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="4" class="cell-empty">전일 대비 급상승 도서가 없습니다.</td></tr>`;

  $("movers-right-title").textContent = "신규 진입 도서 (NEW)";
  $("movers-right-desc").textContent = `${d.prev_date_kst}에 없었다가 오늘 새로 진입한 도서`;
  $("movers-right-thead").innerHTML = `<tr><th class="col-rank">통합</th><th>도서명 · 출판사</th><th>YES24 / 교보 / 알라딘</th></tr>`;

  const newList = (d.new_entry_ids || []).map((id) => byId.get(id)).filter(Boolean);
  $("movers-right-tbody").innerHTML = newList.length
    ? newList
        .map(
          (b) => `
        <tr class="clickable-row" data-book-id="${escapeHtml(b.id)}">
          <td class="col-rank"><strong>${b.unified_rank}</strong></td>
          <td>
            <div class="book-title">${escapeHtml(b.title)}</div>
            <div class="book-meta">${escapeHtml(b.author)} · ${escapeHtml(b.publisher)}</div>
          </td>
          <td class="book-meta">${b.yes24_rank || "—"} / ${b.kyobo_rank || "—"} / ${b.aladin_rank || "—"}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="3" class="cell-empty">신규 진입 도서가 없습니다.</td></tr>`;
}

/* Tab 3: Raw Store Rankings */
function renderRawTab() {
  const store = state.rawStore;
  const list = (state.data.raw && state.data.raw[store]) || [];
  const q = state.search.trim().toLowerCase();
  const filtered = list.filter((b) => {
    if (state.publisher && b.publisher !== state.publisher) return false;
    if (q) {
      const hay = `${b.title} ${b.subtitle || ""} ${b.author || ""} ${b.publisher || ""} ${b.isbn || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  $("raw-count").textContent = `표시 ${fmtNum(filtered.length)}권 / 원본 ${fmtNum(list.length)}권`;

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
      <th style="text-align:right">${metricHead}</th>
      <th style="width:76px;text-align:center">링크</th>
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
            ? `<a class="ext-link" style="padding:4px 8px;font-size:11.5px" href="${escapeHtml(b.url)}" target="_blank" rel="noopener noreferrer">보기 ↗</a>`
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
              <td style="text-align:right;font-weight:600">${metric}</td>
              <td style="text-align:center">${link}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="6"><div class="empty-state"><strong>수집된 데이터가 없거나 검색 결과가 없습니다.</strong></div></td></tr>`;
}

/* Tab 4: Watchlist */
function renderWatchlistTab() {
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

  const watched = (state.data.unified || []).filter((b) => b.is_watched);
  const container = $("watchlist-content");

  if (!watched.length) {
    container.innerHTML = `
      <div class="empty-state">
        <strong>오늘(${escapeHtml(state.data.date_kst)}) 3사 IT Top 200 내 매칭된 자사·관심 도서가 없습니다.</strong>
        설정한 출판사/도서가 IT 베스트셀러 200위권에 진입하면 자동으로 이 탭에 고정 표시됩니다.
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
            <th>도서 정보 · 매칭 사유</th>
            <th class="col-store">YES24</th>
            <th class="col-store">교보문고</th>
            <th class="col-store">알라딘</th>
            <th class="col-score">통합점수</th>
          </tr>
        </thead>
        <tbody>
          ${watched
            .map(
              (b) => `
            <tr class="clickable-row is-watched-row" data-book-id="${escapeHtml(b.id)}">
              <td class="col-rank"><span class="rank-num rank-top">${b.unified_rank}</span></td>
              <td class="col-delta">${renderDeltaBadge(b.delta_rank, b.is_new)}</td>
              <td>
                <div class="book-title-line">
                  <span class="book-title">${escapeHtml(b.title)}</span>
                  <span class="mini-tag watch-tag">${escapeHtml(b.watch_reason || "관심 도서")}</span>
                </div>
                <div class="book-meta">${escapeHtml(b.author)} · ${escapeHtml(b.publisher)} · ${escapeHtml(b.pub_date || "")}</div>
              </td>
              <td class="col-store">${b.yes24_rank ? `${b.yes24_rank}위 (${fmtNum(b.yes24_sales)})` : "—"}</td>
              <td class="col-store">${b.kyobo_rank ? `${b.kyobo_rank}위` : "—"}</td>
              <td class="col-store">${b.aladin_rank ? `${b.aladin_rank}위 (${fmtNum(b.aladin_sales_point)})` : "—"}</td>
              <td class="col-score"><strong>${Number(b.composite_score).toFixed(1)}</strong></td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

function renderActiveTab() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === state.activeTab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  $("panel-unified").hidden = state.activeTab !== "unified";
  $("panel-movers").hidden = state.activeTab !== "movers";
  $("panel-raw").hidden = state.activeTab !== "raw";
  $("panel-watchlist").hidden = state.activeTab !== "watchlist";

  // Show filter bar on unified, movers, and raw (hide overlap/topic on raw where not applicable)
  $("filter-bar").hidden = state.activeTab === "watchlist";
  $("overlap-select").hidden = state.activeTab === "raw";
  $("topic-pills").hidden = state.activeTab === "raw";

  if (state.activeTab === "unified") renderUnifiedTab();
  else if (state.activeTab === "movers") renderMoversTab();
  else if (state.activeTab === "raw") renderRawTab();
  else if (state.activeTab === "watchlist") renderWatchlistTab();
}

/* Detail Modal & Minimal SVG Trend Chart */
function openBookModal(bookId) {
  const book = (state.data.unified || []).find((b) => b.id === bookId);
  if (!book) return;

  const badges = [];
  badges.push(`<span class="mini-tag" style="background:var(--navy);color:#fff;border-color:var(--navy)">통합 ${book.unified_rank}위 · ${Number(book.composite_score).toFixed(1)}점</span>`);
  if (book.is_watched) {
    badges.push(`<span class="mini-tag watch-tag">${escapeHtml(book.watch_reason || "자사·관심 도서")}</span>`);
  }
  (book.tags || []).forEach((t) => badges.push(`<span class="mini-tag">${escapeHtml(t)}</span>`));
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
      <div class="modal-store-name">YES24 (IT모바일)</div>
      <div class="modal-store-rank">${book.yes24_rank ? `${book.yes24_rank}위` : "순위권 외"} ${renderInlineDelta(book.yes24_delta)}</div>
      <div class="modal-store-extra">판매지수 ${book.yes24_sales !== null ? fmtNum(book.yes24_sales) : "—"} ${renderInlineDelta(book.yes24_sales_delta)}</div>
    </div>
    <div class="modal-store-box">
      <div class="modal-store-name">교보문고 (컴퓨터/IT)</div>
      <div class="modal-store-rank">${book.kyobo_rank ? `${book.kyobo_rank}위` : "순위권 외"} ${renderInlineDelta(book.kyobo_delta)}</div>
      <div class="modal-store-extra">${book.kyobo_rating ? `평점 ★ ${book.kyobo_rating} (${fmtNum(book.kyobo_reviews)}건)` : "평점 정보 없음"}</div>
    </div>
    <div class="modal-store-box">
      <div class="modal-store-name">알라딘 (컴퓨터/모바일)</div>
      <div class="modal-store-rank">${book.aladin_rank ? `${book.aladin_rank}위` : "순위권 외"} ${renderInlineDelta(book.aladin_delta)}</div>
      <div class="modal-store-extra">세일즈포인트 ${book.aladin_sales_point !== null ? fmtNum(book.aladin_sales_point) : "—"} ${renderInlineDelta(book.aladin_sales_delta)}</div>
    </div>
  `;

  renderTrendChart(book.trend || []);

  const links = [];
  if (book.yes24_url) links.push(`<a class="ext-link" href="${escapeHtml(book.yes24_url)}" target="_blank" rel="noopener noreferrer">YES24 상품 페이지 ↗</a>`);
  if (book.kyobo_url) links.push(`<a class="ext-link" href="${escapeHtml(book.kyobo_url)}" target="_blank" rel="noopener noreferrer">교보문고 상품 페이지 ↗</a>`);
  if (book.aladin_url) links.push(`<a class="ext-link" href="${escapeHtml(book.aladin_url)}" target="_blank" rel="noopener noreferrer">알라딘 상품 페이지 ↗</a>`);
  $("modal-links").innerHTML = links.join("");

  $("detail-modal").hidden = false;
  document.body.style.overflow = "hidden";
}

function closeBookModal() {
  $("detail-modal").hidden = true;
  document.body.style.overflow = "";
}

function renderTrendChart(trend) {
  const legend = $("chart-legend");
  const box = $("modal-chart");

  const series = [
    { key: "ur", label: "통합순위", color: "#1e3a5f" },
    { key: "yr", label: "YES24", color: "#0f766e" },
    { key: "kr", label: "교보", color: "#64748b" },
    { key: "ar", label: "알라딘", color: "#b45309" },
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

  const width = 640;
  const height = 180;
  const pad = { top: 18, right: 20, bottom: 28, left: 42 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;

  const allRanks = [];
  trend.forEach((pt) => {
    series.forEach((s) => {
      if (typeof pt[s.key] === "number") allRanks.push(pt[s.key]);
    });
  });

  const minRank = Math.max(1, Math.min(...allRanks, 1));
  const maxRank = Math.max(20, Math.max(...allRanks, 20));
  const xPos = (i) =>
    trend.length === 1
      ? pad.left + innerW / 2
      : pad.left + (i / (trend.length - 1)) * innerW;
  const yPos = (rank) =>
    pad.top + ((rank - minRank) / Math.max(1, maxRank - minRank)) * innerH;

  const yTicks = [minRank, Math.round((minRank + maxRank) / 2), maxRank];
  const gridSvg = yTicks
    .map((rk) => {
      const y = yPos(rk).toFixed(1);
      return `
        <line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="#e2e8f0" stroke-dasharray="3,3" />
        <text x="${pad.left - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="11" fill="#64748b">${rk}위</text>
      `;
    })
    .join("");

  const pathsSvg = series
    .map((s) => {
      const pts = trend
        .map((pt, i) => (typeof pt[s.key] === "number" ? { x: xPos(i), y: yPos(pt[s.key]), r: pt[s.key], d: pt.d } : null))
        .filter(Boolean);
      if (!pts.length) return "";
      const line =
        pts.length > 1
          ? `<polyline fill="none" stroke="${s.color}" stroke-width="2" points="${pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}" />`
          : "";
      const dots = pts
        .map(
          (p) =>
            `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.5" fill="${s.color}"><title>${s.label} ${p.d}: ${p.r}위</title></circle>`
        )
        .join("");
      return line + dots;
    })
    .join("");

  const firstDate = trend[0].d;
  const lastDate = trend[trend.length - 1].d;
  const xLabels =
    trend.length === 1
      ? `<text x="${xPos(0)}" y="${height - 6}" text-anchor="middle" font-size="11" fill="#64748b">${escapeHtml(firstDate)} (1일 차 기준)</text>`
      : `<text x="${pad.left}" y="${height - 6}" text-anchor="start" font-size="11" fill="#64748b">${escapeHtml(firstDate)}</text>
         <text x="${width - pad.right}" y="${height - 6}" text-anchor="end" font-size="11" fill="#64748b">${escapeHtml(lastDate)}</text>`;

  box.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="180" role="img" aria-label="일자별 순위 추이 차트">
      ${gridSvg}
      ${pathsSvg}
      ${xLabels}
    </svg>
  `;
}

/* Event Wiring */
function bindEvents() {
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

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.tab;
      renderActiveTab();
    });
  });

  $("kpi-watch-card").addEventListener("click", () => {
    state.activeTab = "watchlist";
    renderActiveTab();
  });
  $("kpi-watch-card").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      state.activeTab = "watchlist";
      renderActiveTab();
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
    populateFilters(state.data);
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
    populateFilters(state.data);
    renderActiveTab();
  });

  document.querySelectorAll("#unified-table thead th.sortable").forEach((th) => {
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      if (state.sortKey === key) {
        state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.sortKey = key;
        state.sortDir = key === "composite_score" || key === "delta_rank" ? "desc" : "asc";
      }
      state.page = 1;
      renderUnifiedTab();
    });
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.rawStore = btn.dataset.store;
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderRawTab();
    });
  });

  // Row clicks -> open detail modal
  document.addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-book-id]");
    if (!row || e.target.closest("a")) return;
    openBookModal(row.dataset.bookId);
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
}

async function bootstrap() {
  bindEvents();
  const savedPw = sessionStorage.getItem(SESSION_KEY);
  if (savedPw) {
    await tryUnlock(savedPw, { silentFail: true });
  } else {
    $("password-input").focus();
  }
}

document.addEventListener("DOMContentLoaded", bootstrap);
