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
  if (!res.ok && data.ok === undefined) {
    return { ...data, ok: false, message: data.detail || data.message || "请求失败" };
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
  if (tab === "info") loadParentAccounts();
  if (tab === "completed") loadCompleted(CURRENT_MONTH);
  if (tab === "notes") loadNotes();
  if (tab === "note-show") { if (!_notesData) loadNotes(); else renderShowNotes(); }
  if (tab === "apply" || tab === "awards") loadAwards();
  if (tab === "awards") loadContentScore();
  if (tab === "activities") loadStudentActivities(false);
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

function renderStudentPhoto(photo) {
  const url = photo || "";
  const preview = $("#infoPhotoPreview");
  const avatar = $("#studentAvatar");
  if (preview) {
    preview.innerHTML = url
      ? `<img src="${esc(url)}" alt="学生展示照片" />`
      : "📷";
    preview.classList.toggle("has-photo", !!url);
  }
  if (avatar) {
    avatar.innerHTML = url
      ? `<img src="${esc(url)}" alt="学生展示照片" />`
      : "🎓";
    avatar.classList.toggle("has-photo", !!url);
  }
  const removeBtn = $("#infoPhotoRemove");
  if (removeBtn) removeBtn.classList.toggle("hidden", !url);
}

function fillInfo() {
  const s = ME.student;
  $("#infoName").value = s.name || "";
  $("#infoGrade").value = s.grade || "待确定";
  setSelectValue($("#infoClass"), s.class_name || "待确定");
  $("#infoNotes").value = s.notes || "";
  renderStudentPhoto(s.photo);
}

function bindInfo() {
  const photoErr = $("#infoPhotoError");
  const showPhotoErr = (msg) => {
    if (!photoErr) return;
    if (!msg) { photoErr.classList.add("hidden"); return; }
    photoErr.textContent = msg;
    photoErr.classList.remove("hidden");
  };

  $("#infoPhotoBtn").addEventListener("click", async () => {
    const file = $("#infoPhoto").files[0];
    if (!file) { showPhotoErr("请先选择照片文件"); return; }
    if (file.size > 5 * 1024 * 1024) { showPhotoErr("照片不能超过 5MB"); return; }
    showPhotoErr("");
    const form = new FormData();
    form.append("photo", file);
    const btn = $("#infoPhotoBtn");
    btn.disabled = true;
    let data;
    try {
      data = await api("/api/student/photo", { method: "POST", body: form });
    } finally {
      btn.disabled = false;
    }
    if (data.ok) {
      ME.student.photo = data.photo || "";
      renderStudentPhoto(ME.student.photo);
      $("#infoPhoto").value = "";
      toast(data.message || "照片已更新");
    } else {
      showPhotoErr(data.detail || data.message || "上传失败");
    }
  });

  $("#infoPhotoRemove").addEventListener("click", async () => {
    if (!confirm("确认移除展示照片？")) return;
    const data = await api("/api/student/photo", { method: "DELETE" });
    if (data.ok) {
      ME.student.photo = "";
      renderStudentPhoto("");
      $("#infoPhoto").value = "";
      showPhotoErr("");
      toast(data.message || "照片已移除");
    } else {
      showPhotoErr(data.detail || data.message || "移除失败");
    }
  });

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

async function syncPractice() {
  const btn = $("#syncPracticeBtn");
  if (!btn || btn.disabled) return;
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ 同步中…";
  try {
    const data = await api("/api/student/question-notes/sync", { method: "POST" });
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

function bindCompleted() {
  $("#prevMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH, -1)));
  $("#nextMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH, 1)));
  $("#toggleDifficulty").addEventListener("click", toggleDifficulty);
  $("#syncPracticeBtn")?.addEventListener("click", syncPractice);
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
                ${a.certificate ? `<img class="cert-inline-thumb" src="${esc(a.certificate)}" loading="lazy" data-cert-url="${esc(a.certificate)}" alt="已通过审核的证书" title="点击放大查看" /><a href="${esc(a.certificate)}" target="_blank" rel="noopener">查看证书原图</a>` : ""}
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

// ---------- 我的荣誉证书（v0.19.0） ----------
// 与教师端证书墙共用同一套竞赛活动分类顺序
const CERT_CATEGORY_ORDER = [
  "csp_j", "csp_s", "gesp", "noip", "noi", "noi_camp",
  "noi_team", "girls", "apio", "ioi", "other",
];

function openStudentLightbox(url) {
  if (!url) return;
  $("#studentLightboxImg").src = url;
  $("#studentImageLightbox").classList.remove("hidden");
}

function closeStudentLightbox() {
  $("#studentImageLightbox").classList.add("hidden");
  $("#studentLightboxImg").removeAttribute("src");
}

function bindHonorCertificates() {
  $("#honorCertLevel")?.addEventListener("change", renderHonorCertificates);
  const bindZoom = (id) => {
    $(id)?.addEventListener("click", (e) => {
      const t = e.target.closest("[data-cert-url]");
      if (t && !e.target.closest("a")) openStudentLightbox(t.getAttribute("data-cert-url"));
    });
  };
  bindZoom("#honorCertGallery");
  bindZoom("#awardWall");
  $("#studentImageLightbox")?.addEventListener("click", closeStudentLightbox);
  $("#studentLightboxClose")?.addEventListener("click", (e) => { e.stopPropagation(); closeStudentLightbox(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#studentImageLightbox").classList.contains("hidden")) closeStudentLightbox();
  });
}

function myApprovedCerts() {
  return (_myAwards || []).filter(a => a.status === "approved" && a.certificate);
}

function renderHonorCertificates() {
  const box = $("#honorCertGallery");
  if (!box) return;
  const all = myApprovedCerts();
  const level = $("#honorCertLevel") ? $("#honorCertLevel").value : "";
  const cats = new Set(all.map(a => a.category_key || "other"));
  $("#honorCertSummary").textContent = `${all.length} 张证书 · ${cats.size} 个竞赛类别`;
  const note = $("#honorCertNote");
  if (!all.length) {
    note.classList.add("hidden");
    box.innerHTML = `<div class="hint">还没有已通过的证书。到「奖项申报」上传证书，老师审核通过后，你的荣誉会按竞赛分类陈列在这里。</div>`;
    return;
  }
  const best = all.slice().sort((a, b) => rankOf(b) - rankOf(a))[0];
  note.classList.remove("hidden");
  note.innerHTML = `<b>🏅 已收获 ${all.length} 张荣誉证书</b>`
    + `<span>最高荣誉 ${esc(MEDAL_EMOJI[best.level] || "🏅")} ${esc(ratingText(best))}</span>`
    + `<span>覆盖 ${cats.size} 个竞赛类别</span>`;
  const shown = level ? all.filter(a => a.level === level) : all;
  if (!shown.length) {
    box.innerHTML = `<div class="hint">该等级下暂无证书，可切换到「全部等级」查看。</div>`;
    return;
  }
  const buckets = new Map();
  for (const a of shown) {
    const key = a.category_key || "other";
    if (!buckets.has(key)) buckets.set(key, { label: a.category_label || "其他竞赛", items: [] });
    buckets.get(key).items.push(a);
  }
  const order = (k) => {
    const i = CERT_CATEGORY_ORDER.indexOf(k);
    return i < 0 ? 999 : i;
  };
  const groups = [...buckets.entries()].sort((x, y) => order(x[0]) - order(y[0]));
  box.innerHTML = groups.map(([, g]) => {
    g.items.sort((a, b) => rankOf(b) - rankOf(a) || (b.award_date || "").localeCompare(a.award_date || ""));
    return `<div class="cert-group">
      <div class="cert-group-head"><b>${esc(g.label)}</b><span class="tag info">${g.items.length} 张</span></div>
      <div class="cert-grid">${g.items.map(honorCertCard).join("")}</div>
    </div>`;
  }).join("");
}

function honorCertCard(a) {
  const url = a.certificate;
  return `<div class="cert-card">
    <div class="cert-thumb-wrap" data-cert-url="${esc(url)}" title="点击放大查看证书">
      <img class="cert-thumb" src="${esc(url)}" loading="lazy" alt="${esc(a.award_label || "荣誉证书")}" />
      <span class="cert-zoom">放大查看</span>
    </div>
    <div class="cert-card-body">
      <div class="cert-card-title">${esc(a.award_label || a.title || "竞赛奖项")} <span class="medal-tag medal-${esc(a.level)}">${esc(ratingText(a))}</span></div>
      <div class="cert-card-award">${esc(a.activity_label || "其他竞赛")}</div>
      <div class="sub">${esc(a.award_date || "日期未填")}${a.reviewed_by ? " · 由 " + esc(a.reviewed_by) + " 审核通过" : ""}</div>
      <a class="cert-original" href="${esc(url)}" target="_blank" rel="noopener">查看原图 ↗</a>
    </div>
  </div>`;
}

async function loadAwards() {
  const data = await api("/api/student/awards");
  if (!data.ok) return;
  _myAwards = data.items || [];
  renderHonorCorner(data.summary || {});
  renderHonorCertificates();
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
  const act = $("#awardActivity").value;
  const other = act === (_awardOptions ? _awardOptions.other_key : "__other__");
  const cspRound = act === "csp_j" || act === "csp_s";
  $("#cspRoundWarning").classList.toggle("hidden", !cspRound);
  if (!cspRound) $("#awardSecondRoundConfirm").checked = false;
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
  $("#awardSecondRoundConfirm").checked = false;
  $("#awardSubmitBtn").textContent = "提交审批";
  if ($("#awardCertHint")) $("#awardCertHint").textContent = "请上传 jpg / png / webp / gif 格式的证书图片，不超过 5MB；驳回后重新提交时若不更换证书，将沿用原证书。";
  updateAwardOptionsUI();
}

function editAward(id) {
  const a = _myAwards.find(x => x.id === id);
  if (!a) return;
  $("#awardId").value = String(a.id);
  $("#awardActivity").value = a.activity || "";
  updateAwardOptionsUI();
  $("#awardSecondRoundConfirm").checked = !!a.second_round_confirmed;
  $("#awardKey").value = a.award_key || "";
  $("#awardCustomName").value = a.custom_name || "";
  $("#awardCustomAward").value = a.custom_award || "";
  updateRatingPreview();
  $("#awardDate").value = a.award_date || "";
  $("#awardNote").value = a.note || "";
  $("#awardCert").value = "";
  $("#awardSubmitBtn").textContent = "保存并重新提交";
  if ($("#awardCertHint")) {
    $("#awardCertHint").textContent = a.certificate
      ? "已上传证书（可点击查看）。若不需更换，可直接重新提交；如需更换请选择新图片。"
      : "此记录缺少证书，请上传 jpg / png / webp / gif 格式的证书图片（不超过 5MB）。";
  }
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
    const existing = id ? (_myAwards.find(x => x.id === Number(id)) || null) : null;
    if (!file && !(existing && existing.certificate)) {
      toast("请上传证书图片");
      $("#awardCert").focus();
      return;
    }
    if (file) form.append("certificate", file);
    if ($("#awardActivity").value === "csp_j" || $("#awardActivity").value === "csp_s") {
      if (!$("#awardSecondRoundConfirm").checked) {
        toast("CSP-J / CSP-S 只认可第二轮成绩，请先勾选确认证书为第二轮");
        $("#awardSecondRoundConfirm").focus();
        return;
      }
      form.append("second_round_confirmed", "1");
    }
    $("#awardSubmitBtn").disabled = true;
    let data;
    try {
      data = await api(
        id ? `/api/student/awards/${id}` : "/api/student/awards",
        { method: id ? "PUT" : "POST", body: form }
      );
    } finally {
      $("#awardSubmitBtn").disabled = false;
    }
    toast(data.message || (data.ok ? (id ? "已保存" : "已提交") : "提交失败"));
    if (data.ok) { resetAwardForm(); loadAwards(); }
  });
  $("#resetAwardForm").addEventListener("click", resetAwardForm);
}

// ---------- 初始化 ----------
// ---------- 题目分类（个人题目知识库） ----------
let _notesData = null;
let _noteCatFilter = 0;       // 0 = 全部
let _noteSearch = "";
let _noteModalMode = "add";   // add | edit
let _noteEditId = null;
let _algTreeData = null;      // 洛谷官方算法分类图
let _algTreeOpen = false;
let _algActiveRoot = null;    // 当前选中的官方大类
let _algSearch = "";          // 算法分类图搜索词
let _algSelected = new Set(); // 待加入的算法名称
let _notePickPrefix = "P";    // 选题 Tab: P / B / other
let _notePickPage = 1;
let _notePickKeyword = "";
let _notePickPid = null;      // 当前选中的题目 pid
let _notePickTags = [];       // 当前选中题目的洛谷官方分类标签
let _noteCodeEditingId = null; // 编辑模式下正在修改的代码版本 id
let _noteCodePid = "";        // 当前弹窗对应题号（用于从洛谷提交选择代码）

const NOTE_CODE_LANGS = [
  ["cpp", "C++"], ["c", "C"], ["python", "Python"], ["java", "Java"],
  ["pascal", "Pascal"], ["rust", "Rust"], ["other", "其他"],
];

function noteLangLabel(lang) {
  const hit = NOTE_CODE_LANGS.find(x => x[0] === lang);
  return hit ? hit[1] : (lang || "C++");
}

function noteCodeListHtml(codes, editable = false, openFirst = true) {
  const list = codes || [];
  if (!list.length) {
    return editable
      ? '<div class="hint note-code-empty">还没有保存代码版本，可在下方粘贴代码或「从文件导入」。</div>'
      : "";
  }
  return `<div class="note-code-list ${editable ? "editable" : "readonly"}">
    <div class="note-code-section-head">💻 代码版本（${list.length}）</div>
    ${list.map((c, idx) => `
      <details class="note-code-item" ${openFirst && idx === 0 ? "open" : ""}>
        <summary>
          <span class="note-code-ver">v${c.version_no}</span>
          <span class="note-code-lang">${esc(noteLangLabel(c.language))}</span>
          ${c.label ? `<span class="note-code-label-text">${esc(c.label)}</span>` : ""}
          ${editable ? `<span class="note-code-btns">
            <button class="mini" type="button" data-code-edit="${c.id}">✎ 编辑</button>
            <button class="mini danger" type="button" data-code-del="${c.id}">删除</button>
          </span>` : ""}
        </summary>
        <pre class="note-code-pre"><code>${esc(c.code)}</code></pre>
      </details>`).join("")}
  </div>`;
}

function noteFeelEditorHtml(val = "") {
  return `<div class="md-editor">
    <div class="md-toolbar">
      <button class="mini" type="button" data-md="bold" title="加粗">B</button>
      <button class="mini" type="button" data-md="italic" title="斜体"><i>I</i></button>
      <button class="mini" type="button" data-md="code" title="行内代码">&lt;/&gt;</button>
      <button class="mini" type="button" data-md="fence" title="代码块">代码块</button>
      <button class="mini" type="button" data-md="list" title="无序列表">列表</button>
      <button class="mini" type="button" data-md="preview" title="切换 Markdown 预览">👁 预览</button>
      <span class="hint-inline">支持 Markdown</span>
    </div>
    <textarea id="noteText" class="note-textarea note-feel-textarea" placeholder="请写下思路、卡点、易错处与收获…（支持 Markdown）">${val}</textarea>
    <div id="noteMdPreview" class="md-body note-md-preview hidden"></div>
  </div>`;
}

function bindNoteFeelEditor() {
  const ta = $("#noteText");
  if (!ta) return;
  const preview = $("#noteMdPreview");
  const wrapAround = (before, after = before, placeholder = "文字") => {
    const a = ta.selectionStart, b = ta.selectionEnd;
    const selected = ta.value.slice(a, b) || placeholder;
    ta.value = ta.value.slice(0, a) + before + selected + after + ta.value.slice(b);
    ta.focus();
    ta.setSelectionRange(a + before.length, a + before.length + selected.length);
  };
  const insertLine = (prefix) => {
    const a = ta.selectionStart;
    const start = ta.value.lastIndexOf("\n", a - 1) + 1;
    ta.value = ta.value.slice(0, start) + prefix + ta.value.slice(start);
    ta.focus();
    ta.setSelectionRange(a + prefix.length, a + prefix.length);
  };
  $$(".md-toolbar [data-md]").forEach(btn => btn.addEventListener("click", () => {
    const kind = btn.dataset.md;
    if (kind === "preview") {
      const show = preview.classList.contains("hidden");
      if (show) preview.innerHTML = window.renderMarkdown(ta.value) || '<span class="hint">（还没有内容）</span>';
      preview.classList.toggle("hidden", !show);
      btn.classList.toggle("active", show);
      ta.classList.toggle("hidden", show);
      return;
    }
    if (kind === "bold") wrapAround("**");
    else if (kind === "italic") wrapAround("*");
    else if (kind === "code") wrapAround("`");
    else if (kind === "fence") wrapAround("```\n", "\n```", "在此粘贴代码或片段");
    else if (kind === "list") insertLine("- ");
    if (!preview.classList.contains("hidden")) {
      preview.innerHTML = window.renderMarkdown(ta.value) || '<span class="hint">（还没有内容）</span>';
    }
  }));
}

function noteCodeFormHtml(withSubmit = true) {
  const opts = NOTE_CODE_LANGS.map(([v, label]) =>
    `<option value="${v}" ${v === "cpp" ? "selected" : ""}>${label}</option>`).join("");
  return `<div class="note-code-form">
    <div class="note-code-form-row">
      <select id="codeLang" class="note-code-select">${opts}</select>
      <input id="codeLabel" class="note-code-label" maxlength="60" placeholder="版本备注（如：前缀和优化 / 第一版暴力）" />
      <input type="file" id="codeFile" class="hidden" accept=".cpp,.cc,.c,.h,.hpp,.py,.java,.pas,.txt,.md" />
      <button class="mini" id="codeImportBtn" type="button">📂 从文件导入</button>
      <button class="mini" id="luoguSubmitBtn" type="button">🌐 从洛谷提交选择</button>
    </div>
    <div id="luoguSubmitBox" class="luogu-submit-box hidden"></div>
    <textarea id="codeText" class="note-code-textarea" placeholder="粘贴代码、从文件导入，或点「从洛谷提交选择」直接取回源码…"></textarea>
    <div class="note-code-form-actions">
      ${withSubmit ? '<button class="mini primary" id="codeSubmitBtn" type="button">＋ 添加此版本</button>' : ""}
      <button class="mini hidden" id="codeCancelEditBtn" type="button">取消编辑</button>
      <span class="hint-inline" id="codeFormMsg"></span>
    </div>
  </div>`;
}

function resetNoteCodeForm() {
  _noteCodeEditingId = null;
  const lang = $("#codeLang"), label = $("#codeLabel"), text = $("#codeText");
  if (lang) lang.value = "cpp";
  if (label) label.value = "";
  if (text) text.value = "";
  const btn = $("#codeSubmitBtn");
  if (btn) btn.textContent = "＋ 添加此版本";
  $("#codeCancelEditBtn")?.classList.add("hidden");
  if ($("#codeFormMsg")) $("#codeFormMsg").textContent = "";
  $("#luoguSubmitBox")?.classList.add("hidden");
}

function bindNoteCodeForm(archiveId, onChanged) {
  $("#codeImportBtn")?.addEventListener("click", () => $("#codeFile")?.click());
  $("#codeFile")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (f.size > 400000) { toast("文件过大（最多约 20 万字符）"); e.target.value = ""; return; }
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || "");
      const ta = $("#codeText");
      if (ta) ta.value = text;
      if ($("#codeLabel") && !$("#codeLabel").value.trim()) {
        $("#codeLabel").value = f.name.replace(/\.[^.]+$/, "").slice(0, 60);
      }
      const ext = (f.name.split(".").pop() || "").toLowerCase();
      const map = { cpp: "cpp", cc: "cpp", c: "c", h: "cpp", hpp: "cpp", py: "python", java: "java", pas: "pascal", rs: "rust" };
      if (map[ext] && $("#codeLang")) $("#codeLang").value = map[ext];
      if ($("#codeFormMsg")) $("#codeFormMsg").textContent = `已导入 ${f.name}（${text.length} 字符），请核对后保存`;
    };
    reader.readAsText(f, "utf-8");
    e.target.value = "";
  });

  // 从该生洛谷有效提交（AC/满分）中直接选取源码
  $("#luoguSubmitBtn")?.addEventListener("click", async () => {
    const box = $("#luoguSubmitBox");
    if (!box) return;
    if (!box.classList.contains("hidden")) { box.classList.add("hidden"); return; }
    const pid = _noteCodePid;
    if (!pid) { toast("请先选择题目，再从洛谷提交中选择代码"); return; }
    box.classList.remove("hidden");
    box.innerHTML = '<div class="hint">正在读取洛谷有效提交…</div>';
    const data = await api("/api/student/question-notes/luogu-submissions?pid=" + encodeURIComponent(pid));
    if (!data.ok) {
      box.innerHTML = `<div class="hint">${esc(data.detail || data.message || "获取失败")}</div>`;
      return;
    }
    const items = data.items || [];
    if (!items.length) {
      box.innerHTML = '<div class="hint">暂无该题的 AC / 满分提交记录，可先点「更新我的完成题目」同步，或直接粘贴代码。</div>';
      return;
    }
    box.innerHTML = '<div class="hint-inline">选一条提交自动取回源码并填入下方，可修改备注后再保存为代码版本：</div>'
      + items.map(it => `
        <div class="luogu-submit-row" data-rid="${it.record_id}">
          <span class="luogu-submit-rid">#${it.record_id}</span>
          <span class="luogu-submit-lang">${esc(noteLangLabel(it.language))}</span>
          <span>${esc(it.status_text || "通过")}${it.score ? ' · ' + it.score + ' 分' : ''}</span>
          <span class="luogu-submit-time">${esc(String(it.submit_time || "").slice(0, 16).replace("T", " "))}</span>
        </div>`).join("");
    box.querySelectorAll("[data-rid]").forEach(row => row.addEventListener("click", async () => {
      const rid = Number(row.dataset.rid);
      const codeData = await api(
        `/api/student/question-notes/luogu-submissions/${rid}/code?pid=${encodeURIComponent(pid)}`
      );
      if (!codeData.ok) { toast(codeData.detail || codeData.message || "获取源码失败"); return; }
      const ta = $("#codeText");
      if (ta) ta.value = codeData.code;
      if (codeData.language && $("#codeLang")) $("#codeLang").value = codeData.language;
      if ($("#codeLabel")) {
        const t = String(items.find(x => x.record_id === rid)?.submit_time || "").slice(5, 16).replace("T", " ");
        $("#codeLabel").value = `洛谷提交 #${rid}${t ? ' · ' + t : ''}`.slice(0, 60);
      }
      box.classList.add("hidden");
      if ($("#codeFormMsg")) $("#codeFormMsg").textContent = `已取回洛谷提交 #${rid} 源码，确认后可保存`;
      toast("已填入洛谷提交源码");
    }));
  });

  if (!archiveId) return; // 添加模式：代码随归档一起提交

  const payloadOf = () => ({
    label: ($("#codeLabel")?.value || "").trim(),
    language: $("#codeLang")?.value || "cpp",
    code: ($("#codeText")?.value || "").trim(),
  });

  $("#codeSubmitBtn")?.addEventListener("click", async () => {
    const payload = payloadOf();
    if (!payload.code) { toast("请先粘贴代码或从文件导入"); return; }
    if (payload.code.length > 200000) { toast("代码过长（最多 20 万字符）"); return; }
    const editing = _noteCodeEditingId;
    const url = editing
      ? `/api/student/question-notes/archives/${archiveId}/codes/${editing}`
      : `/api/student/question-notes/archives/${archiveId}/codes`;
    const data = await api(url, { method: editing ? "PUT" : "POST", body: JSON.stringify(payload) });
    if (!data.ok) { toast(data.detail || data.message || "保存失败"); return; }
    toast(editing ? "代码版本已更新" : `已添加 v${data.version_no}`);
    resetNoteCodeForm();
    await onChanged();
  });

  $("#codeCancelEditBtn")?.addEventListener("click", resetNoteCodeForm);
  $$("[data-code-edit]").forEach(b => b.addEventListener("click", () => {
    const cid = Number(b.dataset.codeEdit);
    const a = (_notesData?.archives || []).find(x => x.id === archiveId);
    const c = (a?.codes || []).find(x => x.id === cid);
    if (!c) return;
    _noteCodeEditingId = cid;
    $("#codeLang").value = c.language || "cpp";
    $("#codeLabel").value = c.label || "";
    $("#codeText").value = c.code || "";
    $("#codeSubmitBtn").textContent = `💾 保存 v${c.version_no} 修改`;
    $("#codeCancelEditBtn").classList.remove("hidden");
    $("#codeFormMsg").textContent = `正在编辑 v${c.version_no}`;
    $("#codeText").focus();
  }));
  $$("[data-code-del]").forEach(b => b.addEventListener("click", async () => {
    const cid = Number(b.dataset.codeDel);
    if (!confirm("确定删除这个代码版本吗？其余版本会保留，版本号不重排。")) return;
    const data = await api(`/api/student/question-notes/archives/${archiveId}/codes/${cid}`, { method: "DELETE" });
    if (!data.ok) { toast(data.detail || "删除失败"); return; }
    toast("代码版本已删除");
    resetNoteCodeForm();
    await onChanged();
  }));
}

async function loadNotes() {
  const [data, tree] = await Promise.all([
    api("/api/student/question-notes"),
    api("/api/student/question-notes/algorithm-tree"),
  ]);
  if (!data.ok) { toast(data.message || "加载失败"); return; }
  _notesData = data;
  if (tree.ok) _algTreeData = tree;
  renderNoteTemplates();
  renderNoteCategories();
  renderNoteArchives();
  renderShowNotes();
  if (_algTreeOpen) renderAlgTree();
}

// 洛谷官方算法分类图：左侧大类列表 + 右侧算法标签网格
function algFilteredRoots() {
  const roots = _algTreeData?.tree || [];
  const q = _algSearch.trim().toLowerCase();
  if (!q) return roots;
  return roots.filter(r =>
    r.name.toLowerCase().includes(q) ||
    (r.children || []).some(c => c.name.toLowerCase().includes(q))
  );
}

function algUpdateSelectedCount() {
  const el = $("#algSelectedCount");
  if (el) el.textContent = `已选 ${_algSelected.size} 项`;
}

function algRenderDetail() {
  const body = $("#algMainBody");
  if (!body) return;
  const roots = algFilteredRoots();
  const root = roots.find(r => r.name === _algActiveRoot) || roots[0];
  if (!root) {
    body.innerHTML = '<div class="hint" style="padding:20px;text-align:center">没有匹配的算法分类</div>';
    return;
  }
  _algActiveRoot = root.name;
  const existing = new Set(_algTreeData.existing || []);
  const q = _algSearch.trim().toLowerCase();
  const kids = root.children || [];
  const shown = q && !root.name.toLowerCase().includes(q)
    ? kids.filter(k => k.name.toLowerCase().includes(q))
    : kids;
  const rootAdded = existing.has(root.name);

  body.innerHTML = `
    <div class="alg-main-head">
      <div class="alg-main-title">
        <strong>${esc(root.name)}</strong>
        <span>${shown.length} 个子算法${rootAdded ? " · 大类已加入" : ""}</span>
      </div>
      <div class="alg-main-actions">
        <button class="mini" id="algSelectAll" type="button">全选本类</button>
        <button class="mini" id="algUnselectAll" type="button">取消本类</button>
        ${rootAdded ? "" : `<button class="mini primary" id="algAddWhole" type="button">加入整个大类</button>`}
      </div>
    </div>
    <div class="alg-child-grid">
      ${shown.map(k => {
        const added = existing.has(k.name);
        const checked = added || _algSelected.has(k.name);
        return `<label class="alg-chip ${added ? "is-added" : ""}">
          <input type="checkbox" class="alg-cb" value="${esc(k.name)}" ${checked ? "checked" : ""} ${added ? "disabled" : ""} />
          <span title="${esc(k.name)}">${esc(k.name)}</span>
          ${added ? '<span class="alg-added">已加入</span>' : ""}
        </label>`;
      }).join("") || '<div class="hint" style="padding:16px">本类没有匹配的算法</div>'}
    </div>`;

  $$(".alg-cb").forEach(cb => cb.addEventListener("change", () => {
    if (cb.checked) _algSelected.add(cb.value);
    else _algSelected.delete(cb.value);
    algUpdateSelectedCount();
  }));
  $("#algSelectAll")?.addEventListener("click", () => {
    $$(".alg-cb:not(:disabled)").forEach(cb => { cb.checked = true; _algSelected.add(cb.value); });
    algUpdateSelectedCount();
  });
  $("#algUnselectAll")?.addEventListener("click", () => {
    $$(".alg-cb:not(:disabled)").forEach(cb => { cb.checked = false; _algSelected.delete(cb.value); });
    algUpdateSelectedCount();
  });
  $("#algAddWhole")?.addEventListener("click", () => addWholeAlgorithmRoot(root.name));
}

function renderAlgTree() {
  const box = $("#noteAlgTree");
  if (!_algTreeData?.tree) {
    box.innerHTML = '<div class="hint">算法分类图加载失败 <button class="mini" onclick="loadNotes()" type="button">重试</button></div>';
    return;
  }
  const existing = new Set(_algTreeData.existing || []);
  const roots = algFilteredRoots();
  if (!_algActiveRoot || !roots.some(r => r.name === _algActiveRoot)) {
    _algActiveRoot = roots[0]?.name || null;
  }

  const rootItems = (_algTreeData.tree || []).map(r => {
    const searchText = (r.name + " " + (r.children || []).map(c => c.name).join(" ")).toLowerCase();
    const visible = !_algSearch.trim() || searchText.includes(_algSearch.trim().toLowerCase());
    return `<button class="alg-root-item ${r.name === _algActiveRoot ? "active" : ""}" data-name="${esc(r.name)}" data-search="${esc(searchText)}" type="button" style="${visible ? "" : "display:none"}">
      <span class="alg-root-name">${esc(r.name)}</span>
      <span class="alg-root-count">${(r.children || []).length}</span>
      ${existing.has(r.name) ? '<span class="alg-added">已加入</span>' : ""}
    </button>`;
  }).join("");

  box.innerHTML = `
    <div class="alg-tree-toolbar">
      <input id="algSearch" class="note-search" placeholder="搜索大类或算法名…" value="${esc(_algSearch)}" style="max-width:260px;margin:0" />
      <span id="algSelectedCount" class="alg-selected-count">已选 ${_algSelected.size} 项</span>
      <button class="mini" id="algClearSelected" type="button">清空选择</button>
      <button class="mini primary" id="algAddSelected" type="button">加入我的分类</button>
      <span class="hint">左侧选大类，右侧勾选算法；已加入的会变灰并禁用。</span>
    </div>
    <div class="alg-picker">
      <div class="alg-picker-side">
        <div class="alg-picker-side-title">洛谷官方大类 · ${(_algTreeData.tree || []).length}</div>
        <div class="alg-root-list">${rootItems}</div>
      </div>
      <div class="alg-picker-main" id="algMainBody"></div>
    </div>
    <div class="alg-custom">
      <label>没有合适的？自建分类节点：</label>
      <input id="algCustomName" class="note-search" placeholder="输入自定义分类名" style="max-width:260px;margin:0" />
      <button class="mini" id="algCustomAdd" type="button">＋ 自建节点</button>
    </div>`;

  box.querySelectorAll(".alg-root-item").forEach(btn => btn.addEventListener("click", () => {
    _algActiveRoot = btn.dataset.name;
    box.querySelectorAll(".alg-root-item").forEach(x => x.classList.remove("active"));
    btn.classList.add("active");
    algRenderDetail();
  }));
  $("#algSearch").addEventListener("input", (e) => {
    _algSearch = e.target.value.trim().toLowerCase();
    box.querySelectorAll(".alg-root-item").forEach(el => {
      el.style.display = !_algSearch || el.dataset.search.includes(_algSearch) ? "" : "none";
    });
    algRenderDetail();
  });
  $("#algClearSelected").addEventListener("click", () => {
    _algSelected.clear();
    algUpdateSelectedCount();
    algRenderDetail();
  });
  $("#algAddSelected").addEventListener("click", addSelectedAlgorithms);
  $("#algCustomAdd").addEventListener("click", async () => {
    const name = $("#algCustomName").value.trim();
    if (!name) { toast("请输入分类名"); return; }
    const data = await api("/api/student/question-notes/categories", {
      method: "POST", body: JSON.stringify({ name, icon: "🔖", color: "#8b5cf6" }),
    });
    if (!data.ok) { toast(data.detail || "添加失败"); return; }
    toast("已自建分类：" + name);
    $("#algCustomName").value = "";
    await loadNotes();
  });
  algRenderDetail();
}

async function addSelectedAlgorithms() {
  const names = Array.from(_algSelected);
  if (!names.length) { toast("请先勾选算法节点"); return; }
  const data = await api("/api/student/question-notes/categories/batch", {
    method: "POST", body: JSON.stringify({ names, icon: "📘", color: "#3b82f6" }),
  });
  if (!data.ok) { toast(data.detail || "添加失败"); return; }
  toast(data.added ? `已加入 ${data.added} 个分类` : "所选分类都已存在");
  _algSelected.clear();
  await loadNotes();
}

async function addWholeAlgorithmRoot(name) {
  const data = await api("/api/student/question-notes/categories/batch", {
    method: "POST", body: JSON.stringify({ names: [name], icon: "📘", color: "#3b82f6" }),
  });
  if (!data.ok) { toast(data.detail || "添加失败"); return; }
  toast(data.added ? `已加入整个大类：${name}` : `「${name}」已存在`);
  _algSelected.delete(name);
  await loadNotes();
}

function renderNoteTemplates() {
  const box = $("#noteTemplates");
  const templates = _notesData?.templates || [];
  if (!templates.length) { box.classList.add("hidden"); return; }
  const grouped = {};
  for (const t of templates) {
    const g = t.group || "基础算法类";
    if (!grouped[g]) grouped[g] = [];
    grouped[g].push(t);
  }
  const order = ["语法类", "基础数据结构类", "基础算法类", "来源分类"];
  const groups = [
    ...order.filter(g => grouped[g]),
    ...Object.keys(grouped).filter(g => !order.includes(g)),
  ];
  box.innerHTML = `
    <div class="hint">预设分类：点标签即可添加；已添加的标签会变灰，不能重复添加。也可按组「一键添加本组」，或点上方「一键添加所有分类」。</div>
    ${groups.map(g => {
      const allDone = grouped[g].every(t => t.enabled);
      return `
      <div class="note-template-group">
        <div class="note-template-group-title">${esc(g)} <button class="mini note-group-add" data-group="${esc(g)}" type="button" ${allDone ? "disabled" : ""}>${allDone ? "本组已全部添加" : "＋ 一键添加本组"}</button></div>
        <div class="note-template-chips">
          ${grouped[g].map(t => `<button class="note-chip ${t.enabled ? "added" : ""}" style="--chip:${esc(t.color)}" data-name="${esc(t.name)}" type="button" ${t.enabled ? "disabled" : ""} title="${t.enabled ? "已添加" : "点击添加"}">${esc(t.icon)} ${esc(t.name)}</button>`).join("")}
        </div>
      </div>`;
    }).join("")}`;
  box.querySelectorAll(".note-group-add:not(:disabled)").forEach(btn => {
    btn.addEventListener("click", async () => {
      const group = btn.dataset.group;
      btn.disabled = true;
      const data = await api("/api/student/question-notes/categories/init-group", {
        method: "POST", body: JSON.stringify({ group }),
      });
      if (!data.ok) {
        btn.disabled = false;
        toast(data.detail || "添加失败");
        return;
      }
      toast(data.added ? `「${group}」已添加 ${data.added} 个分类` : `「${group}」已全部添加`);
      await loadNotes();
    });
  });
  box.querySelectorAll(".note-chip:not(.added)").forEach(btn => {
    btn.addEventListener("click", async () => {
      const name = btn.dataset.name;
      btn.disabled = true;
      const data = await api("/api/student/question-notes/categories/template", {
        method: "POST", body: JSON.stringify({ name }),
      });
      if (!data.ok) {
        btn.disabled = false;
        toast(data.detail || "添加失败");
        return;
      }
      toast(`已添加「${name}」`);
      await loadNotes();
    });
  });
  box.classList.remove("hidden");
}

function renderNoteCategories() {
  const cats = _notesData?.categories || [];
  const archives = _notesData?.archives || [];
  const countOf = (cid) => archives.filter(a => a.category_ids.includes(cid)).length;
  let html = `<button class="note-cat-item ${_noteCatFilter === 0 ? "active" : ""}" data-cat="0">
      <span>📚</span><span class="note-cat-name">全部题目</span><span class="note-cat-count">${archives.length}</span></button>`;
  for (const c of cats) {
    html += `<button class="note-cat-item ${_noteCatFilter === c.id ? "active" : ""}" data-cat="${c.id}">
      <span style="color:${esc(c.color)}">${esc(c.icon)}</span>
      <span class="note-cat-name">${esc(c.name)}</span>
      <span class="note-cat-count">${countOf(c.id)}</span></button>`;
  }
  if (!cats.length) {
    html += `<div class="hint" style="padding:10px">还没有分类。点上方「一键添加所有分类」或「管理分类」新建。</div>`;
  }
  const box = $("#noteCatList");
  box.innerHTML = html;
  box.querySelectorAll(".note-cat-item").forEach(b => {
    b.addEventListener("click", () => { _noteCatFilter = Number(b.dataset.cat); renderNoteCategories(); renderNoteArchives(); });
  });
  const active = cats.find(c => c.id === _noteCatFilter);
  $("#noteCatTitle").textContent = active ? `${active.icon} ${active.name}` : "全部题目";
}

function renderNoteArchives() {
  const cats = _notesData?.categories || [];
  const catName = (id) => cats.find(c => c.id === id);
  let list = (_notesData?.archives || []).filter(a =>
    _noteCatFilter === 0 || a.category_ids.includes(_noteCatFilter)
  );
  const q = _noteSearch.trim().toLowerCase();
  if (q) {
    list = list.filter(a =>
      a.pid.toLowerCase().includes(q) ||
      (a.title || "").toLowerCase().includes(q) ||
      (a.note || "").toLowerCase().includes(q)
    );
  }
  const box = $("#noteArchiveList");
  if (!list.length) {
    box.innerHTML = `<div class="hint" style="padding:20px;text-align:center">${
      (_notesData?.archives || []).length ? "没有符合条件的题目" : "还没有归档题目，点「添加题目」开始建立你的知识库"
    }</div>`;
    return;
  }
  box.innerHTML = list.map(a => {
    const tags = a.category_ids.map(cid => catName(cid)).filter(Boolean).map(c =>
      `<span class="note-tag" style="--chip:${esc(c.color)}">${esc(c.icon)} ${esc(c.name)}</span>`
    ).join("");
    return `<div class="note-archive-card">
      <div class="note-arc-head">
        <a class="note-arc-pid" href="https://www.luogu.com.cn/problem/${encodeURIComponent(a.pid)}" target="_blank" rel="noopener">${esc(a.pid)}</a>
        ${a.title ? `<span class="note-arc-title">${esc(a.title)}</span>` : ""}
        <span class="note-arc-badge" style="background:${esc(a.color || '#94a3b8')}">${esc(a.band || '未知')}</span>
        <span class="note-arc-actions">
          <button class="mini" data-tags="${a.id}" type="button">🏷 标签</button>
          <button class="mini" data-edit="${a.id}" type="button">✎ 编辑</button>
          <button class="mini danger" data-del="${a.id}" type="button">删除</button>
        </span>
      </div>
      <div class="note-arc-note md-body">${a.note ? window.renderMarkdown(a.note) : '<span class="hint">（还没有写感受）</span>'}</div>
      <div class="note-arc-tags">${tags || '<span class="hint">未分类</span>'}</div>
      ${noteCodeListHtml(a.codes, false, false)}
    </div>`;
  }).join("");
  box.querySelectorAll("[data-tags]").forEach(b => b.addEventListener("click", () => openArchiveTagsModal(Number(b.dataset.tags))));
  box.querySelectorAll("[data-edit]").forEach(b => b.addEventListener("click", () => openNoteModal("edit", Number(b.dataset.edit))));
  box.querySelectorAll("[data-del]").forEach(b => b.addEventListener("click", () => deleteNoteArchive(Number(b.dataset.del))));
}

// ---------- 题目总结展示（阅读视图） ----------
const SHOW_NOTES = { keyword: "", category: 0, sort: "updated" };

function renderShowNotes() {
  const box = $("#showNotesList");
  if (!box) return;
  const cats = _notesData?.categories || [];
  const catById = Object.fromEntries(cats.map(c => [c.id, c]));
  const archives = _notesData?.archives || [];

  // 分类下拉（只重建选项，保留当前选择）
  const sel = $("#showNotesCategory");
  if (sel) {
    const cur = String(SHOW_NOTES.category);
    sel.innerHTML = '<option value="0">全部分类</option>' + cats.map(c =>
      `<option value="${c.id}">${esc(c.icon || "📁")} ${esc(c.name)}</option>`).join("");
    sel.value = cats.some(c => String(c.id) === cur) ? cur : "0";
    SHOW_NOTES.category = Number(sel.value);
  }
  if ($("#showNotesSummary")) $("#showNotesSummary").textContent = `共 ${archives.length} 篇总结`;

  const q = SHOW_NOTES.keyword.trim().toLowerCase();
  let list = archives.filter(a => {
    if (SHOW_NOTES.category && !(a.category_ids || []).includes(SHOW_NOTES.category)) return false;
    if (!q) return true;
    const hay = [
      a.pid, a.title || "", a.note || "",
      ...(a.codes || []).flatMap(c => [c.label || "", c.language || "", c.code || ""]),
      ...(a.category_ids || []).map(cid => catById[cid]?.name || ""),
    ].join(" ").toLowerCase();
    return hay.includes(q);
  });
  const sortKey = SHOW_NOTES.sort;
  list = list.slice().sort((a, b) => {
    if (sortKey === "pid") return a.pid.localeCompare(b.pid, "en", { numeric: true });
    const k = sortKey === "solved" ? "solved_at" : "updated_at";
    return String(b[k] || "").localeCompare(String(a[k] || ""));
  });
  if ($("#showNotesCount")) $("#showNotesCount").textContent = `显示 ${list.length} / ${archives.length} 篇`;

  if (!list.length) {
    box.innerHTML = `<div class="hint" style="padding:28px;text-align:center">${
      archives.length ? "没有符合条件的总结" : "还没有题目总结，先到「🗂️ 题目分类」添加题目并写下做题感受"
    }</div>`;
    return;
  }
  box.innerHTML = list.map(a => {
    const tags = (a.category_ids || []).map(cid => catById[cid]).filter(Boolean).map(c =>
      `<span class="note-tag" style="--chip:${esc(c.color)}">${esc(c.icon)} ${esc(c.name)}</span>`
    ).join("");
    const codes = a.codes || [];
    return `<article class="show-note-card">
      <div class="show-note-head">
        <a class="show-note-pid" href="https://www.luogu.com.cn/problem/${encodeURIComponent(a.pid)}" target="_blank" rel="noopener">${esc(a.pid)}</a>
        ${a.title ? `<span class="show-note-title">${esc(a.title)}</span>` : ""}
        <span class="note-arc-badge" style="background:${esc(a.color || '#94a3b8')}">${esc(a.band || '未知')}</span>
        <span class="show-note-time">整理于 ${esc(String(a.updated_at || a.solved_at || "").slice(0, 16).replace("T", " "))}</span>
        <button class="mini" type="button" data-show-edit="${a.id}">✎ 编辑</button>
      </div>
      <div class="show-note-tags">${tags || '<span class="hint">未分类</span>'}</div>
      <div class="show-note-body md-body">${a.note ? window.renderMarkdown(a.note) : '<div class="hint">（还没有写做题感受）</div>'}</div>
      ${codes.length ? `<div class="show-note-codes">
        <div class="show-note-codes-title">💻 代码版本（${codes.length}）</div>
        ${noteCodeListHtml(codes, false, true)}
      </div>` : ""}
    </article>`;
  }).join("");
  box.querySelectorAll("[data-show-edit]").forEach(b =>
    b.addEventListener("click", () => openNoteModal("edit", Number(b.dataset.showEdit))));
}

async function loadNotePickList() {
  const qs = new URLSearchParams({
    prefix: _notePickPrefix, page: String(_notePickPage),
    page_size: "30", keyword: _notePickKeyword,
  });
  const data = await api("/api/student/question-notes/available?" + qs.toString());
  if (!data.ok) { $("#notePickList").innerHTML = '<div class="hint">加载失败</div>'; return; }
  _notePickPage = data.page;
  const list = $("#notePickList");
  if (!data.items.length) {
    list.innerHTML = '<div class="hint" style="padding:16px;text-align:center">该分类下没有符合条件的题目</div>';
  } else {
    list.innerHTML = data.items.map(p => `
      <div class="note-pick-row ${_notePickPid === p.pid ? 'selected' : ''}" data-pid="${esc(p.pid)}">
        <span class="note-pick-pid">${esc(p.pid)}</span>
        <span class="note-pick-title">${p.title ? esc(p.title) : '<span class="hint">（无标题）</span>'}</span>
        <span class="note-pick-date">${p.solved_at ? esc(String(p.solved_at).slice(5, 10)) : ''}</span>
        <span class="note-pick-badge" style="background:${esc(p.color || '#94a3b8')}">${esc(p.band || '未知')}</span>
        <span class="note-pick-radio">${_notePickPid === p.pid ? '✓' : ''}</span>
      </div>`).join("");
    const pickedById = Object.fromEntries((data.items || []).map(p => [p.pid, p]));
    list.querySelectorAll(".note-pick-row").forEach(row => {
      row.addEventListener("click", () => {
        _notePickPid = row.dataset.pid;
        _notePickTags = pickedById[_notePickPid]?.tags || [];
        list.querySelectorAll(".note-pick-row").forEach(r => {
          const on = r.dataset.pid === _notePickPid;
          r.classList.toggle("selected", on);
          r.querySelector(".note-pick-radio").textContent = on ? "✓" : "";
        });
        _noteCodePid = _notePickPid;
        $("#notePickedHint").textContent = "已选择：" + _notePickPid;
        renderNotePickTags();
      });
    });
  }
  const gc = data.group_counts || {};
  const counts = `P ${gc.P || 0} · B ${gc.B || 0} · 其他 ${gc.other || 0}`;
  const pager = $("#notePickPager");
  if (data.total_pages <= 1) {
    pager.innerHTML = `<span class="hint">共 ${data.total} 道 · ${counts}</span>`;
  } else {
    const go = (p) => { _notePickPage = p; loadNotePickList(); };
    pager.innerHTML = `共 ${data.total} 道 · ${counts} · 第 ${data.page}/${data.total_pages} 页
      <button class="mini" data-p="1" ${data.page === 1 ? 'disabled' : ''}>首页</button>
      <button class="mini" data-p="${data.page - 1}" ${data.page === 1 ? 'disabled' : ''}>上一页</button>
      <button class="mini" data-p="${data.page + 1}" ${data.page === data.total_pages ? 'disabled' : ''}>下一页</button>
      <button class="mini" data-p="${data.total_pages}" ${data.page === data.total_pages ? 'disabled' : ''}>末页</button>`;
    pager.querySelectorAll("button[data-p]").forEach(b =>
      b.addEventListener("click", () => go(Number(b.dataset.p))));
  }
  $("#notePickedHint").textContent = _notePickPid ? "已选择：" + _notePickPid : "未选择题目";
  renderNotePickTags();
}

function renderNotePickTags(tags = null) {
  const box = $("#noteLuoguTags");
  if (!box) return;
  const list = tags === null ? _notePickTags : (tags || []);
  if (!_notePickPid && tags === null) {
    box.innerHTML = '<span class="hint">选中题目后显示洛谷官方分类标签</span>';
    return;
  }
  box.innerHTML = '<strong>洛谷官方分类：</strong>' + (
    list.length
      ? list.map(t => `<span class="note-luogu-tag">${esc(t)}</span>`).join("")
      : '<span class="hint">洛谷暂无该题标签</span>'
  );
}

function noteCategoryOptions(cats, checkedIds = []) {
  const checked = new Set((checkedIds || []).map(Number));
  return cats.map(c => {
    const color = /^#[0-9a-fA-F]{3,8}$/.test(String(c.color || "")) ? c.color : "#3b82f6";
    const key = esc(`${c.name || ""} ${c.icon || ""}`.toLowerCase());
    return `<label class="note-cat-check" data-search="${key}" style="--cat-color:${color}" title="${esc(c.name)}">
      <input type="checkbox" class="note-cb-cat" value="${c.id}" ${checked.has(Number(c.id)) ? "checked" : ""} />
      <span class="note-cat-icon">${esc(c.icon)}</span>
      <span class="note-cat-name">${esc(c.name)}</span>
    </label>`;
  }).join("");
}

function bindNoteCatFilter(inputSel, boxSel) {
  const input = $(inputSel), box = $(boxSel);
  if (!input || !box) return;
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    let shown = 0;
    box.querySelectorAll(".note-cat-check").forEach(el => {
      const hit = !q || (el.dataset.search || "").includes(q);
      el.classList.toggle("filtered-out", !hit);
      if (hit) shown++;
    });
    let empty = box.parentElement.querySelector(".note-cat-filter-empty");
    if (!empty && !q && shown === 0) return;
    if (!empty) {
      empty = document.createElement("div");
      empty.className = "note-cat-filter-empty";
      box.parentNode.insertBefore(empty, box.nextSibling);
    }
    empty.textContent = q && shown === 0 ? "没有匹配的分类，可换关键词或新建分类" : "";
    empty.classList.toggle("hidden", !(q && shown === 0));
  });
}

