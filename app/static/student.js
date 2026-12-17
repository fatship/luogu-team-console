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
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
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
  $$("#studentNav .nav-btn").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
  showTab("info");
  CURRENT_MONTH = currentMonth();
  loadProfile();
  loadCompleted(CURRENT_MONTH);
}

init();
