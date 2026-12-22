// 学生中心前端逻辑（原生 JS，无依赖）

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  setTimeout(() => t.classList.add("hidden"), 2800);
}

async function api(path, opts = {}) {
  const isForm = typeof FormData !== "undefined" && opts.body instanceof FormData;
  const res = await fetch(path, {
    headers: isForm ? {} : { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) {
    location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
    return { ok: false, message: "登录已失效" };
  }
  if (res.status === 403 && data.code === "SETUP_REQUIRED") {
    location.href = "/student/setup";
    return { ok: false, message: "请先完成首次设置" };
  }
  return data;
}

const IS_SETUP = location.pathname === "/student/setup";
let ME = null;
let CURRENT_MONTH = "";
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

function tint(hex, alpha) {
  const h = String(hex || "#94a3b8").replace("#", "");
  const full = h.length === 3 ? h.split("").map(c => c + c).join("") : h;
  const n = parseInt(full, 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function renderLegend() {
  $("#difficultyLegend").innerHTML = DIFFICULTY_LEGEND.map(([label, color]) =>
    `<span class="cal-legend-item"><i style="background:${color}"></i>${esc(label)}</span>`).join("");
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
  $$("#studentNav .nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".page").forEach(p => p.classList.toggle("hidden", p.id !== "tab-" + tab));
  if (tab === "profile") loadProfile();
  if (tab === "completed") loadCompleted(CURRENT_MONTH);
  if (tab === "apply" || tab === "awards") loadAwards();
  if (tab === "awards") loadContentScore();
}

// ---------- 首次设置 ----------
function bindSetup() {
  $("#setupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#setupError");
    err.classList.add("hidden");
    const old_password = $("#setupOldPwd").value;
    const new_password = $("#setupNewPwd").value;
    const confirm = $("#setupConfirmPwd").value;
    const grade = $("#setupGrade").value;
    const class_name = $("#setupClass").value.trim();
    if (!grade) { err.textContent = "请选择年级"; err.classList.remove("hidden"); return; }
    if (!class_name) { err.textContent = "请选择班级"; err.classList.remove("hidden"); return; }
    if (new_password.length < 6) { err.textContent = "新密码至少 6 位"; err.classList.remove("hidden"); return; }
    if (new_password !== confirm) { err.textContent = "两次输入的新密码不一致"; err.classList.remove("hidden"); return; }
    const data = await api("/api/student/setup", {
      method: "POST",
      body: JSON.stringify({
        old_password, new_password, grade, class_name,
        name: $("#setupName").value.trim() || ME.student.name,
      }),
    });
    if (data.ok) { toast(data.message); location.href = "/student"; return; }
    err.textContent = data.detail || data.message || "设置失败";
    err.classList.remove("hidden");
  });
}

// ---------- 信息维护 ----------
function setSelectValue(select, value) {
  if (value && !Array.from(select.options).some(o => o.value === value)) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = value;
    select.appendChild(opt);
  }
  select.value = value;
}

function fillInfo() {
  const s = ME.student;
  $("#infoName").value = s.name || "";
  $("#infoGrade").value = s.grade || "待确定";
  setSelectValue($("#infoClass"), s.class_name || "待确定");
  $("#infoNotes").value = s.notes || "";
}

function bindInfo() {
  $("#infoForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#infoError");
    err.classList.add("hidden");
    const data = await api("/api/student/profile", {
      method: "PUT",
      body: JSON.stringify({
        name: $("#infoName").value.trim(),
        grade: $("#infoGrade").value,
        class_name: $("#infoClass").value.trim(),
        notes: $("#infoNotes").value.trim(),
      }),
    });
    if (data.ok) { toast(data.message); return; }
    err.textContent = data.detail || data.message || "保存失败";
    err.classList.remove("hidden");
  });

  $("#pwdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#pwdError");
    err.classList.add("hidden");
    const old_password = $("#pwdOld").value;
    const new_password = $("#pwdNew").value;
    if (new_password.length < 6) { err.textContent = "新密码至少 6 位"; err.classList.remove("hidden"); return; }
    if (new_password !== $("#pwdConfirm").value) { err.textContent = "两次输入的新密码不一致"; err.classList.remove("hidden"); return; }
    const data = await api("/api/student/change-password", {
      method: "POST",
      body: JSON.stringify({ old_password, new_password }),
    });
    if (data.ok) {
      toast(data.message);
      $("#pwdForm").reset();
    } else {
      err.textContent = data.detail || data.message || "修改失败";
      err.classList.remove("hidden");
    }
  });
}