function openNoteModal(mode, id) {
  _noteModalMode = mode;
  _noteEditId = id;
  $("#noteModalCancel").textContent = "取消";
  const cats = (_notesData?.categories || []).filter(c => c.name !== "未分类");
  const catOptionsOf = (checked = []) => noteCategoryOptions(cats, checked)
    || '<div class="note-no-cat-warning">⚠️ 请先增加题目分类，再书写做题感受</div>';
  const catFilterHtml = cats.length
    ? '<input id="noteCatSearch" class="note-cat-filter" type="search" placeholder="搜索分类名称或图标…" />'
    : "";
  const uncatHint = '<div class="hint note-uncat-hint">不选择分类将自动归入「未分类」；勾选任意分类后自动移除「未分类」。</div>';
  const feelLabel = '<label class="note-feel-label" for="noteText">✍️ 做题感受</label>';
  const feelEditor = (val = "") => noteFeelEditorHtml(val);

  if (mode === "add") {
    _notePickPrefix = "P";
    _notePickPage = 1;
    _notePickKeyword = "";
    _notePickPid = null;
    _noteCodePid = "";
    $("#noteModalTitle").textContent = "添加题目到分类";
    $("#noteModalCard").classList.remove("note-modal-manage", "note-modal-edit");
    $("#noteModalCard").classList.add("note-modal-wide");
    $("#noteModalBody").innerHTML = `
      <div class="note-add-layout">
        <div class="note-add-left">
          <label>选择题目（仅你已做过的题，按最近提交时间倒序，新提交的在前面，每页 30 道）</label>
          <div class="note-pick-tabs">
            <button class="mini pick-tab active" data-prefix="P" type="button">P 题库</button>
            <button class="mini pick-tab" data-prefix="B" type="button">B 入门题</button>
            <button class="mini pick-tab" data-prefix="other" type="button">其他 (U/T/A)</button>
          </div>
          <input id="notePidSearch" class="note-search" placeholder="搜索题号 / 标题…" />
          <div id="notePickList" class="note-pick-list"></div>
          <div id="notePickPager" class="note-pick-pager"></div>
          <div class="note-picked-hint" id="notePickedHint">未选择题目</div>
        </div>
        <div class="note-add-right">
          <label>算法标签 / 我的分类（可多选）</label>
          ${catFilterHtml}
          <div class="note-cat-checks" id="noteCatBox">${catOptionsOf()}</div>
          ${uncatHint}
          <div class="note-luogu-tags" id="noteLuoguTags"></div>
          ${feelLabel}
          ${feelEditor()}
          <div class="note-code-section">
            <div class="note-code-section-head">💻 保存代码（可选）</div>
            <div class="hint note-code-subhint">保存归档后可继续添加多个代码版本，支持粘贴、从文件导入，或直接选取你的洛谷有效提交源码。</div>
            ${noteCodeFormHtml(false)}
          </div>
        </div>
      </div>`;
    $$(".pick-tab").forEach(b => b.addEventListener("click", () => {
      $$(".pick-tab").forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      _notePickPrefix = b.dataset.prefix;
      _notePickPage = 1;
      loadNotePickList();
    }));
    $("#notePidSearch").addEventListener("input", (e) => {
      _notePickKeyword = e.target.value.trim();
      _notePickPage = 1;
      loadNotePickList();
    });
    loadNotePickList();
  } else {
    const a = (_notesData?.archives || []).find(x => x.id === id);
    if (!a) return;
    _noteCodePid = a.pid;
    $("#noteModalTitle").textContent = `编辑归档 · ${esc(a.pid)}${a.title ? ' · ' + esc(a.title) : ''}`;
    $("#noteModalCard").classList.remove("note-modal-wide", "note-modal-manage");
    $("#noteModalCard").classList.add("note-modal-edit");
    $("#noteModalBody").innerHTML = `
      <div class="note-edit-layout">
        <div class="note-edit-left">
          <div class="hint">题目：${esc(a.pid)} · ${esc(a.band || '未知')} · 做题感受支持 Markdown</div>
          <label>归类到（可多选）</label>
          ${catFilterHtml}
          <div class="note-cat-checks" id="noteCatBox">${catOptionsOf(a.category_ids || [])}</div>
          ${uncatHint}
          <div class="note-luogu-tags" id="noteLuoguTags"></div>
          ${feelLabel}
          ${feelEditor(esc(a.note))}
        </div>
        <div class="note-edit-right">
          <div class="note-code-section">
            ${noteCodeListHtml(a.codes, true)}
            <div class="note-code-section-head">＋ 新增代码版本</div>
            ${noteCodeFormHtml(true)}
          </div>
        </div>
      </div>`;
    bindNoteCatFilter("#noteCatSearch", "#noteCatBox");
    renderNotePickTags(((_notesData?.available || []).find(x => x.pid === a.pid)?.tags) || []);
    bindNoteCodeForm(a.id, async () => {
      await loadNotes();
      openNoteModal("edit", a.id);
    });
  }
  bindNoteFeelEditor();
  resetNoteCodeForm();
  if (mode === "add") {
    bindNoteCatFilter("#noteCatSearch", "#noteCatBox");
    bindNoteCodeForm(null, null);
  }
  $("#noteModal").classList.remove("hidden");
}

