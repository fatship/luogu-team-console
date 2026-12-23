// 家长中心前端逻辑（原生 JS，无构建步骤）

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let CURRENT_MONTH = "";
let CHILD = {};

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
  if (tab === "contests") loadContests();
  if (tab === "groups") loadGroups();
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
    const list = items.map(it => `
      <a class="cal-item" href="https://www.luogu.com.cn/problem/${encodeURIComponent(it.pid)}"
         target="_blank" rel="noopener"
         title="${esc(it.title || it.pid)} · 难度 ${esc(it.band || "未知")}">
        <span>${esc(it.pid)}</span>
        ${it.difficulty === null || it.difficulty === undefined ? "" : `<span class="cal-diff" style="background:${it.color}">${esc(it.band)}</span>`}
      </a>`).join("");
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
    const data = await api("/completed?month=" + encodeURIComponent(CURRENT_MONTH));
    $("#monthLabel").textContent = `${data.month}（共 ${data.total} 题，${data.active_days} 天有练习）`;
    renderCalendar(data.month, data.days || {});
  } catch (err) {
    $("#monthLabel").textContent = "加载失败：" + err.message;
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

async function loadGroups() {
  try {
    const data = await api("/groups");
    const groups = data.groups || [];
    $("#groupSummary").textContent = `${groups.length} 个`;
    $("#groupList").innerHTML = groups.map(g => {
      const r = g.ranks || {};
      const my = g.my || {};
      const rankText = (v) => (v ? `第 ${v} 名` : "—");
      return `
      <div class="row-item admin-row" style="border-left:4px solid ${esc(g.color || "#3b82f6")}">
        <div>
          <div class="name">${esc(g.name)} <span class="tag">${g.member_count} 人</span></div>
          <div class="sub">
            累计做题排名 ${rankText(r.solved)} · 本月排名 ${rankText(r.solved_month)} ·
            内容评分排名 ${rankText(r.content_score)} · 比赛积分排名 ${rankText(r.contest_points)}
          </div>
          <div class="sub">
            我的数据：累计 ${my.solved_count ?? 0} 题 · 本月 ${my.month_solved_count ?? 0} 题 ·
            内容评分 ${my.content_score ?? 0} · 比赛积分 ${my.contest_points ?? 0} ·
            练习状态 ${esc(my.practice_status_label || "—")}
          </div>
        </div>
        <div class="spacer"></div>
        <div class="sub">最近提交 ${esc(fmtDate(my.last_submit_at))}</div>
      </div>`;
    }).join("") || `<div class="hint">孩子暂未加入任何兴趣组。</div>`;
  } catch (err) {
    $("#groupSummary").textContent = "加载失败：" + err.message;
  }
}

// ---------- 事件绑定 ----------
$$("#parentNav .nav-btn").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("#prevMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH || currentMonth(), -1)));
$("#nextMonth").addEventListener("click", () => loadCompleted(shiftMonth(CURRENT_MONTH || currentMonth(), 1)));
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
  showTab(["overview", "completed", "contests", "groups"].includes(hash) ? hash : "overview");
})();
