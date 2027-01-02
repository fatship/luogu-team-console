// 家长中心前端逻辑（原生 JS，无构建步骤）

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let CURRENT_MONTH = "";
let CHILD = {};
let NOTES_DATA = null;
let NOTE_FILTER = "all";
let SHOW_DIFFICULTY = true;
const DIFFICULTY_FETCHED = new Set();

const DIFFICULTY_LEGEND = [
  ["暂无评定", "#94a3b8"],
  ["入门", "#e74c3c"],
  ["普及-", "#f39c12"],
  ["普及", "#f1c40f"],
  ["普及+/提高-", "#2ecc71"],
  ["提高", "#1abc9c"],
  ["提高+/省选-", "#3498db"],
  ["省选/NOI-", "#9b59b6"],
  ["NOI/NOI+/CTSC", "#2c3e7a"],
];

const RANK_METRICS = [
  { key: "solved", label: "累计做题", color: "#2563eb" },
  { key: "solved_month", label: "本月做题", color: "#0891b2" },
  { key: "content_score", label: "内容评分", color: "#7c3aed" },
  { key: "contest_points", label: "比赛积分", color: "#d97706" },
];
const EVAL_TAGS = {
  excellent: "值得表扬", good: "保持节奏", needs_work: "需补写反思",
  urgent: "请抓紧督促", none: "等待数据",
};