async function saveNoteModal() {
  const note = ($("#noteText")?.value || "").trim();
  const category_ids = $$(".note-cb-cat:checked").map(cb => Number(cb.value));
  let data;
  if (_noteModalMode === "add") {
    const pid = _notePickPid;
    if (!pid) { toast("请先从列表中选择一道题目"); return; }
    const code = ($("#codeText")?.value || "").trim();
    if (code.length > 200000) { toast("代码过长（最多 20 万字符）"); return; }
    data = await api("/api/student/question-notes/archives", {
      method: "POST",
      body: JSON.stringify({
        pid, category_ids, note,
        code,
        code_language: $("#codeLang")?.value || "cpp",
        code_label: ($("#codeLabel")?.value || "").trim(),
      }),
    });
  } else {
    data = await api(`/api/student/question-notes/archives/${_noteEditId}`, {
      method: "PUT", body: JSON.stringify({ category_ids, note }),
    });
  }
  if (!data.ok) { toast(data.detail || data.message || "保存失败"); return; }
  toast("已保存");
  $("#noteModal").classList.add("hidden");
  await loadNotes();
}

async function openArchiveTagsModal(id) {
  _noteModalMode = "tags";
  $("#noteModalCancel").textContent = "取消";
  const a = (_notesData?.archives || []).find(x => x.id === id);
  if (!a) return;
  const cats = (_notesData?.categories || []).filter(c => c.name !== "未分类");
  const selected = new Set((a.category_ids || []).map(Number));
  const options = cats.map(c => {
    const color = /^#[0-9a-fA-F]{3,8}$/.test(String(c.color || "")) ? c.color : "#3b82f6";
    return `<label class="note-cat-check" style="--cat-color:${color}" title="${esc(c.name)}">
      <input type="checkbox" class="tag-cb-cat" value="${c.id}" ${selected.has(c.id) ? "checked" : ""} />
      <span class="note-cat-icon">${esc(c.icon)}</span>
      <span class="note-cat-name">${esc(c.name)}</span>
    </label>`;
  }).join("") || '<div class="hint">还没有算法标签，请先点「一键添加所有分类」或「管理分类」新建。</div>';

  $("#noteModalTitle").textContent = `修改标签 · ${esc(a.pid)}`;
  $("#noteModalCard").classList.remove("note-modal-wide", "note-modal-edit");
  $("#noteModalCard").classList.add("note-modal-manage");
  $("#noteModalBody").innerHTML = `
    <div class="tag-edit-hint">未分类由系统自动维护：不选任何算法标签时自动打上「未分类」；勾选任意算法标签后自动移除「未分类」；取消全部标签后自动回到「未分类」。</div>
    <div id="tagAutoState" class="tag-auto-state"></div>
    <label>算法标签（可多选）</label>
    <div class="note-cat-checks">${options}</div>
    <div class="modal-actions"><button class="mini primary" id="tagSave" type="button">保存标签</button></div>`;
  $("#noteModal").classList.remove("hidden");
  $("#noteModalSave").classList.add("hidden");

  const updateAuto = () => {
    const any = $$(".tag-cb-cat:checked").length > 0;
    $("#tagAutoState").innerHTML = any
      ? '<span class="note-tag">🏷 将移除「未分类」</span>'
      : '<span class="note-tag">📥 未分类（自动）</span>';
  };
  $$(".tag-cb-cat").forEach(cb => cb.addEventListener("change", updateAuto));
  updateAuto();

  $("#tagSave").addEventListener("click", async () => {
    const category_ids = $$(".tag-cb-cat:checked").map(cb => Number(cb.value));
    const data = await api(`/api/student/question-notes/archives/${a.id}`, {
      method: "PUT", body: JSON.stringify({ category_ids, note: a.note || "" }),
    });
    if (!data.ok) { toast(data.detail || "保存失败"); return; }
    toast("标签已更新");
    $("#noteModal").classList.add("hidden");
    $("#noteModalSave").classList.remove("hidden");
    await loadNotes();
  });
}