// ---------- 学习画像 ----------
function renderBars(el, obj) {
  const entries = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) { el.innerHTML = `<div class="hint">暂无统计</div>`; return; }
  const max = Math.max(...entries.map(x => x[1]), 1);
  el.innerHTML = entries.map(([k, v]) => `
    <div class="stu-bar-row">
      <span class="stu-bar-label">${esc(k)}</span>
      <div class="stu-bar-track"><div class="stu-bar-fill" style="width:${Math.round(v / max * 100)}%"></div></div>
      <span class="stu-bar-val">${v}</span>
    </div>`).join("");
}

// 难度分布：与月历一致的 0-8 档配色，堆叠条 + 图例
function renderDifficulty(el, detail) {
  const items = detail || [];
  if (!items.length) { el.innerHTML = `<div class="hint">暂无统计</div>`; return; }
  const total = items.reduce((s, x) => s + (x.count || 0), 0);
  const bar = items.map(x => `
    <div class="diff-seg" style="width:${(x.count / total * 100).toFixed(2)}%;background:${x.color}"
         title="${esc(x.band)} ${x.count} 题"></div>`).join("");
  const legend = items.map(x => `
    <span class="diff-legend-item"><i style="background:${x.color}"></i>${esc(x.band)} <b>${x.count}</b>
      <span class="diff-pct">${Math.round(x.count / total * 100)}%</span></span>`).join("");
  el.innerHTML = `
    <div class="diff-stack">${bar}</div>
    <div class="diff-legend">${legend}</div>
    <div class="hint">累计完成 ${total} 题，按洛谷 0–8 档难度着色。</div>`;
}

// 近 30 天完成趋势迷你折线
function renderTrend(el, daily) {
  const series = daily || [];
  if (!series.length) { el.innerHTML = `<div class="hint">暂无数据</div>`; return; }
  const W = 620, H = 130, PAD = 12;
  const max = Math.max(...series.map(d => d.count || 0), 1);
  const step = (W - PAD * 2) / Math.max(series.length - 1, 1);
  const pts = series.map((d, i) => {
    const x = PAD + i * step;
    const y = H - PAD - (d.count / max) * (H - PAD * 2);
    return [x, y, d];
  });
  const line = pts.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const area = `${PAD},${H - PAD} ${line} ${(W - PAD).toFixed(1)},${H - PAD}`;
  const dots = pts.filter(p => p[2].count > 0).map(p => `
    <circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3" fill="#4f46e5">
      <title>${p[2].date} · ${p[2].count} 题</title>
    </circle>`).join("");
  const total = series.reduce((s, d) => s + (d.count || 0), 0);
  const activeDays = series.filter(d => d.count > 0).length;
  const best = series.reduce((a, b) => (b.count > (a?.count ?? -1) ? b : a), null);
  const summary = best && best.count > 0
    ? `近 30 天完成 ${total} 题 · 活跃 ${activeDays} 天 · 单日最多 ${best.count} 题（${best.date}）`
    : `近 30 天暂无完成记录`;
  el.innerHTML = `
    <svg class="trend-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <defs>
        <linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#6366f1" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="#6366f1" stop-opacity="0.02"/>
        </linearGradient>
      </defs>
      <line x1="${PAD}" y1="${H - PAD}" x2="${W - PAD}" y2="${H - PAD}" stroke="#e5e7eb"/>
      <polygon points="${area}" fill="url(#trendFill)"/>
      <polyline points="${line}" fill="none" stroke="#4f46e5" stroke-width="2"
                stroke-linejoin="round" stroke-linecap="round"/>
      ${dots}
    </svg>
    <div class="trend-axis">
      <span>${esc(series[0].date)}</span>
      <span class="trend-peak">峰值 ${max} 题</span>
      <span>${esc(series[series.length - 1].date)}</span>
    </div>
    <div class="hint">${esc(summary)}</div>`;
}