async function api(path, opts = {}) {
  const res = await fetch(path.startsWith("/api") ? path : "/api/parent" + path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (res.status === 401) {
    location.href = "/parent/login?next=" + encodeURIComponent(location.pathname);
    throw new Error("unauthorized");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    const msg = data.detail || data.message || "请求失败";
    const err = new Error(msg);
    err.payload = data;
    throw err;
  }
  return data;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(msg) {
  const t = $("#toast");
  if (!t) return;
  t.textContent = msg;
  t.classList.remove("hidden");
  setTimeout(() => t.classList.add("hidden"), 2800);
}

function fmtTime(dt) {
  if (!dt) return "—";
  const raw = String(dt);
  const iso = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw + "Z";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return raw;
  return d.toLocaleString("zh-CN", { hour12: false });
}

function fmtDate(dt) {
  if (!dt) return "—";
  const raw = String(dt);
  const iso = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw + "Z";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return raw;
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function tint(hex, alpha) {
  const h = String(hex || "#94a3b8").replace("#", "");
  const full = h.length === 3 ? h.split("").map(c => c + c).join("") : h;
  const n = parseInt(full, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function renderLegend() {
  const box = $("#difficultyLegend");
  if (box) {
    box.innerHTML = DIFFICULTY_LEGEND.map(([label, color]) =>
      `<span class="cal-legend-item"><i style="background:${color}"></i>${esc(label)}</span>`).join("");
  }
}

function currentMonth() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function shiftMonth(month, delta) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function showTab(tab) {
  $$("#parentNav .nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".page").forEach(p => p.classList.toggle("hidden", p.id !== "tab-" + tab));
  if (tab === "overview") loadOverview();
  if (tab === "completed") loadCompleted(CURRENT_MONTH || currentMonth());
  if (tab === "notes") loadNotes();
  if (tab === "contests") loadContests();
  if (tab === "groups") loadGroups();
  if (tab === "activities") loadParentActivities();
}

async function loadMe() {
  const data = await api("/me");
  CHILD = data.child || {};
  const name = CHILD.name || CHILD.luogu_name || "孩子";
  $("#childInfo").textContent = `${name} · ${CHILD.grade || "待确定"} ${CHILD.class_name || ""}`;
  $("#childMeta").textContent = CHILD.teams && CHILD.teams.length
    ? "所在团队：" + CHILD.teams.join("、")
    : "未加入团队";
  $("#parentBadge").textContent = (data.parent && (data.parent.display_name || data.parent.relation))
    || (data.parent && data.parent.username)
    || "家长";
}

function card(num, label, extra) {
  return `<div class="card"><div class="num">${num}</div><div class="lbl">${esc(label)}</div>${extra ? `<div class="sub">${extra}</div>` : ""}</div>`;
}

async function loadOverview() {
  const box = $("#overviewCards");
  try {
    const data = await api("/overview");
    const c = data.counts || {};
    box.innerHTML = [
      card(c.solved_total ?? 0, "累计通过题目"),
      card(c.solved_month ?? 0, "本月完成"),
      card(c.solved_30d ?? 0, "近 30 天完成"),
      card(c.solved_180d ?? 0, "近 180 天完成"),
      card(c.submissions_total ?? 0, "提交总数", "含比赛与私有题库提交"),
      card((c.team_contests ?? 0) + (c.official_contests ?? 0), "参加比赛", `团队 ${c.team_contests ?? 0} 场 · 官方 ${c.official_contests ?? 0} 场`),
    ].join("");

    const p = data.practice || {};
    const idle = p.idle_days === null || p.idle_days === undefined ? "—" : `${p.idle_days} 天`;
    $("#practiceBox").innerHTML = `
      <div class="bind-field"><span class="bind-label">练习状态</span><span class="bind-value">${esc(p.label || "未知")}</span></div>
      <div class="bind-field"><span class="bind-label">说明</span><span class="bind-value">${esc(p.reason || "")}</span></div>
      <div class="bind-field"><span class="bind-label">距上次题库提交</span><span class="bind-value">${esc(idle)}</span></div>
      <div class="bind-field"><span class="bind-label">最近一次提交</span><span class="bind-value">${esc(fmtTime(data.last_submit_at))}</span></div>
      <div class="bind-field"><span class="bind-label">最近题库提交</span><span class="bind-value">${esc(fmtTime(data.last_problem_submit_at))}</span></div>`;

    const diff = data.difficulty_detail || [];
    $("#difficultyBox").innerHTML = diff.length
      ? diff.map(d => `
          <div class="bind-field">
            <span class="bind-label"><i style="display:inline-block;width:10px;height:10px;border-radius:3px;background:${d.color}"></i> ${esc(d.band)}</span>
            <span class="bind-value">${d.count} 题</span>
          </div>`).join("")
      : `<div class="hint">暂无难度数据。</div>`;

    const daily = data.daily || [];
    const max = Math.max(1, ...daily.map(d => d.count));
    $("#trendBox").innerHTML = `
      <div style="display:flex;align-items:flex-end;gap:3px;height:120px">
        ${daily.map(d => `
          <div style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:4px" title="${d.date} · ${d.count} 题">
            <div style="width:100%;height:${Math.round((d.count / max) * 100)}px;min-height:${d.count ? 4 : 1}px;background:var(--brand);border-radius:3px 3px 0 0"></div>
          </div>`).join("")}
      </div>
      <div class="hint">${esc(daily[0]?.date || "")} ~ ${esc(daily[daily.length - 1]?.date || "")}，最高 ${max} 题/天</div>`;

    $("#recentBody").innerHTML = (data.recent || []).map(r => `
      <tr>
        <td><a href="https://www.luogu.com.cn/problem/${encodeURIComponent(r.pid)}" target="_blank" rel="noopener">${esc(r.pid)}</a></td>
        <td>${esc(r.title || "—")}</td>
        <td>${esc(r.band || "未知")}</td>
        <td>${r.score}</td>
        <td>${esc(r.language || "—")}</td>
        <td>${r.is_contest ? "比赛" : "题库"}</td>
        <td>${esc(fmtTime(r.submit_time))}</td>
      </tr>`).join("") || `<tr><td colspan="7" class="hint">暂无提交记录。</td></tr>`;
  } catch (err) {
    box.innerHTML = `<div class="card"><div class="lbl">加载失败：${esc(err.message)}</div></div>`;
  }
}

function renderCalendar(month, days) {
  const [y, m] = month.split("-").map(Number);
  const pad = n => String(n).padStart(2, "0");
  const firstDow = (new Date(y, m - 1, 1).getDay() + 6) % 7;
  const total = new Date(y, m, 0).getDate();
  let cells = "";
  for (let i = 0; i < firstDow; i++) cells += `<div class="cal-cell cal-empty"></div>`;
  for (let d = 1; d <= total; d++) {
    const key = `${y}-${pad(m)}-${pad(d)}`;
    const items = days[key] || [];
    let hardest = null;
    for (const it of items) {
      if (it.difficulty === null || it.difficulty === undefined) continue;
      if (!hardest || it.difficulty > hardest.difficulty) hardest = it;
    }
    const cellStyle = hardest
      ? ` style="background:${tint(hardest.color, 0.16)};box-shadow:inset 0 3px 0 ${hardest.color}"`
      : "";
    const dayStyle = hardest ? ` style="color:${hardest.color}"` : "";
    const list = items.map(it => {
      const showDiff = SHOW_DIFFICULTY && it.difficulty !== null && it.difficulty !== undefined;
      const diff = showDiff
        ? `<span class="cal-diff" style="background:${it.color}">${esc(it.band)}</span>`
        : "";
      return `
      <a class="cal-item" href="https://www.luogu.com.cn/problem/${encodeURIComponent(it.pid)}"
         target="_blank" rel="noopener"
         title="${esc(it.title || it.pid)} · 难度 ${esc(it.band || "未知")}">
        <span>${esc(it.pid)}</span>${diff}
      </a>`;
    }).join("");
    cells += `
      <div class="cal-cell ${items.length ? "cal-active" : ""}"${cellStyle}>
        <div class="cal-day"${dayStyle}>${d}</div>
        <div class="cal-items">${list || `<span class="cal-none">—</span>`}</div>
      </div>`;
  }
  $("#calendarBox").innerHTML = `
    <div class="cal-grid cal-head">${["一", "二", "三", "四", "五", "六", "日"].map(x => `<div>${x}</div>`).join("")}</div>
    <div class="cal-grid">${cells}</div>`;
}

async function loadCompleted(month) {
  CURRENT_MONTH = month || currentMonth();
  try {
    let data = await api("/completed?month=" + encodeURIComponent(CURRENT_MONTH));
    // 本地缺难度时自动从洛谷补全一次（同一月份只尝试一次，避免重复请求）
    const hasMissing = Object.values(data.days || {}).some(items =>
      items.some(it => it.difficulty === null || it.difficulty === undefined)
    );
    if (hasMissing && !DIFFICULTY_FETCHED.has(data.month)) {
      DIFFICULTY_FETCHED.add(data.month);
      try {
        const res = await api(
          "/completed/difficulty?month=" + encodeURIComponent(data.month),
          { method: "POST" }
        );
        if (res.fetched) {
          data = await api("/completed?month=" + encodeURIComponent(CURRENT_MONTH));
        }
      } catch (e) { /* 补全失败时保留「未知」标签 */ }
    }
    $("#monthLabel").textContent = data.month;
    $("#completedSummary").textContent = `本月完成 ${data.total} 题，覆盖 ${data.active_days} 天`;
    renderLegend();
    renderCalendar(data.month, data.days || {});
  } catch (err) {
    $("#monthLabel").textContent = "加载失败：" + err.message;
  }
}

async function toggleDifficulty() {
  const btn = $("#toggleDifficulty");
  if (!btn || btn.disabled) return;
  if (SHOW_DIFFICULTY) {
    SHOW_DIFFICULTY = false;
    btn.textContent = "显示难度";
    await loadCompleted(CURRENT_MONTH);
    return;
  }
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "获取难度中…";
  try {
    const data = await api(
      "/completed/difficulty?month=" + encodeURIComponent(CURRENT_MONTH || currentMonth()),
      { method: "POST" }
    );
    SHOW_DIFFICULTY = true;
    btn.textContent = "隐藏难度";
    if (data.missing) {
      toast(`已从洛谷补全 ${data.fetched} 题难度，仍有 ${data.missing} 题暂无评定`);
    }
    await loadCompleted(CURRENT_MONTH);
  } catch (err) {
    btn.textContent = old;
    toast(err.message || "获取难度失败");
  } finally {
    btn.disabled = false;
  }
}

async function syncPractice() {
  const btn = $("#syncPracticeBtn");
  if (!btn || btn.disabled) return;
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ 同步中…";
  try {
    const data = await api("/completed/sync", { method: "POST" });
    toast(data.message || "同步完成");
    // 新提交可能带来未评定难度的题目，允许本月重新补全
    DIFFICULTY_FETCHED.delete(CURRENT_MONTH);
    await loadCompleted(CURRENT_MONTH);
  } catch (err) {
    toast(err.message || "同步失败");
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function loadContests() {
  try {
    const data = await api("/contests");
    const team = data.team_contests || [];
    const official = data.official_contests || [];
    const s = data.summary || {};
    $("#teamContestSummary").textContent = `${team.length} 场 · 累计积分 ${s.total_points ?? 0}`;
    $("#teamContestBody").innerHTML = team.map(c => `
      <tr>
        <td>${esc(c.contest_name)}</td>
        <td>${esc(c.contest_date || "—")}</td>
        <td>${esc(c.team_name || "—")}</td>
        <td>${c.rank > 0 ? `第 ${c.rank} 名` : "—"}</td>
        <td>${c.participant_count || "—"}</td>
        <td>${c.score}</td>
        <td>${c.points}</td>
      </tr>`).join("") || `<tr><td colspan="7" class="hint">暂无团队比赛记录。</td></tr>`;

    $("#officialContestSummary").textContent = `${official.length} 场`;
    $("#officialContestBody").innerHTML = official.map(c => `
      <tr>
        <td>${esc(c.contest_name || "—")}</td>
        <td>${esc(c.contest_date || "—")}</td>
        <td>Div.${c.division ?? "—"}</td>
        <td>${c.rank > 0 ? `第 ${c.rank} 名` : "—"}</td>
        <td>${c.participant_count || "—"}</td>
        <td>${c.score}</td>
        <td>${c.level === "bronze" ? "🥉 铜牌" : "🥈 铁牌"} ${c.stars || 1} 星</td>
      </tr>`).join("") || `<tr><td colspan="7" class="hint">暂无洛谷官方比赛记录。</td></tr>`;
  } catch (err) {
    $("#teamContestSummary").textContent = "加载失败：" + err.message;
  }
}

// ---------- 整理与反思 ----------

const QUALITY_TAG = {
  good: "ok", note_only: "info", category_only: "warning", minimal: "danger", unarchived: "muted",
};

function parentCodeListHtml(codes) {
  const list = codes || [];
  if (!list.length) return "";
  return `<div class="note-code-list readonly">
    <div class="note-code-section-head">💻 代码版本（${list.length}）</div>
    ${list.map((c, idx) => `
      <details class="note-code-item" ${idx === 0 ? "open" : ""}>
        <summary>
          <span class="note-code-ver">v${c.version_no}</span>
          <span class="note-code-lang">${esc(c.language || "cpp")}</span>
          ${c.label ? `<span class="note-code-label-text">${esc(c.label)}</span>` : ""}
          <span class="hint-inline">${esc(fmtDate(c.created_at))}</span>
        </summary>
        <pre class="note-code-pre"><code>${esc(c.code)}</code></pre>
      </details>`).join("")}
  </div>`;
}

function renderNotesTable() {
  const data = NOTES_DATA;
  if (!data) return;
  const kw = ($("#notesKeyword").value || "").trim().toLowerCase();
  const items = (data.items || []).filter(it => {
    if (NOTE_FILTER === "archived" && !it.archived) return false;
    if (NOTE_FILTER === "unarchived" && it.archived) return false;
    if (NOTE_FILTER === "category_only" && it.quality !== "category_only") return false;
    if (NOTE_FILTER === "good" && it.quality !== "good") return false;
    if (kw && !`${it.pid} ${it.title || ""}`.toLowerCase().includes(kw)) return false;
    return true;
  });
  $("#itemsSummary").textContent = `显示 ${items.length} / ${data.stats?.completed_total ?? 0} 题${data.items_truncated ? "（仅展示最近 500 题）" : ""}`;
  $("#notesBody").innerHTML = items.map(it => `
    <tr>
      <td><a href="https://www.luogu.com.cn/problem/${encodeURIComponent(it.pid)}" target="_blank" rel="noopener">${esc(it.pid)}</a></td>
      <td>${esc(it.title || "—")}</td>
      <td><span class="tag" style="background:${esc(it.color || "#94a3b8")}22;color:${esc(it.color || "#6b7280")}">${esc(it.band || "未知")}</span></td>
      <td>${esc(fmtDate(it.solved_at))}</td>
      <td><span class="tag ${QUALITY_TAG[it.quality] || "muted"}">${esc(it.quality_label)}</span></td>
      <td>${(it.categories || []).map(c => `<span class="cat-pill" style="background:${esc((data.category_stats || []).find(x => x.name === c)?.color || "#64748b")}">${esc(c)}</span>`).join("") || "—"}</td>
      <td>${(it.note || (it.codes || []).length) ? `<details class="note-detail">
        <summary>
          ${it.note ? `<div class="note-snippet">${esc(window.plainPreview(it.note, 90))}</div>` : '<span class="hint">尚未写反思</span>'}
          ${(it.codes || []).length ? `<span class="note-code-count">💻 ${it.codes.length} 个版本</span>` : ""}
        </summary>
        <div class="note-detail-body">
          ${it.note ? `<div class="md-body">${window.renderMarkdown(it.note)}</div>` : ""}
          ${parentCodeListHtml(it.codes)}
        </div>
      </details>` : `<span class="hint">尚未写反思</span>`}</td>
    </tr>`).join("") || `<tr><td colspan="7" class="hint">没有符合条件的题目。</td></tr>`;
}

async function loadNotes() {
  try {
    const data = await api("/study-notes");
    NOTES_DATA = data;
    const s = data.stats || {};
    const e = data.evaluation || {};
    const level = e.level || "none";

    $("#evaluationBox").className = "eval-box level-" + level;
    $("#evaluationBox").innerHTML = `
      <div class="eval-head">
        <span class="eval-title">${esc(e.title || "—")}</span>
        <span class="eval-tag level-${level}">${esc(EVAL_TAGS[level] || "参考")}</span>
      </div>
      <div class="eval-summary">${esc(e.summary || "")}</div>
      ${e.advice ? `<div class="eval-advice"><b>整理建议：</b>${esc(e.advice)}</div>` : ""}
      ${e.parent_action ? `<div class="eval-action">📌 家长督促：${esc(e.parent_action)}</div>` : ""}`;

    $("#notesSummary").textContent = `归档率 ${s.archive_rate ?? 0}%`;
    $("#notesCards").innerHTML = [
      card(s.completed_total ?? 0, "已完成题目", "按题号跨团队去重"),
      card(s.archived_total ?? 0, "已整理归档", `还有 ${s.unarchived_total ?? 0} 题待整理`),
      card(`${s.archive_rate ?? 0}%`, "整理归档率"),
      card(s.good_notes ?? 0, "认真细致", "有特点描述 + 适度分类"),
      card(s.category_only ?? 0, "仅分类缺反思", "建议补写思维过程"),
      card(s.recent_30d_unarchived ?? 0, "近 30 天待整理", `完成 ${s.recent_30d_completed ?? 0} 题 · 已整理 ${s.recent_30d_archived ?? 0} 题`),
    ].join("");

    const pending = data.reminders?.recent_unarchived || [];
    const pc = data.reminders?.recent_unarchived_count ?? 0;
    $("#pendingSummary").textContent = pc ? `${pc} 题` : "已全部整理";
    $("#pendingBox").innerHTML = pending.length ? pending.map(it => `
      <span class="pending-chip">
        <a href="https://www.luogu.com.cn/problem/${encodeURIComponent(it.pid)}" target="_blank" rel="noopener">${esc(it.pid)}</a>
        <span>${esc(it.title || "")}</span>
        <span class="sub">${esc(fmtDate(it.solved_at))}</span>
      </span>`).join("") + (pc > pending.length ? `<span class="hint">另有 ${pc - pending.length} 题见下方明细</span>` : "")
      : `<div class="hint">近 30 天完成的题目都已整理归档，很棒。</div>`;

    renderNotesTable();

    const cats = data.category_stats || [];
    $("#categoryStatsBox").innerHTML = cats.length ? cats.map(c => `
      <div class="cat-bar-row">
        <span class="cat-name" title="${esc(c.name)}">${esc(c.icon || "📁")} ${esc(c.name)}</span>
        <div class="cat-bar-track"><div class="cat-bar-fill" style="width:${Math.round(c.count * 100 / Math.max(1, cats[0].count))}%;background:${esc(c.color || "#3b82f6")}"></div></div>
        <span class="cat-cnt">${c.count} 题</span>
      </div>`).join("") : `<div class="hint">孩子还没有使用分类，可在学生中心「题目分类知识库」中建立分类。</div>`;
  } catch (err) {
    $("#evaluationBox").innerHTML = `<div class="eval-summary">加载失败：${esc(err.message)}</div>`;
  }
}

// ---------- 兴趣组排名图表 ----------

function deltaBadge(delta) {
  if (delta === null || delta === undefined) return `<span class="delta flat">首次记录</span>`;
  if (delta > 0) return `<span class="delta up">↑ ${delta} 名</span>`;
  if (delta < 0) return `<span class="delta down">↓ ${-delta} 名</span>`;
  return `<span class="delta flat">持平</span>`;
}

function renderRankTrend(g) {
  const hist = g.history || [];
  if (hist.length < 2) {
    return `<div class="rank-trend-title">排名变化曲线：已有 ${hist.length} 天记录（${esc(hist[0]?.date || "—")}），每天查看将自动累积快照。</div>`;
  }
  const W = 720, H = 190, L = 44, R = 18, T = 14, B = 28;
  const plotW = W - L - R, plotH = H - T - B;
  const maxRank = Math.max(2, g.member_count || 0, ...hist.flatMap(h => RANK_METRICS.map(m => h[m.key] || 0)));
  const x = i => L + (hist.length === 1 ? plotW / 2 : (i / (hist.length - 1)) * plotW);
  const y = v => T + ((Math.max(1, v || 1) - 1) / Math.max(1, maxRank - 1)) * plotH;
  const grid = [1, Math.ceil(maxRank / 2), maxRank].map(v => `
    <line x1="${L}" y1="${y(v).toFixed(1)}" x2="${W - R}" y2="${y(v).toFixed(1)}" stroke="#e5e7eb" stroke-dasharray="3 3" />
    <text x="${L - 6}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#6b7280">第${v}</text>`).join("");
  const lines = RANK_METRICS.map(m => {
    const pts = hist.map((h, i) => `${x(i).toFixed(1)},${y(h[m.key]).toFixed(1)}`).join(" ");
    const dots = hist.map((h, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(h[m.key]).toFixed(1)}" r="2.6" fill="${m.color}"><title>${esc(h.date)} ${m.label} 第 ${h[m.key]} 名</title></circle>`).join("");
    return `<polyline points="${pts}" fill="none" stroke="${m.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />${dots}`;
  }).join("");
  const labelIdx = [0, Math.floor((hist.length - 1) / 2), hist.length - 1].filter((v, i, a) => a.indexOf(v) === i);
  const xlabels = labelIdx.map(i => `<text x="${x(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="#6b7280">${esc(hist[i].date.slice(5))}</text>`).join("");
  return `
    <div class="rank-trend-title">排名变化曲线（越靠上名次越靠前 · 共 ${hist.length} 天快照）</div>
    <svg class="rank-trend-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="兴趣组排名变化">
      ${grid}${lines}${xlabels}
    </svg>
    <div class="rank-legend">${RANK_METRICS.map(m => `<span><i style="background:${m.color}"></i>${m.label}</span>`).join("")}</div>`;
}

function renderGroupCard(g) {
  const r = g.ranks || {}, ch = g.changes || {}, my = g.my || {};
  const total = Math.max(1, g.member_count || 1);
  const bars = RANK_METRICS.map(m => {
    const rank = r[m.key] || 0;
    const pct = rank > 0 ? Math.round((total - rank + 1) / total * 100) : 0;
    return `
      <div class="rank-bar-item">
        <div class="rank-bar-label">
          <span><i style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${m.color};margin-right:5px"></i>${m.label}</span>
          <span><b>${rank ? `第 ${rank} / ${total} 名` : "—"}</b>${deltaBadge(ch[m.key])}</span>
        </div>
        <div class="rank-track"><div class="rank-fill" style="width:${pct}%;background:${m.color}"></div></div>
      </div>`;
  }).join("");
  return `
    <div class="rank-chart-card" style="border-left:4px solid ${esc(g.color || "#3b82f6")}">
      <div class="rank-chart-head">
        <span class="name">${esc(g.name)}</span>
        <span class="tag">${g.member_count} 人</span>
        <span class="tag muted">活跃 ${g.active_count ?? 0} 人</span>
        <div class="spacer"></div>
        <span class="hint-inline">累计 ${my.solved_count ?? 0} 题 · 本月 ${my.month_solved_count ?? 0} 题 · 内容评分 ${my.content_score ?? 0} · 比赛积分 ${my.contest_points ?? 0} · 练习 ${esc(my.practice_status_label || "—")}</span>
        <span class="hint-inline">最近提交 ${esc(fmtDate(my.last_submit_at))}</span>
      </div>
      <div class="rank-bars">${bars}</div>
      ${renderRankTrend(g)}
    </div>`;
}

async function loadGroups() {
  try {
    const data = await api("/groups");
    const groups = data.groups || [];
    $("#groupSummary").textContent = `${groups.length} 个 · 快照日期 ${esc(groups[0]?.snapshot_date || "—")}`;
    $("#groupList").innerHTML = groups.map(renderGroupCard).join("")
      || `<div class="hint">孩子暂未加入任何兴趣组。</div>`;
  } catch (err) {
    $("#groupSummary").textContent = "加载失败：" + err.message;
  }
}

// ---------- 事件绑定 ----------
$$("#parentNav .nav-btn").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("#prevMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH || currentMonth(), -1)));
$("#nextMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH || currentMonth(), 1)));
$("#toggleDifficulty")?.addEventListener("click", toggleDifficulty);
$("#syncPracticeBtn")?.addEventListener("click", syncPractice);
$$("[data-note-filter]").forEach(b => b.addEventListener("click", () => {
  NOTE_FILTER = b.dataset.noteFilter;
  $$("[data-note-filter]").forEach(x => x.classList.toggle("active", x === b));
  renderNotesTable();
}));
$("#notesKeyword").addEventListener("input", renderNotesTable);
$("#logoutParent").addEventListener("click", async () => {
  try {
    await api("/logout", { method: "POST" });
  } catch (e) { /* 忽略 */ }
  location.href = "/parent/login";
});

(async function init() {
  try {
    await loadMe();
  } catch (e) {
    return;
  }
  const hash = location.hash.replace("#", "");
  showTab(["overview", "completed", "notes", "contests", "groups", "activities"].includes(hash) ? hash : "overview");
})();

// ---------- 活动与请假（月历 + 30 分钟截止） ----------
let PARENT_ACTIVITIES = [];
let PARENT_CAL_MONTH = "";
let PARENT_CAL_DAY = "";

function parentActStatusTag(status, label) {
  const map = {
    present: ["已签到", "#166534", "#dcfce7"],
    personal_leave: ["事假", "#92400e", "#fef3c7"],
    sick_leave: ["病假", "#92400e", "#fef3c7"],
    unexcused: ["未请假", "#991b1b", "#fee2e2"],
    pending: ["待处理", "#6b7280", "#f3f4f6"],
  };
  const [text, color, bg] = map[status] || [label || status, "#6b7280", "#f3f4f6"];
  return `<span style="display:inline-block;font-size:11px;font-weight:700;padding:2px 8px;border-radius:6px;color:${color};background:${bg}">${esc(text)}</span>`;
}

function parentActCard(a) {
  return `
    <div class="act-parent-item">
      <div class="act-parent-head">
        <b>${esc(a.title)}</b>
        <span class="tag">${esc(a.group_name)}</span>
        <span class="tag muted">${esc(a.status_label)}</span>
        <div class="spacer"></div>
        ${parentActStatusTag(a.my_status, a.my_status_label)}
      </div>
      <div class="hint">
        ${esc(a.activity_date)} ${esc(a.start_time)} · 时长 ${a.duration_minutes} 分钟 · 签到截止（活动结束）${esc(fmtTime(a.checkin_deadline_at))}
        ${a.leave_deadline_at ? ` · 请假截止 ${esc(fmtTime(a.leave_deadline_at))}` : ""}
        ${a.source_label ? ` · ${esc(a.source_label)}` : ""}
        ${a.note ? ` · 说明：${esc(a.note)}` : ""}
        ${a.ip_address ? ` · 签到 IP ${esc(a.ip_address)}` : ""}
      </div>
      ${!a.leave_editable && a.leave_deadline_at ? `<div class="hint act-deadline-hint">请假修改截止：${esc(fmtTime(a.leave_deadline_at))}（活动开始前 30 分钟）</div>` : ""}
    </div>`;
}

function parentCalendarActions(a) {
  const ops = [];
  if (a.can_leave) {
    ops.push({
      label: "事假", action: "leave:personal_leave",
      cls: a.my_status === "personal_leave" ? "primary" : "",
      title: a.source === "parent" ? "修改为事假" : "提交事假",
    });
    ops.push({
      label: "病假", action: "leave:sick_leave",
      cls: a.my_status === "sick_leave" ? "primary" : "",
      title: a.source === "parent" ? "修改为病假" : "提交病假",
    });
  }
  if (a.can_cancel_leave) {
    ops.push({ label: "撤销", action: "cancel", cls: "danger", title: "撤销请假，恢复待处理" });
  }
  return ops;
}

async function parentCalendarAction(a, action) {
  if (action.startsWith("leave:")) {
    if (!a.can_leave) { toast("请假时间已截止或状态不可修改"); await loadParentActivities(); return; }
    const status = action.slice(6);
    try {
      const data = await api(`/activities/${a.activity_id}/leave`, {
        method: "POST", body: JSON.stringify({ status, note: "" }),
      });
      toast(data.message || "请假已提交");
      await loadParentActivities();
    } catch (e) {
      alert(e.message || "请假提交失败");
      await loadParentActivities();
    }
    return;
  }
  if (action === "cancel") {
    if (!a.can_cancel_leave) { toast("撤销时间已截止或状态不可修改"); await loadParentActivities(); return; }
    if (!confirm("确认撤销这条请假？撤销后状态恢复为待处理。")) return;
    try {
      const data = await api(`/activities/${a.activity_id}/leave`, { method: "DELETE" });
      toast(data.message || "已撤销请假");
      await loadParentActivities();
    } catch (e) {
      alert(e.message || "撤销失败");
      await loadParentActivities();
    }
  }
}

function renderParentActivityCalendar() {
  const box = $("#activityCalendar");
  if (!box || typeof renderActivityMonthCalendar !== "function") return;
  renderActivityMonthCalendar({
    container: box,
    items: PARENT_ACTIVITIES,
    month: PARENT_CAL_MONTH,
    selectedDate: PARENT_CAL_DAY,
    onMonthChange(m) { PARENT_CAL_MONTH = m; renderParentActivityCalendar(); },
    onSelectDate(day) { PARENT_CAL_DAY = day; renderParentActivityCalendar(); renderParentActivityDay(); },
    actions(a) { return parentCalendarActions(a); },
    footNote(a) {
      if (!a.leave_editable) return "请假已截止";
      return a.my_status_label || "";
    },
    onAction(a, action) { parentCalendarAction(a, action); },
    onSelectActivity(item) {
      PARENT_CAL_DAY = item.activity_date;
      PARENT_CAL_MONTH = (item.activity_date || "").slice(0, 7);
      renderParentActivityCalendar();
      renderParentActivityDay();
    },
  });
}

function renderParentActivityDay() {
  const box = $("#activityDayDetail");
  const sum = $("#activityDaySummary");
  if (!box) return;
  const day = PARENT_CAL_DAY || (PARENT_ACTIVITIES[0] && PARENT_ACTIVITIES[0].activity_date) || "";
  const items = PARENT_ACTIVITIES.filter(a => a.activity_date === day)
    .sort((a, b) => String(a.start_time).localeCompare(String(b.start_time)));
  if (sum) sum.textContent = day ? `${day} · ${items.length} 场` : "未选择日期";
  box.innerHTML = items.length
    ? items.map(parentActCard).join("")
    : `<div class="hint">${day ? "这一天没有兴趣组活动。" : "暂无活动。"}</div>`;
}

function renderParentActivities(items) {
  const box = $("#activityList");
  const sum = $("#activitySummary");
  if (!box) return;
  if (sum) sum.textContent = `${items.length} 场活动`;
  box.innerHTML = items.length
    ? items.map(parentActCard).join("")
    : `<div class="hint">孩子所在兴趣组暂无活动记录。</div>`;
}

async function loadParentActivities() {
  try {
    const data = await api("/activities");
    PARENT_ACTIVITIES = data.items || [];
    renderParentActivityCalendar();
    renderParentActivityDay();
    renderParentActivities(PARENT_ACTIVITIES);
  } catch (err) {
    const box = $("#activityList");
    if (box) box.innerHTML = `<div class="hint">活动加载失败：${esc(err.message)}</div>`;
  }
}