async function deleteNoteArchive(id) {
  if (!confirm("确定删除这条归档吗？做题感受也会一起删除。")) return;
  const data = await api(`/api/student/question-notes/archives/${id}`, { method: "DELETE" });
  if (!data.ok) { toast(data.detail || "删除失败"); return; }
  toast("已删除");
  await loadNotes();
}

async function openManageCats() {
  _noteModalMode = "manage";
  $("#noteModalCancel").textContent = "关闭";
  const cats = _notesData?.categories || [];
  const archives = _notesData?.archives || [];
  const countOf = (id) => archives.filter(a => (a.category_ids || []).includes(id)).length;
  const deletableCount = cats.filter(c => c.name !== "未分类").length;

  let html = `
    <div class="note-manage-topbar">
      <button class="mini danger" id="mceDeleteAll" type="button" ${deletableCount ? "" : "disabled"}>一键删除全部分类（保留「未分类」）</button>
      <span class="hint-inline">当前可删除 ${deletableCount} 个分类，题目和感受会全部保留</span>
    </div>
    <div class="note-manage-warning">
      <strong>删除前请慎重：</strong>已归档题目和做题感受不会丢失；删除分类后，该分类下的题目会自动移入默认分类「未分类」。
      如果只是想换个说法，请用「改名」按钮，不必删除。
    </div>
    <div class="note-manage-grid">`;
  for (const c of cats) {
    const isDefault = c.name === "未分类";
    const count = countOf(c.id);
    html += `<div class="note-cat-edit-row ${isDefault ? "is-default" : ""}">
      <input class="mce-icon" data-id="${c.id}" value="${esc(c.icon)}" title="图标" ${isDefault ? "disabled" : ""} />
      <span class="mce-name" title="${esc(c.name)}">${esc(c.name)}</span>
      <input class="mce-color" data-id="${c.id}" type="color" value="${esc(c.color)}" title="颜色" ${isDefault ? "disabled" : ""} />
      ${isDefault
        ? '<span class="note-default-tag">默认分类</span>'
        : `<div class="mce-actions">
            <button class="mini mce-rename" data-id="${c.id}" data-name="${esc(c.name)}" type="button">改名</button>
            <button class="mini danger mce-del" data-id="${c.id}" data-name="${esc(c.name)}" data-count="${count}" type="button">删除</button>
          </div>`}
      <div class="mce-count">已归档 ${count} 题${isDefault ? " · 其他分类删除后题目会移入这里" : ""}</div>
    </div>`;
  }
  html += `<div class="note-cat-edit-row new">
    <input class="mce-new-icon" value="📁" title="图标" placeholder="📁" />
    <input class="mce-new-name" value="" title="分类名" placeholder="新分类名" />
    <input class="mce-new-color" type="color" value="#3b82f6" title="颜色" />
    <button class="mini primary" id="mceAdd" type="button">＋ 新建</button>
    <div class="mce-count" style="grid-column:1/-1">图标和颜色修改后自动保存；名称请用每行「改名」按钮</div>
  </div></div>`;

  $("#noteModalTitle").textContent = "管理分类";
  $("#noteModalCard").classList.remove("note-modal-wide", "note-modal-edit");
  $("#noteModalCard").classList.add("note-modal-manage");
  $("#noteModalBody").innerHTML = html;
  $("#noteModal").classList.remove("hidden");
  $("#noteModalSave").classList.add("hidden");

  $("#mceDeleteAll")?.addEventListener("click", async () => {
    if (!deletableCount) return;
    const msg = `确定一键删除除「未分类」外的 ${deletableCount} 个分类吗？\n\n` +
      `所有已归档题目和做题感受都会保留，并移入「未分类」。\n\n` +
      `此操作不可撤销。建议先确认没有误删需要的分类。`;
    if (!confirm(msg)) return;
    const data = await api("/api/student/question-notes/categories/delete-all", { method: "POST" });
    if (!data.ok) { toast(data.detail || "删除失败"); return; }
    _noteCatFilter = 0;
    toast(`已删除 ${data.deleted} 个分类，${data.moved} 道题已移入「未分类」`);
    await loadNotes();
    await openManageCats();
  });

  $("#mceAdd").addEventListener("click", async () => {
    const name = $(".mce-new-name").value.trim();
    if (!name) { toast("请输入分类名"); return; }
    const data = await api("/api/student/question-notes/categories", {
      method: "POST", body: JSON.stringify({
        name, icon: $(".mce-new-icon").value.trim() || "📁", color: $(".mce-new-color").value,
      }),
    });
    if (!data.ok) { toast(data.detail || "新建失败"); return; }
    toast("已新建");
    await loadNotes();
    await openManageCats();
  });

  $$(".mce-rename").forEach(b => b.addEventListener("click", async () => {
    const oldName = b.dataset.name || "";
    const input = prompt("修改分类名", oldName);
    if (input === null) return;
    const name = input.trim();
    if (!name) { toast("分类名不能为空"); return; }
    if (name === "未分类") { toast("「未分类」是默认分类，不能作为分类名"); return; }
    const row = b.closest(".note-cat-edit-row");
    const body = {
      name,
      icon: row.querySelector(".mce-icon").value.trim() || "📁",
      color: row.querySelector(".mce-color").value,
      sort_order: 0,
    };
    const data = await api(`/api/student/question-notes/categories/${b.dataset.id}`, {
      method: "PUT", body: JSON.stringify(body),
    });
    if (!data.ok) { toast(data.detail || "改名失败"); return; }
    toast("已改名");
    await loadNotes();
    await openManageCats();
  }));

  $$(".mce-del").forEach(b => b.addEventListener("click", async () => {
    const name = b.dataset.name || "该分类";
    const count = Number(b.dataset.count || 0);
    const msg = `确定删除分类「${name}」吗？\n\n` +
      `该分类下 ${count} 道已归档题目会自动移入「未分类」，你写的题目感受不会丢失。\n\n` +
      `删除不可撤销。如果只是想换个说法，请用「改名」按钮。`;
    if (!confirm(msg)) return;
    const data = await api(`/api/student/question-notes/categories/${b.dataset.id}`, { method: "DELETE" });
    if (!data.ok) { toast(data.detail || "删除失败"); return; }
    if (_noteCatFilter === Number(b.dataset.id)) _noteCatFilter = 0;
    toast(`已删除，${data.moved || 0} 道题已移入「未分类」`);
    await loadNotes();
    await openManageCats();
  }));

  // 图标/颜色：失焦即保存；名称走明确的「改名」按钮
  $$(".mce-icon, .mce-color").forEach(inp => {
    inp.addEventListener("change", async () => {
      if (inp.disabled) return;
      const id = inp.dataset.id;
      const row = inp.closest(".note-cat-edit-row");
      const body = {
        name: row.querySelector(".mce-name").textContent.trim() || "未命名",
        icon: row.querySelector(".mce-icon").value.trim() || "📁",
        color: row.querySelector(".mce-color").value,
        sort_order: 0,
      };
      const data = await api(`/api/student/question-notes/categories/${id}`, {
        method: "PUT", body: JSON.stringify(body),
      });
      if (!data.ok) { toast(data.detail || "修改失败"); return; }
      await loadNotes();
      await openManageCats();
    });
  });
}