async function loadProfile() {
  const data = await api("/api/student/profile");
  if (!data.ok) return;
  const p = data.profile || {};
  const c = data.counts || {};
  $("#profileCards").innerHTML = [
    [p.solved_count ?? 0, "累计完成题目"],
    [c.solved_month ?? 0, "本月完成"],
    [c.solved_30d ?? 0, "近30天完成"],
    [c.solved_180d ?? 0, "近180天完成"],
  ].map(([num, lbl]) => `<div class="card"><div class="num">${num}</div><div class="lbl">${lbl}</div></div>`).join("");
  if (p.difficulty_detail && p.difficulty_detail.length) {
    renderDifficulty($("#profileDifficulty"), p.difficulty_detail);
  } else {
    renderBars($("#profileDifficulty"), p.difficulty);
  }
  renderTrend($("#profileTrend"), p.daily);

  const tags = Object.entries(p.tags || {}).slice(0, 30);
  $("#profileTags").innerHTML = tags.length
    ? tags.map(([name, count]) => `<span class="tag-cloud-item">${esc(name)} <b>${count}</b></span>`).join("")
    : `<div class="hint">题目算法标签尚未补全，完成更多题目后会自动统计。</div>`;

  const strong = p.strong_algorithms || [];
  const recommend = p.recommend_algorithms || [];
  $("#profileAlgorithms").innerHTML = `
    <div><strong>擅长算法：</strong>${strong.length ? strong.map(x => `<span class="tag">${esc(x)}</span>`).join(" ") : "暂无（同一标签完成 2 题以上会显示）"}</div>
    <div style="margin-top:8px"><strong>推荐方向：</strong>${recommend.length ? recommend.map(x => `<span class="tag">${esc(x)}</span>`).join(" ") : "暂无"}</div>`;
}