function bindNotes() {
  $("#noteAddBtn")?.addEventListener("click", () => openNoteModal("add"));
  $("#noteAlgTreeToggle")?.addEventListener("click", () => {
    _algTreeOpen = !_algTreeOpen;
    const box = $("#noteAlgTree");
    box.classList.toggle("hidden", !_algTreeOpen);
    $("#noteAlgTreeToggle").textContent = (_algTreeOpen ? "▾" : "▸") + " 从洛谷官方算法分类图添加分类";
    if (_algTreeOpen) renderAlgTree();
  });
  $("#noteSyncBtn")?.addEventListener("click", async () => {
    const btn = $("#noteSyncBtn");
    const msg = $("#noteSyncMsg");
    btn.disabled = true;
    btn.textContent = "⏳ 增量检查中…";
    msg.textContent = "";
    try {
      const data = await api("/api/student/question-notes/sync", { method: "POST" });
      if (!data.ok) { toast(data.detail || "更新失败"); return; }
      toast(data.message || "更新完成");
      msg.textContent = data.message || "";
      await loadNotes();
    } catch (err) {
      toast(err.message || "更新失败");
      msg.textContent = err.message || "";
    } finally {
      btn.disabled = false;
      btn.textContent = "🔄 更新我的完成题目";
    }
  });
  $("#noteInitTemplates")?.addEventListener("click", async () => {
    const data = await api("/api/student/question-notes/categories/init", { method: "POST" });
    if (!data.ok) { toast(data.detail || "操作失败"); return; }
    toast(data.added ? `已添加 ${data.added} 个分类` : "所有分类都已存在");
    await loadNotes();
  });
  $("#noteManageCats")?.addEventListener("click", openManageCats);
  $("#noteSearch")?.addEventListener("input", (e) => { _noteSearch = e.target.value; renderNoteArchives(); });
  $("#showNotesKeyword")?.addEventListener("input", (e) => { SHOW_NOTES.keyword = e.target.value; renderShowNotes(); });
  $("#showNotesCategory")?.addEventListener("change", (e) => { SHOW_NOTES.category = Number(e.target.value); renderShowNotes(); });
  $("#showNotesSort")?.addEventListener("change", (e) => { SHOW_NOTES.sort = e.target.value; renderShowNotes(); });
  $("#noteModalCancel")?.addEventListener("click", () => {
    resetNoteCodeForm();
    $("#noteModal").classList.add("hidden");
    $("#noteModalSave").classList.remove("hidden");
  });
  $("#noteModalSave")?.addEventListener("click", () => {
    if (_noteModalMode === "manage") return;
    saveNoteModal();
  });
}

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
  bindParentAccounts();
  loadParentAccounts();
  bindCompleted();
  bindAwardForm();
  bindHonorCertificates();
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
  bindLuoguSync("#syncLuoguIncremental", "incremental");
  await loadAwardOptions();
  resetAwardForm();
  loadAwards();
  $$("#studentNav .nav-btn").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
  bindNotes();
  bindStudentActivities();
  showTab("info");
  CURRENT_MONTH = currentMonth();
  loadProfile();
  loadCompleted(CURRENT_MONTH);
  // 登录后自动弹出待签到提示；驻留页面期间也定时检查新开启的签到
  loadStudentActivities(true);
  setInterval(() => loadStudentActivities(true), 60000);
}

init();

// ---------- 家长账号 ----------
function parentTime(dt) {
  if (!dt) return "从未登录";
  const raw = String(dt);
  const iso = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw + "Z";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return raw;
  return d.toLocaleString("zh-CN", { hour12: false });
}

async function loadParentAccounts() {
  const data = await api("/api/student/parents");
  if (!data || !data.ok) return;
  const list = data.parents || [];
  const summary = $("#parentAccountSummary");
  if (summary) summary.textContent = `已开通 ${data.used || 0} / ${data.max || 2} 个`;
  const box = $("#parentAccountList");
  if (!box) return;
  box.innerHTML = list.map(p => `
    <div class="row-item admin-row">
      <div>
        <div class="name">${esc(p.username)} ${p.display_name ? `<span class="tag">${esc(p.display_name)}</span>` : ""}</div>
        <div class="sub">关系：${esc(p.relation || "家长")} · 最近登录：${esc(parentTime(p.last_login_at))}</div>
      </div>
      <div class="spacer"></div>
      <button class="mini parent-reset" data-id="${p.id}" data-name="${esc(p.username)}" type="button">重置密码</button>
      <button class="mini danger parent-del" data-id="${p.id}" data-name="${esc(p.username)}" type="button">撤销</button>
    </div>`).join("") || `<div class="hint">还没有开通家长账号。</div>`;

  $$("#parentAccountList .parent-reset").forEach(btn => {
    btn.addEventListener("click", () => resetParentPassword(Number(btn.dataset.id), btn.dataset.name));
  });
  $$("#parentAccountList .parent-del").forEach(btn => {
    btn.addEventListener("click", () => deleteParentAccount(Number(btn.dataset.id), btn.dataset.name));
  });
  const createBtn = $("#createParentBtn");
  if (createBtn) createBtn.disabled = !data.can_create;
}