// ---------- 完成题目月历 ----------
function renderCalendar(month, days) {
  const [y, m] = month.split("-").map(Number);
  const pad = n => String(n).padStart(2, "0");
  const firstDow = (new Date(y, m - 1, 1).getDay() + 6) % 7; // 周一为一周起点
  const total = new Date(y, m, 0).getDate();
  let cells = "";
  for (let i = 0; i < firstDow; i++) cells += `<div class="cal-cell cal-empty"></div>`;
  for (let d = 1; d <= total; d++) {
    const key = `${y}-${pad(m)}-${pad(d)}`;
    const items = days[key] || [];
    // 当天最难的一道题决定单元格背景色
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
  $("#calendar").innerHTML = `
    <div class="cal-grid cal-head">${["一", "二", "三", "四", "五", "六", "日"].map(x => `<div>${x}</div>`).join("")}</div>
    <div class="cal-grid">${cells}</div>`;
}

async function loadCompleted(month) {
  CURRENT_MONTH = month;
  const data = await api("/api/student/completed?month=" + encodeURIComponent(month));
  if (!data.ok) return;
  // 本地缺难度时自动从洛谷补全一次（同一月份只尝试一次，避免重复请求）
  const hasMissing = Object.values(data.days || {}).some(items =>
    items.some(it => it.difficulty === null || it.difficulty === undefined)
  );
  if (hasMissing && !DIFFICULTY_FETCHED.has(data.month)) {
    DIFFICULTY_FETCHED.add(data.month);
    try {
      const res = await api(
        "/api/student/completed/difficulty?month=" + encodeURIComponent(data.month),
        { method: "POST" }
      );
      if (res.ok && res.fetched) {
        const again = await api("/api/student/completed?month=" + encodeURIComponent(month));
        if (again.ok) {
          $("#monthLabel").textContent = again.month;
          $("#completedSummary").textContent = `本月完成 ${again.total} 题，覆盖 ${again.active_days} 天`;
          renderCalendar(again.month, again.days || {});
          return;
        }
      }
    } catch (e) { /* 补全失败时保留「未知」标签 */ }
  }
  $("#monthLabel").textContent = data.month;
  $("#completedSummary").textContent = `本月完成 ${data.total} 题，覆盖 ${data.active_days} 天`;
  renderCalendar(data.month, data.days || {});
}

async function toggleDifficulty() {
  const btn = $("#toggleDifficulty");
  if (SHOW_DIFFICULTY) {
    SHOW_DIFFICULTY = false;
    btn.textContent = "显示难度";
    await loadCompleted(CURRENT_MONTH);
    return;
  }
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "获取难度中…";
  const data = await api(
    "/api/student/completed/difficulty?month=" + encodeURIComponent(CURRENT_MONTH),
    { method: "POST" }
  );
  btn.disabled = false;
  if (!data.ok) {
    btn.textContent = old;
    toast(data.message || data.detail || "获取难度失败");
    return;
  }
  SHOW_DIFFICULTY = true;
  btn.textContent = "隐藏难度";
  if (data.missing) {
    toast(`已从洛谷补全 ${data.fetched} 题难度，仍有 ${data.missing} 题暂无评定`);
  }
  await loadCompleted(CURRENT_MONTH);
}

function bindCompleted() {
  $("#prevMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH, -1)));
  $("#nextMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH, 1)));
  $("#toggleDifficulty").addEventListener("click", toggleDifficulty);
  renderLegend();
}

// ---------- 竞赛奖项 ----------
const MEDAL_LABEL = { diamond: "钻石", gold: "金牌", silver: "银牌", bronze: "铜牌", iron: "铁牌", active: "活跃" };
const MEDAL_EMOJI = { diamond: "💎", gold: "🥇", silver: "🥈", bronze: "🥉", iron: "⚙️", active: "📈" };
const MEDAL_ORDER = ["diamond", "gold", "silver", "bronze", "iron", "active"];
const AWARD_STATUS = { pending: "待审批", approved: "已通过", rejected: "已驳回" };
const LEVEL_BASE = { diamond: 5, gold: 4, silver: 3, bronze: 2, iron: 1, active: 0 };
const SOURCE_LABEL = { certificate: "认证证书", luogu: "洛谷公开赛" };
let _myAwards = [];
let _luoguAchievements = [];
let _awardOptions = null;

function starsText(stars) { return "★".repeat(Math.max(0, Math.min(3, stars || 0))); }
function rankOf(a) {
  const idx = MEDAL_ORDER.indexOf(a.level);
  return (idx < 0 ? 0 : (5 - idx)) * 3 + Math.max(1, a.stars || 1);
}
function pointsOfAchievement(a) {
  const base = LEVEL_BASE[a.level] === undefined ? 1 : LEVEL_BASE[a.level];
  return base * 3 + Math.max(1, Math.min(3, a.stars || 1));
}
function ratingText(a) {
  if (!a.level) return "待定级";
  return `${MEDAL_LABEL[a.level] || a.level} ${starsText(a.stars)}`;
}

function renderHonorCorner(summary) {
  const corner = $("#honorCorner");
  if (!corner) return;
  const count = summary.approved_count || 0;
  corner.classList.toggle("hidden", count === 0);
  $("#honorCount").textContent = String(count);
  $("#honorMedal").textContent = MEDAL_EMOJI[summary.highest_level] || "🏅";
  corner.title = count
    ? `最高：${MEDAL_LABEL[summary.highest_level] || "—"}，共 ${count} 枚奖牌`
    : "暂无已通过奖项";
}

// 把「已通过证书」与「洛谷公开赛成绩」统一成一条成果时间线
function collectAchievements() {
  const certs = (_myAwards || [])
    .filter(a => a.status === "approved")
    .map(a => ({
      key: `cert-${a.id}`,
      title: a.award_label || a.title || "竞赛奖项",
      level: a.level,
      stars: a.stars,
      date: a.award_date || "",
      points: pointsOfAchievement(a),
      source: "certificate",
      detail: a.note || "",
      certificate: a.certificate || "",
    }));
  const contests = (_luoguAchievements || []).map(a => ({
    key: `luogu-${a.id}`,
    title: a.contest_name || "洛谷公开赛",
    level: a.level,
    stars: a.stars,
    date: a.contest_date || "",
    points: Number(a.points || 0),
    source: "luogu",
    detail: `Div.${a.division} · 第 ${a.rank} / ${a.participant_count || "?"} 名 · ${a.score || 0} 分`,
    certificate: "",
  }));
  return [...certs, ...contests].sort(
    (a, b) => (b.date || "").localeCompare(a.date || "") || b.points - a.points
  );
}

function monthLabel(month) {
  if (!/^\d{4}-\d{2}$/.test(month)) return month || "未注明日期";
  const [y, m] = month.split("-");
  return `${y} 年 ${Number(m)} 月`;
}

function monthDiff(a, b) {
  if (!/^\d{4}-\d{2}$/.test(a) || !/^\d{4}-\d{2}$/.test(b)) return 0;
  const [ay, am] = a.split("-").map(Number);
  const [by, bm] = b.split("-").map(Number);
  return Math.abs((by * 12 + bm) - (ay * 12 + am)) + 1;
}

function renderAchievements() {
  const items = collectAchievements();
  renderAwardWall(items);
  renderAwardPodium(items);
}

// 成果墙：蛇形时间线——严格按时间从早到晚，逐行左右折返，越往后越接近现在
let _snakeItems = [];
let _snakePerRow = 0;
let _snakeObserver = null;

// 每行放几项：宽屏（成果墙独占整行）3 列，中屏 2 列，窄屏 1 列
function snakePerRow(width) {
  if (width >= 900) return 3;
  if (width >= 560) return 2;
  return 1;
}

function renderAwardWall(items) {
  const wall = $("#awardWall");
  if (!wall) return;
  const certCount = items.filter(a => a.source === "certificate").length;
  const contestCount = items.filter(a => a.source === "luogu").length;
  const dates = items.map(a => a.date).filter(d => /^\d{4}-\d{2}$/.test(d || "")).sort();
  const span = dates.length ? monthDiff(dates[0], dates[dates.length - 1]) : 0;
  const summary = $("#awardWallSummary");
  if (summary) {
    summary.textContent = `${items.length} 项成果 · 证书 ${certCount} · 公开赛 ${contestCount}` +
      (span > 1 ? ` · 跨越 ${span} 个月` : "");
  }
  if (!items.length) {
    _snakeItems = [];
    _snakePerRow = 0;
    wall.innerHTML = `<div class="hint">还没有成果记录。提交奖项并通过审批，或同步洛谷公开赛成绩后，这里会按时间呈现你的努力轨迹。</div>`;
    return;
  }
  // 时间从前到后：早 → 晚；无日期的排最后；同一天按分值从低到高
  _snakeItems = items.slice().sort((a, b) => {
    const da = /^\d{4}/.test(a.date || "") ? a.date : "9999-99-99";
    const db = /^\d{4}/.test(b.date || "") ? b.date : "9999-99-99";
    return da.localeCompare(db) || (a.points || 0) - (b.points || 0);
  });
  rebuildSnakeWall();
  ensureSnakeObserver();
}

function rebuildSnakeWall() {
  const wall = $("#awardWall");
  if (!wall || !_snakeItems.length) return;
  const perRow = snakePerRow(wall.clientWidth || 1000);
  _snakePerRow = perRow;
  const rows = [];
  for (let i = 0; i < _snakeItems.length; i += perRow) rows.push(_snakeItems.slice(i, i + perRow));
  const total = _snakeItems.length;
  let seq = 0;
  wall.innerHTML = `
    <div class="snake-wrap" id="snakeWrap" style="--cols:${perRow}">
      <svg class="snake-svg" id="snakeSvg" aria-hidden="true"></svg>
      ${rows.map((row, ri) => {
        const dirCls = ri % 2 ? "rtl" : "ltr";
        return `<div class="snake-row ${dirCls}${row.length < perRow ? " single" : ""}">
          ${row.map(a => {
            seq += 1;
            const flags = [];
            if (seq === 1) flags.push("起点");
            if (seq === total) flags.push("现在");
            return `<div class="snake-node">
              <div class="snake-dot-wrap">
                <div class="snake-dot medal-${esc(a.level)}">${MEDAL_EMOJI[a.level] || "🏅"}</div>
              </div>
              <div class="snake-card">
                <div class="timeline-head">
                  <b>${esc(a.title)}</b>
                  <span class="medal-tag medal-${esc(a.level)}">${esc(ratingText(a))}</span>
                </div>
                <div class="timeline-meta">
                  ${flags.map(f => `<span class="snake-flag">${f}</span>`).join("")}
                  <span class="source-badge ${esc(a.source)}">${esc(SOURCE_LABEL[a.source] || a.source)}</span>
                  <span>${esc(a.date || "日期未填")}</span>
                  <span class="timeline-points">+${a.points}</span>
                </div>
                ${a.detail ? `<div class="sub">${esc(a.detail)}</div>` : ""}
                ${a.certificate ? `<a href="${esc(a.certificate)}" target="_blank" rel="noopener">查看证书</a>` : ""}
              </div>
            </div>`;
          }).join("")}
        </div>`;
      }).join("")}
    </div>`;
  requestAnimationFrame(() => requestAnimationFrame(drawSnakePath));
}

function ensureSnakeObserver() {
  const wall = $("#awardWall");
  if (!wall || typeof ResizeObserver === "undefined") return;
  if (_snakeObserver) _snakeObserver.disconnect();
  _snakeObserver = new ResizeObserver(() => {
    const width = wall.clientWidth;
    if (!width || !_snakeItems.length) return;
    if (snakePerRow(width) !== _snakePerRow) rebuildSnakeWall();
    else drawSnakePath();
  });
  _snakeObserver.observe(wall);
}

// 用一条 SVG 路径把所有奖牌圆点按时间顺序串起来，行尾自然折返到下一行
function drawSnakePath() {
  const wrap = $("#snakeWrap");
  const svg = $("#snakeSvg");
  if (!wrap || !svg) return;
  const wr = wrap.getBoundingClientRect();
  if (wr.width < 2 || wr.height < 2) return; // 所在标签页隐藏时跳过，显示后由 ResizeObserver 重绘
  const dots = Array.from(wrap.querySelectorAll(".snake-dot"));
  const pts = dots.map(d => {
    const r = d.getBoundingClientRect();
    return { x: r.left + r.width / 2 - wr.left, y: r.top + r.height / 2 - wr.top };
  });
  svg.setAttribute("width", Math.ceil(wr.width));
  svg.setAttribute("height", Math.ceil(wr.height));
  svg.setAttribute("viewBox", `0 0 ${wr.width} ${wr.height}`);
  if (pts.length < 2) { svg.innerHTML = ""; return; }
  const radius = 22;
  let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1], b = pts[i];
    if (Math.abs(a.y - b.y) < 1 || Math.abs(a.x - b.x) < 1) {
      d += ` L ${b.x.toFixed(1)} ${b.y.toFixed(1)}`;
      continue;
    }
    // 行尾向下、再横向折返，转角做成圆弧
    const dir = b.x > a.x ? 1 : -1;
    const r = Math.min(radius, Math.abs(b.y - a.y) / 2, Math.abs(b.x - a.x) / 2);
    d += ` L ${a.x.toFixed(1)} ${(b.y - r).toFixed(1)}`;
    d += ` Q ${a.x.toFixed(1)} ${b.y.toFixed(1)} ${(a.x + dir * r).toFixed(1)} ${b.y.toFixed(1)}`;
    d += ` L ${b.x.toFixed(1)} ${b.y.toFixed(1)}`;
  }
  svg.innerHTML = `<defs>
      <linearGradient id="snakeGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#60a5fa"/>
        <stop offset="55%" stop-color="#2563eb"/>
        <stop offset="100%" stop-color="#f59e0b"/>
      </linearGradient>
    </defs>
    <path class="snake-path-base" d="${d}"/>
    <path class="snake-path-line" d="${d}"/>
    <path class="snake-path-flow" d="${d}"/>`;
}

// 领奖台：全部成果（证书 + 公开赛）按评级取前三，不足则空置
function renderAwardPodium(items) {
  const podium = $("#awardPodium");
  if (!podium) return;
  const top = items.slice()
    .sort((a, b) => rankOf(b) - rankOf(a) || b.points - a.points || (b.date || "").localeCompare(a.date || ""))
    .slice(0, 3);
  const slots = [1, 0, 2]; // 视觉顺序：2 名、1 名、3 名
  podium.innerHTML = slots.map(pos => {
    const a = top[pos];
    if (!a) {
      return `<div class="podium-slot podium-${pos + 1} empty">
        <div class="podium-medal">—</div>
        <div class="podium-name">空置</div>
        <div class="podium-source">暂无成果</div>
        <div class="podium-base">${pos + 1}</div>
      </div>`;
    }
    return `<div class="podium-slot podium-${pos + 1} medal-${esc(a.level)}" title="${esc(a.title)}">
      <div class="podium-medal">${MEDAL_EMOJI[a.level] || "🏅"}<span class="podium-stars">${starsText(a.stars)}</span></div>
      <div class="podium-name">${esc(a.title)}</div>
      <div class="podium-source">${esc(SOURCE_LABEL[a.source] || a.source)} · ${esc(a.date || "日期未填")}</div>
      <div class="podium-base">${pos + 1}</div>
    </div>`;
  }).join("");
}

function renderAwardList(items) {
  const box = $("#awardList");
  if (!items.length) {
    box.innerHTML = `<div class="hint">还没有奖项记录，先在上方表单提交一条吧。</div>`;
    return;
  }
  box.innerHTML = items.map(a => {
    const stCls = a.status === "approved" ? "ok" : a.status === "rejected" ? "danger" : "warning";
    const cert = a.certificate ? `<a href="${esc(a.certificate)}" target="_blank" rel="noopener">查看证书</a>` : "";
    const actions = a.status === "approved"
      ? `<span class="hint-inline">已通过，不可自行修改</span>`
      : `<button class="mini" onclick="editAward(${a.id})">编辑</button><button class="mini danger" onclick="removeAward(${a.id})">删除</button>`;
    return `<div class="award-row">
      <div class="award-row-icon">${MEDAL_EMOJI[a.level] || "🏅"}</div>
      <div class="award-row-main">
        <div class="award-row-title">${esc(a.award_label || a.title)} <span class="tag ${stCls}">${esc(AWARD_STATUS[a.status] || a.status)}</span></div>
        <div class="sub">${esc(ratingText(a))} · ${esc(a.award_date || "日期未填")} ${cert}</div>
        ${a.note ? `<div class="sub">${esc(a.note)}</div>` : ""}
        ${a.review_note ? `<div class="sub">审批意见：${esc(a.review_note)}</div>` : ""}
      </div>
      <div class="award-row-actions">${actions}</div>
    </div>`;
  }).join("");
}

async function loadAwards() {
  const data = await api("/api/student/awards");
  if (!data.ok) return;
  _myAwards = data.items || [];
  renderHonorCorner(data.summary || {});
  renderAchievements();
  renderAwardList(_myAwards);
}

// ---------- 内容评分与洛谷公开赛 ----------
async function loadContentScore() {
  const data = await api("/api/student/content-score");
  if (!data.ok) return;
  $("#contentScoreTotal").textContent = `${data.total} 分`;
  const b = data.breakdown || {};
  $("#contentScoreBreakdown").innerHTML = [
    ["已认证证书", b.certificates || 0],
    ["组内比赛名次", b.group_contests || 0],
    ["洛谷公开赛", b.luogu_contests || 0],
  ].map(([label, value]) => `<div class="score-item"><span>${esc(label)}</span><b>${value}</b></div>`).join("");
  _luoguAchievements = data.luogu_contests || [];
  renderLuoguContests(_luoguAchievements);
  renderAchievements();
}

function renderLuoguContests(items) {
  const box = $("#luoguContestList");
  if (!box) return;
  $("#luoguContestCount").textContent = `共 ${items.length} 条`;
  if (!items.length) {
    box.innerHTML = `<div class="hint">暂无记录。点击下方按钮从洛谷同步。</div>`;
    return;
  }
  box.innerHTML = items.map(a => {
    const rank = a.rank > 0 ? `第 ${a.rank} / ${a.participant_count || "?"} 名` : "未参赛 / 0 分";
    return `<div class="luogu-contest-row">
      <div class="luogu-contest-main">
        <b>${esc(a.contest_name)}</b>
        <div class="sub">Div.${a.division} · ${esc(rank)} · ${esc(a.contest_date || "日期未记录")}${a.score ? ` · ${a.score} 分` : ""}</div>
      </div>
      <span class="medal-tag medal-${esc(a.level)}">${MEDAL_EMOJI[a.level] || "🏅"} ${esc(MEDAL_LABEL[a.level] || a.level)}${"★".repeat(a.stars || 1)}</span>
      <span class="score-chip">+${a.points}</span>
    </div>`;
  }).join("");
}

function currentActivity() {
  return _awardOptions ? _awardOptions.competitions.find(c => c.key === $("#awardActivity").value) : null;
}

function updateAwardOptionsUI() {
  const comp = currentActivity();
  const other = $("#awardActivity").value === (_awardOptions ? _awardOptions.other_key : "__other__");
  $("#activityNote").textContent = comp ? (comp.note || "") : "";
  $("#otherFields").classList.toggle("hidden", !other);
  const keySel = $("#awardKey");
  if (other) {
    keySel.innerHTML = `<option value="">其他竞赛无需选择</option>`;
    const ca = $("#awardCustomAward");
    if (ca.options.length <= 1) {
      ca.innerHTML = `<option value="">请选择</option>` +
        (_awardOptions.other_awards || []).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    }
    $("#awardRatingPreview").textContent = "其他竞赛的等级由管理员审批时确定";
    return;
  }
  if (!comp) {
    keySel.innerHTML = `<option value="">请先选择竞赛活动</option>`;
    $("#awardRatingPreview").textContent = "选择活动与奖项后，系统自动显示评级";
    return;
  }
  keySel.innerHTML = `<option value="">请选择具体奖项</option>` +
    comp.awards.map(a => `<option value="${esc(a.key)}">${esc(a.label)}</option>`).join("");
  updateRatingPreview();
}

function updateRatingPreview() {
  const comp = currentActivity();
  const key = $("#awardKey").value;
  if (!comp || !key) {
    $("#awardRatingPreview").textContent = "选择活动与奖项后，系统自动显示评级";
    return;
  }
  const aw = comp.awards.find(a => a.key === key);
  if (!aw) return;
  $("#awardRatingPreview").innerHTML =
    `系统自动评级：<span class="medal-tag medal-${esc(aw.level)}">${esc(MEDAL_LABEL[aw.level])} ${"★".repeat(aw.stars)}</span>`;
}

async function loadAwardOptions() {
  if (_awardOptions) return;
  _awardOptions = await api("/api/student/awards/options");
  $("#awardActivity").innerHTML = `<option value="">请选择竞赛活动</option>` +
    _awardOptions.competitions.map(c => `<option value="${esc(c.key)}">${esc(c.label)}</option>`).join("");
}

function resetAwardForm() {
  $("#awardId").value = "";
  $("#awardActivity").value = "";
  $("#awardKey").value = "";
  $("#awardCustomName").value = "";
  $("#awardCustomAward").value = "";
  $("#awardDate").value = "";
  $("#awardCert").value = "";
  $("#awardNote").value = "";
  $("#awardSubmitBtn").textContent = "提交审批";
  updateAwardOptionsUI();
}

function editAward(id) {
  const a = _myAwards.find(x => x.id === id);
  if (!a) return;
  $("#awardId").value = String(a.id);
  $("#awardActivity").value = a.activity || "";
  updateAwardOptionsUI();
  $("#awardKey").value = a.award_key || "";
  $("#awardCustomName").value = a.custom_name || "";
  $("#awardCustomAward").value = a.custom_award || "";
  updateRatingPreview();
  $("#awardDate").value = a.award_date || "";
  $("#awardNote").value = a.note || "";
  $("#awardCert").value = "";
  $("#awardSubmitBtn").textContent = "保存并重新提交";
  $("#awardForm").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function removeAward(id) {
  if (!confirm("确认删除这条奖项记录？")) return;
  const data = await api(`/api/student/awards/${id}`, { method: "DELETE" });
  toast(data.message || "已删除");
  loadAwards();
}

function bindAwardForm() {
  $("#awardActivity").addEventListener("change", updateAwardOptionsUI);
  $("#awardKey").addEventListener("change", updateRatingPreview);
  $("#awardForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("#awardId").value;
    const form = new FormData();
    form.append("activity", $("#awardActivity").value);
    form.append("award_key", $("#awardKey").value);
    form.append("custom_name", $("#awardCustomName").value.trim());
    form.append("custom_award", $("#awardCustomAward").value);
    form.append("award_date", $("#awardDate").value || "");
    form.append("note", $("#awardNote").value || "");
    const file = $("#awardCert").files[0];
    if (file) form.append("certificate", file);
    const data = await api(
      id ? `/api/student/awards/${id}` : "/api/student/awards",
      { method: id ? "PUT" : "POST", body: form }
    );
    toast(data.message || (id ? "已保存" : "已提交"));
    if (data.ok) { resetAwardForm(); loadAwards(); }
  });
  $("#resetAwardForm").addEventListener("click", resetAwardForm);
}

// ---------- 初始化 ----------
async function init() {
  ME = await api("/api/student/me");
  if (!ME.ok) return;
  $("#studentName").textContent = ME.student.name || ME.username;
  $("#studentMeta").textContent = `${ME.student.grade || "待确定"} ${ME.student.class_name || ""}`;
  $("#studentBadge").textContent = ME.username;
  $("#logoutStudent").addEventListener("click", async () => {
    await api("/api/student/logout", { method: "POST" });
    location.href = "/login";
  });

  if (ME.needs_setup !== IS_SETUP) {
    location.href = ME.needs_setup ? "/student/setup" : "/student";
    return;
  }

  if (IS_SETUP) {
    $("#setupView").classList.remove("hidden");
    $("#studentNav").classList.add("hidden");
    $$(".page").forEach(p => p.classList.add("hidden"));
    $("#setupName").value = ME.student.name || "";
    if (ME.student.grade && ME.student.grade !== "待确定") {
      setSelectValue($("#setupGrade"), ME.student.grade);
    }
    if (ME.student.class_name && ME.student.class_name !== "待确定") {
      setSelectValue($("#setupClass"), ME.student.class_name);
    }
    $("#setupOldPwd").placeholder = `初始密码：${ME.username}`;
    bindSetup();
    return;
  }

  fillInfo();
  bindInfo();
  bindCompleted();
  bindAwardForm();
  const bindLuoguSync = (id, scope) => {
    const btn = $(id);
    if (!btn) return;
    const label = btn.textContent;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "同步中…";
      try {
        const data = await api(`/api/student/luogu-contests/sync?scope=${encodeURIComponent(scope)}`, { method: "POST" });
        toast(data.ok ? `同步完成，新增 ${data.created || 0} 条、重扫 ${data.updated || 0} 条` : (data.detail || "同步失败"));
        await loadContentScore();
      } catch (e) {
        toast(e.message || "同步失败");
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    });
  };
  bindLuoguSync("#syncLuoguMonth", "month");
  bindLuoguSync("#syncLuogu3Months", "quarter");
  bindLuoguSync("#syncLuoguYear", "year");
  bindLuoguSync("#syncLuogu3Years", "3years");
  await loadAwardOptions();
  resetAwardForm();
  loadAwards();
  $$("#studentNav .nav-btn").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
  showTab("info");
  CURRENT_MONTH = currentMonth();
  loadProfile();
  loadCompleted(CURRENT_MONTH);
}

init();