async function resetParentPassword(id, name) {
  const pwd = prompt(`为家长账号「${name}」设置新密码（至少 6 位）：`);
  if (!pwd) return;
  if (pwd.length < 6) { toast("新密码至少 6 位"); return; }
  const data = await api(`/api/student/parents/${id}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ new_password: pwd }),
  });
  toast(data.message || data.detail || (data.ok ? "密码已重置" : "重置失败"));
  if (data.ok) loadParentAccounts();
}

async function deleteParentAccount(id, name) {
  if (!confirm(`确定撤销家长账号「${name}」吗？撤销后该家长将无法登录。`)) return;
  const data = await api(`/api/student/parents/${id}`, { method: "DELETE" });
  toast(data.message || data.detail || (data.ok ? "已撤销" : "撤销失败"));
  if (data.ok) loadParentAccounts();
}

function bindParentAccounts() {
  const form = $("#parentAccountForm");
  if (!form) return;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#parentAccountError");
    err.classList.add("hidden");
    const username = $("#parentUsernameInput").value.trim();
    const password = $("#parentPasswordInput").value;
    const display_name = $("#parentDisplayName").value.trim();
    const relation = $("#parentRelation").value;
    if (!username || !password) {
      err.textContent = "请填写家长账号与初始密码";
      err.classList.remove("hidden");
      return;
    }
    if (password.length < 6) {
      err.textContent = "初始密码至少 6 位";
      err.classList.remove("hidden");
      return;
    }
    const data = await api("/api/student/parents", {
      method: "POST",
      body: JSON.stringify({ username, password, display_name, relation }),
    });
    if (data.ok) {
      toast(data.message);
      form.reset();
      await loadParentAccounts();
      return;
    }
    err.textContent = data.detail || data.message || "开通失败";
    err.classList.remove("hidden");
  });
}

// ---------- 兴趣组活动签到 ----------
let _activityDismissed = new Set();
let _activityPopupOpen = false;
let _activityPopupQueue = [];
let _activityPopupCurrent = null;
let _studentActivities = [];
let _studentCalMonth = "";
let _studentCalDay = "";

function actTime(dt) {
  if (!dt) return "—";
  const raw = String(dt);
  const iso = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw + "Z";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return raw;
  return d.toLocaleString("zh-CN", { hour12: false });
}

function actStatusTag(status, label) {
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

function renderActivityPending(list) {
  const box = $("#activityPendingBox");
  const sum = $("#activityPendingSummary");
  if (!box) return;
  if (sum) sum.textContent = list.length ? `${list.length} 项待签到` : "暂无待签到活动";
  if (!list.length) {
    box.innerHTML = `<div class="hint">当前没有开启签到的活动。</div>`;
    return;
  }
  box.innerHTML = list.map(a => `
    <div class="activity-pending-item">
      <div>
        <b>${esc(a.title)}</b>
        <span class="hint-inline">${esc(a.group_name)} · ${esc(a.activity_date)} ${esc(a.start_time)} · 活动时长 ${a.duration_minutes} 分钟</span>
        <div class="hint">签到截止（活动结束）：${esc(actTime(a.checkin_deadline_at))}</div>
      </div>
      <span class="hint-inline">请在上方月历内点击「立即签到」</span>
    </div>`).join("");
}

function renderActivityHistory(items) {
  const sum = $("#activityHistorySummary");
  const body = $("#activityHistoryBody");
  if (!body) return;
  if (sum) sum.textContent = `${items.length} 条`;
  body.innerHTML = items.length ? items.map(a => `
    <tr>
      <td>${esc(a.title)}</td>
      <td>${esc(a.group_name)}</td>
      <td>${esc(a.activity_date)}</td>
      <td>${esc(a.start_time)}</td>
      <td>${actStatusTag(a.status, a.status_label)}</td>
      <td>${esc(actTime(a.checkin_at))}</td>
      <td class="sub">${esc(a.ip_address || "—")}</td>
    </tr>`).join("") : `<tr><td colspan="7" class="hint">暂无活动记录。</td></tr>`;
}

function studentCanCheckin(a) {
  if (a.activity_status !== "open" || a.status !== "pending") return false;
  const now = Date.now();
  if (a.start_at && new Date(a.start_at).getTime() > now) return false;
  if (a.checkin_deadline_at && new Date(a.checkin_deadline_at).getTime() < now) return false;
  return true;
}

function renderStudentActivityCalendar() {
  const box = $("#activityCalendar");
  if (!box || typeof renderActivityMonthCalendar !== "function") return;
  renderActivityMonthCalendar({
    container: box,
    items: _studentActivities,
    month: _studentCalMonth,
    selectedDate: _studentCalDay,
    onMonthChange(m) { _studentCalMonth = m; renderStudentActivityCalendar(); },
    onSelectDate(day) { _studentCalDay = day; renderStudentActivityCalendar(); renderStudentActivityDay(); },
    actions(item) {
      return studentCanCheckin(item)
        ? [{ label: "立即签到", action: "checkin", cls: "primary", title: "现在签到并记录访问服务器 IP" }]
        : [];
    },
    footNote(item) {
      if (item.status === "present") return "已签到";
      if (item.activity_status === "draft") return "未开始";
      if (item.status === "pending" && item.activity_status === "closed") return "已结束";
      return "";
    },
    onAction(item, action) {
      if (action === "checkin" && studentCanCheckin(item)) openActivityPopup(item);
    },
    onSelectActivity(item) {
      _studentCalDay = item.activity_date;
      _studentCalMonth = (item.activity_date || "").slice(0, 7);
      renderStudentActivityCalendar();
      renderStudentActivityDay();
      if (studentCanCheckin(item)) openActivityPopup(item);
    },
  });
}

function renderStudentActivityDay() {
  const box = $("#activityDayDetail");
  const sum = $("#activityDaySummary");
  if (!box) return;
  const day = _studentCalDay || (_studentActivities[0] && _studentActivities[0].activity_date) || "";
  const items = _studentActivities.filter(a => a.activity_date === day)
    .sort((a, b) => String(a.start_time).localeCompare(String(b.start_time)));
  if (sum) sum.textContent = day ? `${day} · ${items.length} 场` : "未选择日期";
  if (!items.length) {
    box.innerHTML = `<div class="hint">${day ? "这一天没有兴趣组活动。" : "暂无活动。"}</div>`;
    return;
  }
  box.innerHTML = items.map(a => {
    const can = studentCanCheckin(a);
    const extra = [
      a.checkin_at ? `签到于 ${esc(actTime(a.checkin_at))}` : "",
      a.ip_address ? `IP ${esc(a.ip_address)}` : "",
      a.mac_address ? `MAC ${esc(a.mac_address)}` : "",
      a.note ? `说明：${esc(a.note)}` : "",
    ].filter(Boolean).join(" · ");
    return `<div class="activity-pending-item">
      <div>
        <b>${esc(a.title)}</b> ${actStatusTag(a.status, a.status_label)}
        <div class="hint">${esc(a.group_name)} · ${esc(a.activity_date)} ${esc(a.start_time)} · 时长 ${a.duration_minutes || 90} 分钟 · 开始时间起自动开放签到，活动结束前有效</div>
        ${extra ? `<div class="hint">${extra}</div>` : ""}
        ${a.checkin_deadline_at && a.status === "pending" ? `<div class="hint">签到截止：${esc(actTime(a.checkin_deadline_at))}</div>` : ""}
      </div>
      ${can ? `<span class="hint-inline">请在上方月历内点击「立即签到」</span>` : ""}
    </div>`;
  }).join("");
}

function openActivityPopup(item) {
  _activityPopupCurrent = item;
  const err = $("#actModalError");
  err.classList.add("hidden");
  $("#actModalTitle").textContent = "📋 兴趣组活动签到";
  $("#actModalBody").innerHTML = `
    <div class="act-popup-info">
      <div class="act-popup-title">${esc(item.title)}</div>
      <div class="hint">${esc(item.group_name)} · ${esc(item.activity_date)} ${esc(item.start_time)} · 活动时长 ${item.duration_minutes} 分钟</div>
      <div class="hint">活动开始自动开放签到，签到截止（活动结束）：${esc(actTime(item.checkin_deadline_at))}</div>
    </div>
    <label class="act-popup-label" for="actMacInput">主机 MAC 地址（可选）</label>
    <input id="actMacInput" placeholder="如 00:1A:2B:3C:4D:5E，可留空由服务器自动识别" autocomplete="off" />
    <div class="hint" style="margin-top:6px">签到将记录你的登录 IP 与主机 MAC。浏览器出于隐私限制无法直接读取 MAC，同网段时服务器会尝试从 ARP 表自动反查；如未识别，可手动填写，或留空由指导老师核验。</div>
    <div class="hint" style="margin-top:6px">如果设备无法完成签到，请家长登录家长中心代为提交请假。</div>`;
  $("#activityCheckinModal").classList.remove("hidden");
  _activityPopupOpen = true;
}

function closeActivityPopup() {
  $("#activityCheckinModal").classList.add("hidden");
  _activityPopupOpen = false;
  _activityPopupCurrent = null;
  const next = _activityPopupQueue.shift();
  if (next) setTimeout(() => openActivityPopup(next), 300);
}

async function submitActivityCheckin() {
  const item = _activityPopupCurrent;
  if (!item) return;
  const btn = $("#actModalSubmit");
  const err = $("#actModalError");
  err.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "签到中…";
  try {
    const mac = ($("#actMacInput")?.value || "").trim();
    const data = await api(`/api/student/activities/${item.activity_id}/checkin`, {
      method: "POST",
      body: JSON.stringify({ mac_address: mac }),
    });
    if (data.ok) {
      const macText = data.mac_address ? ` · MAC ${data.mac_address}` : "";
      toast(`${data.message || "签到成功"}（IP ${data.ip_address || "—"}${macText}）`);
      _activityDismissed.add(item.activity_id);
      closeActivityPopup();
      await loadStudentActivities();
      return;
    }
    err.textContent = data.detail || data.message || "签到失败";
    err.classList.remove("hidden");
  } catch (e) {
    err.textContent = e.message || "签到失败";
    err.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "立即签到";
  }
}

async function loadStudentActivities(autoPopup = false) {
  try {
    const [p, h] = await Promise.all([
      api("/api/student/activities/pending"),
      api("/api/student/activities"),
    ]);
    const pending = p.pending || [];
    _studentActivities = h.items || [];
    renderStudentActivityCalendar();
    renderStudentActivityDay();
    renderActivityPending(pending);
    renderActivityHistory(_studentActivities);
    if (autoPopup && !_activityPopupOpen) {
      const fresh = pending.filter(a => !_activityDismissed.has(a.activity_id));
      if (fresh.length) {
        _activityPopupQueue = fresh.slice(1);
        openActivityPopup(fresh[0]);
      }
    }
  } catch (e) {
    const box = $("#activityPendingBox");
    if (box) box.innerHTML = `<div class="hint">活动签到加载失败：${esc(e.message || "请稍后重试")}</div>`;
  }
}

function bindStudentActivities() {
  $("#actModalLater")?.addEventListener("click", () => {
    if (_activityPopupCurrent) _activityDismissed.add(_activityPopupCurrent.activity_id);
    closeActivityPopup();
  });
  $("#actModalSubmit")?.addEventListener("click", submitActivityCheckin);
  $("#activityCheckinModal")?.addEventListener("click", (e) => {
    if (e.target.id === "activityCheckinModal") {
      if (_activityPopupCurrent) _activityDismissed.add(_activityPopupCurrent.activity_id);
      closeActivityPopup();
    }
  });
}
