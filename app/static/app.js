// 信息学教练工作台 前端逻辑（原生 JS，无构建步骤，无外部依赖）

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  setTimeout(() => t.classList.add("hidden"), 2800);
}

// 当前选中的团队（洛谷团队 ID）。所有数据类请求自动带上 team_id，实现团队隔离。
let CURRENT_TEAM = Number(localStorage.getItem("current_team") || 0) || null;
let _teamsCache = [];
let ADMIN_ME = null;

function withTeam(path) {
  if (!CURRENT_TEAM) return "/api" + path;
  return "/api" + path + (path.includes("?") ? "&" : "?") + "team_id=" + CURRENT_TEAM;
}

async function api(path, opts = {}) {
  const res = await fetch(withTeam(path), {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  // 会话失效：整个工作台都需要管理员登录，直接回登录页并记住当前位置
  if (res.status === 401) {
    const target = location.pathname + location.search + location.hash;
    location.href = "/admin/login?mode=admin&next=" + encodeURIComponent(target);
    return { ok: false, message: "登录已失效，正在跳转登录页" };
  }
  try {
    const data = await res.json();
    // 后端 HTTPException 返回 {detail: "..."}；统一补到 message，便于各页面 toast 统一展示
    if (!res.ok && data && !data.message && data.detail) data.message = data.detail;
    return data;
  }
  catch (e) { return { ok: false, message: "响应解析失败" }; }
}

// 上传文件（FormData）：不设置 Content-Type，由浏览器自动补 multipart boundary
async function apiForm(path, opts = {}) {
  const res = await fetch(withTeam(path), {
    ...opts,
    headers: { ...(opts.headers || {}) },
  });
  if (res.status === 401) {
    const target = location.pathname + location.search + location.hash;
    location.href = "/admin/login?mode=admin&next=" + encodeURIComponent(target);
    return { ok: false, message: "登录已失效，正在跳转登录页" };
  }
  try {
    const data = await res.json();
    if (!res.ok && data && !data.message && data.detail) data.message = data.detail;
    return data;
  }
  catch (e) { return { ok: false, message: "响应解析失败" }; }
}

// 切换当前团队：记住选择并刷新当前页面
async function switchTeam(teamId) {
  CURRENT_TEAM = teamId ? Number(teamId) : null;
  if (CURRENT_TEAM) localStorage.setItem("current_team", String(CURRENT_TEAM));
  else localStorage.removeItem("current_team");
  await loadTeamSwitcher();
  refreshCurrentPage();
  const label = $("#teamSwitcher").selectedOptions[0]?.textContent || teamId;
  toast("已切换团队：" + label);
}

async function loadTeamSwitcher() {
  _teamsCache = await api("/teams");
  const sel = $("#teamSwitcher");
  // 若当前团队不在列表或尚无数据，回退到第一个已同步团队
  const valid = _teamsCache.filter(t => t.member_count > 0);
  const pool = valid.length ? valid : _teamsCache;
  if (!CURRENT_TEAM || !pool.some(t => t.luogu_team_id === CURRENT_TEAM)) {
    CURRENT_TEAM = pool.length ? pool[0].luogu_team_id : null;
    if (CURRENT_TEAM) localStorage.setItem("current_team", String(CURRENT_TEAM));
    else localStorage.removeItem("current_team");
  }
  sel.innerHTML = _teamsCache.map(t =>
    `<option value="${t.luogu_team_id}" ${t.luogu_team_id === CURRENT_TEAM ? "selected" : ""}>${esc(t.name)}（${t.luogu_team_id}）</option>`
  ).join("");
  const cur = _teamsCache.find(t => t.luogu_team_id === CURRENT_TEAM);
  $("#teamName").textContent = cur ? cur.name + ` · ${cur.student_count} 人` : "未选择团队";
}

function fmtTime(dt) {
  if (!dt) return "—";
  const raw = String(dt);
  // 后端所有时间在库内均为 UTC，导出时通常不带时区后缀。
  // 按 UTC 解析（补 Z）再交给浏览器转本地时区显示，否则会早 8 小时。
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
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ================= 管理员会话 =================
async function loadAdminInfo() {
  const me = await api("/auth/me");
  ADMIN_ME = me || null;
  if (me && me.username) $("#adminName").textContent = me.username;
  const tag = $("#adminRoleTag");
  if (tag && me) {
    tag.textContent = me.role_label || "内容管理员";
    tag.className = "tag" + (me.is_sysadmin ? " ok" : "");
  }
  if (me && me.is_sysadmin) {
    document.querySelectorAll(".nav-btn").forEach(b => {
      if (b.dataset.page !== "settings") b.classList.add("hidden");
    });
    document.querySelectorAll(".team-switcher, #teamName").forEach(el => el.classList.add("hidden"));
  }
}

async function logoutAdmin() {
  await api("/auth/logout", { method: "POST" });
  location.href = "/login";
}

function openPwdModal() {
  $("#oldPwd").value = "";
  $("#newPwd").value = "";
  $("#confirmPwd").value = "";
  $("#pwdModal").classList.remove("hidden");
  $("#oldPwd").focus();
}
function closePwdModal() { $("#pwdModal").classList.add("hidden"); }

async function savePwd() {
  const old_password = $("#oldPwd").value;
  const new_password = $("#newPwd").value;
  const confirm_password = $("#confirmPwd").value;
  if (!old_password || !new_password) { toast("请填写当前密码和新密码"); return; }
  if (new_password.length < 6) { toast("新密码至少 6 位"); return; }
  if (new_password !== confirm_password) { toast("两次输入的新密码不一致"); return; }
  const data = await api("/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ old_password, new_password }),
  });
  toast(data.message || data.detail || "修改失败");
  if (data.ok) {
    closePwdModal();
    // 其他会话已失效；当前会话保持登录，主动刷新一次以确认状态
    loadAdminInfo();
  }
}

// ================= 全局活跃度过滤 =================
// 顶部导航统一控制，影响成员管理 / 算法画像 / 做题时间统计等栏目
let GLOBAL_ACTIVE = ""; // "" | "14" | "30" | "180"
function activeDays() { return GLOBAL_ACTIVE ? Number(GLOBAL_ACTIVE) : null; }
function isActive(lastSubmit, days = activeDays()) {
  if (!days) return true;
  if (!lastSubmit) return false;
  // 后端返回的是无时区后缀的 UTC 时间，补 Z 避免浏览器按本地时区解析产生偏差
  const raw = String(lastSubmit);
  const utc = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw + "Z";
  const diff = Date.now() - new Date(utc).getTime();
  return diff >= 0 && diff <= days * 86400000;
}
function activeLabel() {
  return { "14": "近14天活跃", "30": "近30天活跃", "180": "近180天活跃" }[GLOBAL_ACTIVE] || "全部学生";
}
function currentPage() { return location.hash.replace("#", "") || "home"; }
function refreshCurrentPage() {
  const loader = PAGE_LOADERS[currentPage()];
  if (loader) loader();
}

// ================= 页面路由 =================
const PAGE_LOADERS = {
  home: loadHome,
  teams: loadTeamsPage,
  groups: loadGroupsPage,
  members: loadMembersPage,
  profile: loadProfilePage,
  stats: loadStatsPage,
  awards: loadAwardsPage,
  scoreboard: loadScoreboardPage,
  ops: loadOpsPage,
  settings: loadSettingsPage,
};

function showPage(name) {
  $$(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.page === name));
  $$(".page").forEach(p => p.classList.toggle("hidden", p.id !== "page-" + name));
  if (PAGE_LOADERS[name]) PAGE_LOADERS[name]();
  if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function bindNav() {
  $$(".nav-btn").forEach(b => b.addEventListener("click", () => showPage(b.dataset.page)));
  $$("[data-goto]").forEach(b => b.addEventListener("click", () => showPage(b.dataset.goto)));
  window.addEventListener("hashchange", () => {
    const p = location.hash.replace("#", "");
    if (PAGE_LOADERS[p]) showPage(p);
  });
}

// ================= 首页 =================
async function loadDashboard() {
  if (ADMIN_ME && ADMIN_ME.is_sysadmin) {
    $("#credStatus").textContent = "系统管理员";
    $("#overview").innerHTML = `<div class="card"><div class="lbl">当前为系统管理员账号，负责管理员账号的增删与账号类型分配；团队、学生等教学内容请使用内容管理员账号登录。"></div></div>`;
    return;
  }
  const cfg = await api("/config");
  $("#credStatus").textContent = cfg.has_credentials
    ? `✔ 洛谷账号：${cfg.luogu_name || cfg.luogu_uid || "已绑定"}`
    : "⚠ 未绑定洛谷凭证";
  if (!cfg.has_credentials) {
    $("#overview").innerHTML = `<div class="card"><div class="lbl">当前管理员尚未绑定洛谷账号凭证，请先到「🔐 系统设置」绑定，再到「团队管理」添加团队。</div></div>`;
    return;
  }
  const d = await api("/dashboard");
  if (!d || !d.team) {
    $("#overview").innerHTML = `<div class="card"><div class="lbl">当前账号名下还没有团队，请到「团队管理」添加绑定洛谷账号有管理员权限的团队，再同步成员。</div></div>`;
    return;
  }
  $("#overview").innerHTML = `
    <div class="card"><div class="num">${d.member_count}</div><div class="lbl">团队成员</div></div>
    <div class="card"><div class="num">${d.student_count ?? 0}</div><div class="lbl">学生档案</div></div>
    <div class="card"><div class="num">${d.assignment_count}</div><div class="lbl">作业 / 训练</div></div>
    <div class="card"><div class="num" style="color:var(--danger)">${d.alert_count}</div><div class="lbl">预警</div></div>`;
}

async function loadNotices() {
  const n = await api("/notices");
  const nc = n.counts || {};
  $("#needClassBadge").textContent = nc.need_class ?? 0;
  $("#lowActiveBadge").textContent = nc.low_active ?? 0;
  const need = n.need_class || [];
  $("#needClassList").innerHTML = need.length
    ? need.slice(0, 20).map(x => `
        <div class="notice-item">
          <a href="https://www.luogu.com.cn/user/${x.luogu_uid}" target="_blank" rel="noopener">${esc(x.name)}</a>
          <span class="sub">@${esc(x.luogu_name)}</span>
          <button class="mini" onclick="openEditById(${x.student_id})">确认</button>
        </div>`).join("") + (need.length > 20 ? `<div class="hint">另有 ${need.length - 20} 人…到「社团成员管理」查看</div>` : "")
    : `<div class="hint">所有学生班级已确认 ✔</div>`;
  const low = n.low_active || [];
  $("#lowActiveList").innerHTML = low.length
    ? low.slice(0, 20).map(x => `
        <div class="notice-item">
          <a href="https://www.luogu.com.cn/user/${x.luogu_uid}" target="_blank" rel="noopener">${esc(x.name)}</a>
          <span class="tag danger">${esc(x.reason || "练习偏少")}</span>
          <button class="mini danger" onclick="retireStudent(${x.student_id}, '${esc(x.name)}')" title="加入退队名单后不再计入团队统计">退队</button>
        </div>`).join("") + (low.length > 20 ? `<div class="hint">另有 ${low.length - 20} 人…</div>` : "")
    : `<div class="hint">暂无低练习状态学生 ✔</div>`;
}

// ===== 退队名单 =====
async function loadRetired() {
  const list = await api("/retired");
  $("#retiredBadge").textContent = list.length;
  const box = $("#retiredList");
  if (!list.length) { box.innerHTML = `<div class="hint">退队名单为空。可在上方「低练习状态学生」中把学生加入名单。</div>`; return; }
  box.innerHTML = list.map(x => `
    <div class="row-item">
      <div>
        <div class="name"><a href="https://www.luogu.com.cn/user/${x.luogu_uid}" target="_blank" rel="noopener">${esc(x.name)}</a></div>
        <div class="sub">${esc(x.grade || "待确定")} ${esc(x.class_name)} · @${esc(x.luogu_name)} · 已完成 ${x.solved_count} 题</div>
      </div>
      <div class="spacer"></div>
      <button class="mini" onclick="restoreStudent(${x.student_id}, '${esc(x.name)}')">移出名单</button>
    </div>`).join("");
}

async function retireStudent(studentId, name) {
  if (!confirm(`将「${name}」加入退队名单？该学生将不再计入本团队任何统计。`)) return;
  const data = await api("/retired", { method: "POST", body: JSON.stringify({ student_ids: [studentId], left_team: true }) });
  toast(data.message);
  if (data.ok) refreshCurrentPage();
}

async function restoreStudent(studentId, name) {
  if (!confirm(`将「${name}」移出退队名单，恢复计入团队统计？`)) return;
  const data = await api("/retired", { method: "POST", body: JSON.stringify({ student_ids: [studentId], left_team: false }) });
  toast(data.message);
  if (data.ok) refreshCurrentPage();
}

async function loadAlerts() {
  const list = await api("/monitor/alerts");
  const box = $("#alerts");
  $("#alertBadge").textContent = list.length;
  if (!list.length) { box.innerHTML = `<div class="hint">暂无预警。</div>`; return; }
  box.innerHTML = list.slice(0, 15).map(a => `
    <div class="row-item">
      <span class="tag ${a.severity === "danger" ? "danger" : "warning"}">${a.severity === "danger" ? "危险" : "注意"}</span>
      <div class="sub">${esc(a.message)}</div>
    </div>`).join("");
}

async function loadHome() {
  await Promise.all([loadDashboard(), loadNotices(), loadAlerts(), loadRetired()]);
}

// ================= 成员管理页 =================
let _students = [];
let _retiredStudents = [];
let _classes = [];
let _activeSort = null; // null | "desc" | "asc"，按「最近活跃」排序
let _studentPage = 1;   // 学生档案表当前页

const PRACTICE_TAG = {
  active: ["ok", "积极"],
  improve: ["info", "待提升"],
  passive: ["warning", "消极练习"],
  none: ["danger", "无自主练习"],
};

function activeCellOf(s) {
  if (!s.last_active_at) {
    return `<span class="tag muted">无题库提交</span>`;
  }
  const [cls, label] = PRACTICE_TAG[s.practice_status] || ["", s.practice_label || "—"];
  const days = s.active_days ?? 0;
  return `<div class="sub">${fmtTime(s.last_active_at)}</div>
          <span class="tag ${cls}">${esc(label)} · ${days}天前</span>`;
}

function solvedOf(s, window) {
  if (window === "30") return s.solved_30d ?? 0;
  if (window === "180") return s.solved_180d ?? 0;
  return s.solved_count ?? 0;
}

async function renderStudents() {
  const retired = $("#studentScope").value === "retired";
  const grade = $("#gradeFilter").value;
  const cls = $("#classFilter").value;
  const window = $("#solvedWindow").value;
  const minRaw = $("#solvedMin").value.trim();
  const maxRaw = $("#solvedMax").value.trim();
  const min = minRaw === "" ? null : Number(minRaw);
  const max = maxRaw === "" ? null : Number(maxRaw);
  const kw = ($("#studentSearch").value || "").trim().toLowerCase();
  const activeSel = $("#activeFilter").value;
  // 退队名单接口只提供累计完成题数，时间窗筛选在退队视图下禁用
  $("#solvedWindow").disabled = retired;
  $("#solvedMin").disabled = retired;
  $("#solvedMax").disabled = retired;
  $("#activeFilter").disabled = retired;
  const source = retired ? _retiredStudents : _students;
  const rows = source.filter(s => {
    if (grade && s.grade !== grade) return false;
    if (cls && s.class_name !== cls) return false;
    if (!retired && !isActive(s.last_submit_at)) return false;
    if (!retired && activeSel) {
      const days = s.active_days;
      if (activeSel === "90") {
        if (days === null || days === undefined || days < 90) return false;
      } else if (days === null || days === undefined || days > Number(activeSel)) {
        return false;
      }
    }
    if (!retired && (min !== null || max !== null)) {
      const n = solvedOf(s, window);
      if (min !== null && n < min) return false;
      if (max !== null && n > max) return false;
    }
    if (kw && !`${s.name} ${s.luogu_name} ${s.remark || ""} ${s.grade || ""} ${s.class_name}`.toLowerCase().includes(kw)) return false;
    return true;
  });
  // 学生按本月已解题数降序排列；退队名单无本月统计，改按累计数降序
  rows.sort((a, b) => {
    if (_activeSort && !retired) {
      const av = a.last_active_at ? new Date(a.last_active_at).getTime() : -Infinity;
      const bv = b.last_active_at ? new Date(b.last_active_at).getTime() : -Infinity;
      if (av !== bv) return _activeSort === "desc" ? bv - av : av - bv;
      return String(a.name || "").localeCompare(String(b.name || ""), "zh-CN");
    }
    const av = retired ? (a.solved_count ?? 0) : (a.solved_month ?? 0);
    const bv = retired ? (b.solved_count ?? 0) : (b.solved_month ?? 0);
    return bv - av || String(a.name || "").localeCompare(String(b.name || ""), "zh-CN");
  });
  const pageSize = Number($("#studentPageSize")?.value) || 50;
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  if (_studentPage > totalPages) _studentPage = totalPages;
  const pageRows = rows.slice((_studentPage - 1) * pageSize, _studentPage * pageSize);
  const pager = $("#studentPager");
  if (pager) {
    if (totalPages <= 1) {
      pager.innerHTML = `共 ${rows.length} 人 · 每页 ${pageSize} 条`;
    } else {
      pager.innerHTML = `共 ${rows.length} 人 · 每页 ${pageSize} 条 · 第 ${_studentPage}/${totalPages} 页
        <button class="mini" type="button" onclick="goStudentPage(1)" ${_studentPage === 1 ? "disabled" : ""}>首页</button>
        <button class="mini" type="button" onclick="goStudentPage(${_studentPage - 1})" ${_studentPage === 1 ? "disabled" : ""}>上一页</button>
        <button class="mini" type="button" onclick="goStudentPage(${_studentPage + 1})" ${_studentPage === totalPages ? "disabled" : ""}>下一页</button>
        <button class="mini" type="button" onclick="goStudentPage(${totalPages})" ${_studentPage === totalPages ? "disabled" : ""}>末页</button>`;
    }
  }
  const activeHeader = $("#activeHeader");
  if (activeHeader) {
    activeHeader.textContent = _activeSort === "desc" ? "最近活跃 ↓"
      : _activeSort === "asc" ? "最近活跃 ↑" : "最近活跃";
    activeHeader.classList.toggle("sorted", !!_activeSort);
  }
  $("#solvedHeader").textContent = retired ? "已解题" :
    (window === "30" ? "近30天完成" : window === "180" ? "近180天完成" : "已解题");
  $("#filterCount").textContent = `显示 ${rows.length} / ${source.length} 人（${retired ? "退队名单" : activeLabel()}）· 每页 ${pageSize} 条`;
  const body = $("#studentsBody");
  if (!pageRows.length) { body.innerHTML = `<tr><td colspan="10" class="hint">没有符合条件的学生。</td></tr>`; return; }
  body.innerHTML = pageRows.map(s => {
    const gradeTag = !s.grade || s.grade === "待确定"
      ? `<span class="tag warning">待确定</span>` : `<span class="tag">${esc(s.grade)}</span>`;
    const clsTag = s.class_name === "待确定"
      ? `<span class="tag warning">${s.class_name}</span>` : `<span class="tag">${esc(s.class_name)}</span>`;
    const actions = retired
      ? `<button class="mini primary" onclick="restoreStudent(${s.student_id}, '${esc(s.name)}')">恢复计入</button>`
      : `<button class="mini" onclick="syncOneStudent(${s.luogu_uid}, this)">更新提交</button>
         <button class="mini" onclick="goProfile(${s.luogu_uid})">画像</button>
         <button class="mini" onclick="openEdit(${s.id})">编辑</button>
         <button class="mini" onclick="resetStudentPassword(${s.id}, '${esc(s.name || s.luogu_name)}')">重置密码</button>
         <button class="mini danger" onclick="retireStudent(${s.id}, '${esc(s.name || s.luogu_name)}')">退队</button>`;
    return `<tr>
      <td class="name">${esc(s.name || "—")}</td>
      <td>${gradeTag}</td>
      <td>${clsTag}</td>
      <td><a href="https://www.luogu.com.cn/user/${s.luogu_uid}" target="_blank" rel="noopener">${esc(s.luogu_name)}</a></td>
      <td class="sub">${esc(s.remark || "—")}</td>
      <td>${retired ? (s.solved_count ?? 0) : solvedOf(s, window)}</td>
      <td>${retired ? "—" : (s.solved_month ?? 0)}</td>
      <td class="sub" title="${esc(fmtTime(s.last_submit_at))}">${fmtDate(s.last_submit_at)}</td>
      <td class="sub">${retired ? "—" : activeCellOf(s)}</td>
      <td>${actions}</td>
    </tr>`;
  }).join("");
}

function goStudentPage(n) {
  _studentPage = Math.max(1, Number(n) || 1);
  renderStudents();
}

function onStudentFilterChange() {
  _studentPage = 1;
  renderStudents();
}

function toggleRawMembers() {
  const panel = $("#rawMembersPanel");
  const btn = $("#toggleRawMembers");
  if (!panel || !btn) return;
  const hidden = panel.classList.toggle("hidden");
  btn.textContent = hidden ? "显示" : "隐藏";
}

async function loadVersion() {
  try {
    const v = await api("/version");
    if (v && v.version) $("#appVersion").textContent = v.version;
    if (v && v.updated_at) $("#appUpdated").textContent = v.updated_at;
  } catch (_) { /* 页脚信息非关键，失败时保留默认占位 */ }
}

async function loadStudents() {
  _studentPage = 1;
  const [list, retired, classes, dash] = await Promise.all([
    api("/students"), api("/retired"), api("/students/classes"), api("/dashboard"),
  ]);
  _students = list;
  _retiredStudents = retired;
  _classes = classes;
  const roster = [...list, ...retired];
  // 班级选项：在队班级 + 退队名单中出现的班级
  const sel = $("#classFilter");
  const cur = sel.value;
  const classCounts = {};
  roster.forEach(s => { const c = s.class_name || "待确定"; classCounts[c] = (classCounts[c] || 0) + 1; });
  sel.innerHTML = `<option value="">全部班级</option>` +
    Object.keys(classCounts).sort().map(c =>
      `<option value="${esc(c)}">${esc(c)} (${classCounts[c]})</option>`).join("");
  sel.value = cur;
  // 年级选项基于在队 + 退队全部档案
  const gradeSel = $("#gradeFilter");
  const gradeCur = gradeSel.value;
  const gradeCounts = {};
  roster.forEach(s => { const g = s.grade || "待确定"; gradeCounts[g] = (gradeCounts[g] || 0) + 1; });
  const order = ["一年级","二年级","三年级","四年级","五年级","六年级","初一","初二","初三","高一","高二","高三","毕业","待确定"];
  const grades = Object.keys(gradeCounts).sort((a, b) => {
    const ia = order.indexOf(a), ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  gradeSel.innerHTML = `<option value="">全部年级</option>` +
    grades.map(g => `<option value="${esc(g)}">${esc(g)} (${gradeCounts[g]})</option>`).join("");
  gradeSel.value = gradeCur;
  const unknownGrade = gradeCounts["待确定"] || 0;
  const unknownClass = dash.unknown_class_count ?? 0;
  $("#studentSummary").textContent = `在队 ${list.length} 人 · 退队 ${retired.length} 人`
    + (unknownGrade ? ` · ${unknownGrade} 人待确定年级` : "")
    + (unknownClass ? ` · ${unknownClass} 人待确定班级` : "");
  renderStudents();
}

async function syncTeamRemarks() {
  if (!confirm("从洛谷同步当前团队的备注名称，并智能更新学生姓名？\n已确认的年级、班级以及手动修正过的姓名不会被覆盖；只有「待确定」的字段会用备注补全。")) return;
  const btn = $("#syncRemarks");
  btn.disabled = true; btn.textContent = "同步中…";
  const data = await api("/sync/students", { method: "POST" });
  btn.disabled = false; btn.textContent = "同步团队备注/姓名";
  toast(data.message || "同步完成");
  if (data.ok) {
    await loadStudents();
    loadNotices();
  }
}

async function syncOneStudent(uid, btn) {
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "同步中…";
  const data = await api(`/sync/submissions?uid=${uid}`, { method: "POST" });
  btn.disabled = false; btn.textContent = old;
  toast(data.message || "更新完成");
  if (data.ok) {
    await loadStudents();
    loadNotices();
  }
}

async function resetStudentPassword(studentId, name) {
  if (!confirm(`确认重置「${name}」的登录密码？\n\n密码将恢复为洛谷用户名，该学生下次登录会被强制要求修改密码并确认班级信息，同时现有登录会话立即失效。`)) return;
  const data = await api(`/students/${studentId}/reset-password`, { method: "POST" });
  toast(data.message || data.detail || "重置失败");
}

async function loadMembers() {
  const list = await api("/members");
  const box = $("#members");
  if (!list.length) { box.innerHTML = `<div class="hint">暂无成员。</div>`; return; }
  box.innerHTML = list.map(m => `
    <div class="row-item">
      <div><div class="name">${esc(m.luogu_name)}</div>
        <div class="sub">UID ${m.luogu_uid} · ${esc(m.role)}${m.team_nickname ? " · " + esc(m.team_nickname) : ""}</div>
        <div class="sub">最近提交：${fmtTime(m.last_submit_at)}</div></div>
      <div class="spacer"></div>
      <span class="tag ${m.last_submit_at ? "ok" : "warning"}">${m.last_submit_at ? "活跃" : "无记录"}</span>
    </div>`).join("");
}

async function loadMembersPage() {
  await Promise.all([loadStudents(), loadMembers(), fillClassSelects()]);
}

function goProfile(uid) {
  showPage("profile");
  setTimeout(() => {
    const sel = $("#profileStudent");
    if (sel) { sel.value = String(uid); loadOneProfile(); }
  }, 100);
}

function openEditById(id) {
  const s = _students.find(x => x.id === id);
  if (s) { showPage("members"); setTimeout(() => openEdit(id), 100); }
  else toast("请先到成员管理页刷新学生档案");
}

function setSelectValue(select, value) {
  // 旧数据里可能有下拉列表之外的班级写法（如「一班」），临时补一个选项避免被清空
  if (value && !Array.from(select.options).some(o => o.value === value)) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = value;
    select.appendChild(opt);
  }
  select.value = value;
}

function openEdit(id) {
  const s = _students.find(x => x.id === id);
  if (!s) return;
  $("#editId").value = s.id;
  $("#editName").value = s.name || "";
  $("#editGrade").value = s.grade || "待确定";
  setSelectValue($("#editClass"), s.class_name || "待确定");
  $("#editNotes").value = s.notes || "";
  $("#editModal").classList.remove("hidden");
}
function closeEdit() { $("#editModal").classList.add("hidden"); }

async function saveEdit() {
  const data = await api("/students/" + Number($("#editId").value), {
    method: "PUT",
    body: JSON.stringify({
      name: $("#editName").value.trim(),
      grade: $("#editGrade").value,
      class_name: $("#editClass").value.trim(),
      notes: $("#editNotes").value,
    }),
  });
  toast(data.message);
  if (data.ok) { closeEdit(); loadStudents(); loadNotices(); fillClassSelects(); }
}

// ================= 9 月一键升级 =================
let _upgradeData = null;

async function openUpgradePreview() {
  const data = await api("/grades/upgrade-preview");
  if (!data || !Array.isArray(data.plans)) { toast(data?.message || "加载升级预览失败"); return; }
  _upgradeData = data;
  const summary = Object.entries(data.summary || {})
    .map(([k, v]) => `${k}：${v} 人`).join("；") || "暂无可升级学生";
  const warn = data.already_upgraded
    ? `⚠ 本升级季已于 ${data.last_upgrade_at ? data.last_upgrade_at.slice(0, 10) : "此前"} 执行过升级，为避免连升两级已锁定；如确需重升请联系管理员。 `
    : "";
  $("#upgradeSummary").textContent = `${warn}共 ${data.total} 人可升级，其中 ${data.graduating} 人毕业。${summary}`;
  const body = $("#upgradePlans");
  body.innerHTML = data.plans.length
    ? data.plans.map(p => `<tr>
        <td class="name">${esc(p.name)}</td>
        <td>${esc(p.grade)}</td>
        <td>${esc(p.class_name)}</td>
        <td>${p.will_graduate
          ? '<span class="tag grad">毕业（移出统计）</span>'
          : `<span class="tag ok">${esc(p.next_grade)}</span>`}</td>
      </tr>`).join("")
    : `<tr><td colspan="4" class="hint">当前团队没有需要升级的学生。</td></tr>`;
  $("#confirmUpgrade").disabled = data.total === 0 || data.already_upgraded;
  $("#upgradeModal").classList.remove("hidden");
}

function closeUpgrade() { $("#upgradeModal").classList.add("hidden"); }

async function confirmUpgrade() {
  if (!_upgradeData || !_upgradeData.total) return;
  const msg = `确认执行升级？共 ${_upgradeData.total} 人，其中 ${_upgradeData.graduating} 人将毕业并移出统计。`;
  if (!confirm(msg)) return;
  const btn = $("#confirmUpgrade");
  btn.disabled = true; btn.textContent = "升级中…";
  const data = await api("/grades/upgrade", {
    method: "POST", body: JSON.stringify({ confirm: true }),
  });
  btn.disabled = false; btn.textContent = "确认升级";
  toast(data.message || "升级完成");
  if (data.ok) {
    closeUpgrade();
    await loadStudents();
    loadNotices();
    loadRetired();
    loadTeamSwitcher();
    loadTeamsPage();
  }
}

// ================= 画像页 =================
async function fillClassSelects() {
  const classes = await api("/students/classes");
  for (const selId of ["#statsClass"]) {
    const sel = $(selId);
    if (!sel) continue;
    const cur = sel.value;
    sel.innerHTML = `<option value="">全部班级</option>` +
      classes.map(c => `<option value="${esc(c.class_name)}">${esc(c.class_name)}</option>`).join("");
    sel.value = cur;
  }
}

async function fillProfileStudents() {
  const list = await api("/students");
  const filtered = list.filter(s => isActive(s.last_submit_at));
  const sel = $("#profileStudent");
  const cur = sel.value;
  sel.innerHTML = `<option value="">— 选择学生（${activeLabel()}，共 ${filtered.length} 人）—</option>` +
    filtered.map(s => `<option value="${s.luogu_uid}">${esc(s.class_name === "待确定" && (!s.grade || s.grade === "待确定") ? s.name : `${s.grade && s.grade !== "待确定" ? s.grade + " " : ""}${s.class_name === "待确定" ? "" : s.class_name + " · "}${s.name}`)}</option>`).join("");
  const keep = filtered.some(s => String(s.luogu_uid) === cur);
  sel.value = keep ? cur : "";
  // 切换活跃度后若原学生已不在范围内，清空旧画像，避免显示不一致的数据
  if (!keep) $("#profileView").innerHTML = `<div class="hint">请选择一位学生。</div>`;
  return { list, filtered };
}

function renderProfile(p, name) {
  const diff = p.difficulty || {}, tags = p.tags || {};
  const diffMax = Math.max(1, ...Object.values(diff));
  const diffBars = Object.keys(diff).length
    ? Object.entries(diff).sort((a,b) => b[1]-a[1]).map(([k,v]) => `
        <div class="bar-row"><span class="bar-label">${esc(k)}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${v/diffMax*100}%"></div></div>
          <span class="bar-val">${v}</span></div>`).join("")
    : `<div class="hint">暂无难度数据</div>`;
  const tagHtml = Object.keys(tags).length
    ? Object.entries(tags).slice(0, 30).map(([k,v]) => `<span class="tag algo">${esc(k)} ×${v}</span>`).join("")
    : `<div class="hint">暂无算法标签（先到「更新操作」同步练习状态）</div>`;
  const strongHtml = (p.strong_algorithms || []).length
    ? p.strong_algorithms.map(a => `<span class="tag strong">${esc(a)}</span>`).join("")
    : `<span class="hint">暂不明显</span>`;
  const recHtml = (p.recommend_algorithms || []).length
    ? p.recommend_algorithms.map(a => `<span class="tag rec">${esc(a)}</span>`).join("")
    : `<span class="hint">建议多刷不同类型题目</span>`;
  $("#profileView").innerHTML = `
    <div class="profile-summary">
      <div class="pstat"><div class="num">${p.solved_count ?? 0}</div><div class="lbl">已完成题目</div></div>
      <div class="pstat"><div class="num">${(p.strong_algorithms || []).length}</div><div class="lbl">擅长算法</div></div>
      <div class="pstat"><div class="num">${Object.keys(tags).length}</div><div class="lbl">涉及算法</div></div>
    </div>
    <div class="grid-2 profile-grid">
      <div class="pbox"><h4>难度分布</h4>${diffBars}</div>
      <div class="pbox"><h4>擅长算法</h4><div class="tag-cloud">${strongHtml}</div>
        <h4 style="margin-top:14px">推荐练习方向</h4><div class="tag-cloud">${recHtml}</div></div>
    </div>
    <div class="pbox"><h4>算法标签（完成题目数）</h4><div class="tag-cloud">${tagHtml}</div></div>`;
}

async function loadOneProfile() {
  const uid = $("#profileStudent").value;
  const view = $("#profileView");
  if (!uid) {
    view.innerHTML = `<div class="hint">请选择一位学生。</div>`;
    $("#adminContentScore").textContent = "—";
    $("#adminContentBreakdown").innerHTML = "";
    return;
  }
  const name = $("#profileStudent").selectedOptions[0]?.textContent || "该学生";
  $("#profileMeta").textContent = "加载中（首次需补全标签，稍慢）…";
  view.innerHTML = `<div class="hint">加载中…</div>`;
  const p = await api(`/students/${uid}/profile`);
  $("#profileMeta").textContent = "";
  renderProfile(p, name);
  const cs = await api(`/students/${uid}/content-score`);
  $("#adminContentScore").textContent = `${(cs.total || 0)} 分`;
  const b = cs.breakdown || {};
  $("#adminContentBreakdown").innerHTML = [
    ["已认证证书", b.certificates || 0],
    ["组内比赛名次", b.group_contests || 0],
    ["洛谷公开赛", b.luogu_contests || 0],
  ].map(([label, value]) => `<div class="score-item"><span>${esc(label)}</span><b>${value}</b></div>`).join("");
}

async function loadTeamTags(activeUids) {
  const d = await api("/students/profiles");
  const box = $("#teamTagCloud");
  // 按全局活跃度过滤：只聚合活跃学生的标签
  const totals = {};
  for (const [uid, prof] of Object.entries(d.profiles || {})) {
    if (activeUids && activeUids.size && !activeUids.has(Number(uid))) continue;
    for (const [tag, c] of Object.entries(prof.tags || {})) {
      totals[tag] = (totals[tag] || 0) + c;
    }
  }
  const items = Object.entries(totals).sort((a, b) => b[1] - a[1]).slice(0, 30);
  box.innerHTML = items.length
    ? items.map(([k,v]) => `<span class="tag algo">${esc(k)} ×${v}</span>`).join("")
    : `<div class="hint">当前活跃度范围内暂无算法数据。</div>`;
}

async function loadProfilePage() {
  const { filtered } = await fillProfileStudents();
  const activeUids = new Set(filtered.map(s => s.luogu_uid));
  await loadTeamTags(activeUids);
  if ($("#profileStudent").value) loadOneProfile();
}

// ================= 做题时间统计（纯 SVG 图表） =================
function drawBars(el, data, opt = {}) {
  const w = el.clientWidth || 600, h = opt.height || 200;
  const pad = { l: 36, r: 12, t: 12, b: 28 };
  const max = Math.max(1, ...data.map(d => d.count));
  const n = data.length;
  const slot = (w - pad.l - pad.r) / n;
  const bw = Math.max(2, slot * 0.7);
  let svg = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" xmlns="http://www.w3.org/2000/svg">`;
  // y 轴刻度
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (h - pad.t - pad.b) * i / 4;
    const val = Math.round(max * (4 - i) / 4);
    svg += `<line x1="${pad.l}" y1="${y}" x2="${w-pad.r}" y2="${y}" stroke="#eef0f3"/>
            <text x="${pad.l-6}" y="${y+4}" text-anchor="end" font-size="10" fill="#9ca3af">${val}</text>`;
  }
  data.forEach((d, i) => {
    const bh = (h - pad.t - pad.b) * d.count / max;
    const x = pad.l + i * slot + (slot - bw) / 2;
    const y = h - pad.b - bh;
    svg += `<rect x="${x}" y="${y}" width="${bw}" height="${bh}" rx="2" fill="${opt.color || '#3b82f6'}"><title>${esc(d.label ?? d.date ?? d.hour)}: ${d.count}</title></rect>`;
    // x 轴标签（间隔显示，避免拥挤）
    const step = Math.ceil(n / 12);
    if (i % step === 0 || n <= 12) {
      svg += `<text x="${x+bw/2}" y="${h-8}" text-anchor="middle" font-size="10" fill="#6b7280">${esc(String(d.label ?? d.date ?? d.hour).slice(-5))}</text>`;
    }
  });
  svg += `</svg>`;
  el.innerHTML = svg;
}

function drawTrend(el, data) {
  const w = el.clientWidth || 600, h = 220;
  const pad = { l: 36, r: 12, t: 12, b: 28 };
  const max = Math.max(1, ...data.map(d => d.count));
  const n = data.length;
  const xAt = i => pad.l + (n <= 1 ? 0 : i * (w - pad.l - pad.r) / (n - 1));
  const yAt = v => h - pad.b - (h - pad.t - pad.b) * v / max;
  let svg = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" xmlns="http://www.w3.org/2000/svg">`;
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (h - pad.t - pad.b) * i / 4;
    svg += `<line x1="${pad.l}" y1="${y}" x2="${w-pad.r}" y2="${y}" stroke="#eef0f3"/>
            <text x="${pad.l-6}" y="${y+4}" text-anchor="end" font-size="10" fill="#9ca3af">${Math.round(max*(4-i)/4)}</text>`;
  }
  if (n) {
    const pts = data.map((d, i) => `${xAt(i)},${yAt(d.count)}`).join(" ");
    const acPts = data.map((d, i) => `${xAt(i)},${yAt(d.ac)}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="#3b82f6" stroke-width="2"/>`;
    svg += `<polyline points="${acPts}" fill="none" stroke="#16a34a" stroke-width="2" stroke-dasharray="4 3"/>`;
    data.forEach((d, i) => {
      svg += `<circle cx="${xAt(i)}" cy="${yAt(d.count)}" r="2.5" fill="#3b82f6"><title>${d.date}: 提交${d.count} 完成${d.ac}</title></circle>`;
      const step = Math.ceil(n / 12);
      if (i % step === 0 || i === n - 1) {
        svg += `<text x="${xAt(i)}" y="${h-8}" text-anchor="middle" font-size="10" fill="#6b7280">${d.date.slice(5)}</text>`;
      }
    });
  }
  svg += `</svg>
    <div class="chart-legend"><span><i style="background:#3b82f6"></i>提交量</span><span><i style="background:#16a34a"></i>完成量</span></div>`;
  el.innerHTML = svg;
}

async function loadStats() {
  const days = $("#statsDays").value;
  const cls = $("#statsClass").value;
  const ad = activeDays();
  let url = `/stats/activity?days=${days}`;
  if (cls) url += `&class_name=${encodeURIComponent(cls)}`;
  if (ad) url += `&active_days=${ad}`;
  const d = await api(url);
  $("#statsSummary").innerHTML = `
    <div class="pstat"><div class="num">${d.total ?? 0}</div><div class="lbl">提交总数</div></div>
    <div class="pstat"><div class="num">${(d.daily || []).length}</div><div class="lbl">活跃天数</div></div>
    <div class="pstat"><div class="num">${(d.ranking || []).length}</div><div class="lbl">参与人数</div></div>
    <div class="pstat"><div class="num">${activeLabel()}</div><div class="lbl">活跃度范围</div></div>`;
  drawTrend($("#chartDaily"), d.daily || []);
  drawBars($("#chartWeekday"), (d.weekday || []).map(x => ({ label: x.label, count: x.count })), { color: "#8b5cf6", height: 200 });
  drawBars($("#chartHourly"), (d.hourly || []).map(x => ({ label: String(x.hour).padStart(2,"0"), count: x.count })), { color: "#f59e0b", height: 200 });
  const tb = $("#statsRanking");
  tb.innerHTML = (d.ranking || []).length
    ? d.ranking.slice(0, 30).map((r, i) => `<tr>
        <td>${i+1}</td><td class="name">${esc(r.name)}</td><td>${esc(r.class)}</td>
        <td>${r.count}</td><td>${r.ac}</td></tr>`).join("")
    : `<tr><td colspan="5" class="hint">暂无提交数据。</td></tr>`;
}

async function loadStatsPage() {
  await fillClassSelects();
  await loadStats();
}

// ================= 系统设置页 =================
async function loadSettingsPage() {
  const isSys = !!(ADMIN_ME && ADMIN_ME.is_sysadmin);
  $("#luoguPanel").classList.toggle("hidden", isSys);
  $("#adminPanel").classList.toggle("hidden", !isSys);
  if (isSys) {
    // 系统管理员只负责管理员账号管理，不参与团队数据
    $("#credStatus").textContent = "系统管理员";
    const adminData = await api("/settings/admins");
    renderAdminList(adminData);
    return;
  }
  const bindData = await api("/settings/luogu");

  const box = $("#luoguBindBox");
  $("#credStatus").textContent = (bindData && bindData.bound)
    ? `✔ 洛谷账号：${bindData.luogu_name || bindData.luogu_uid || "已绑定"}`
    : "⚠ 未绑定洛谷凭证";
  if (bindData && bindData.ok && bindData.bound) {
    $("#luoguBindSummary").textContent = "已绑定";
    box.innerHTML = `
      <div class="bind-field"><span class="bind-label">状态</span><span class="bind-value"><span class="tag ok">✔ 已绑定</span></span></div>
      <div class="bind-field"><span class="bind-label">洛谷账号</span><span class="bind-value">${esc(bindData.luogu_name || "（未获取昵称）")} · UID ${bindData.luogu_uid}</span></div>
      <div class="bind-field"><span class="bind-label">__client_id</span><span class="bind-value">${esc(bindData.client_id_masked || "—")}</span></div>
      <div class="bind-field"><span class="bind-label">名下团队</span><span class="bind-value">${bindData.team_count} 个</span></div>
      <div class="bind-field"><span class="bind-label">更新时间</span><span class="bind-value">${fmtTime(bindData.bound_at)}</span></div>`;
    $("#clearLuoguBind").disabled = false;
  } else {
    $("#luoguBindSummary").textContent = "尚未绑定";
    box.innerHTML = `<div class="hint">⚠ 尚未绑定洛谷账号凭证。绑定后才能添加团队与同步成员、练习状态、公开赛等数据。</div>`;
    $("#clearLuoguBind").disabled = true;
  }

}

function renderAdminList(adminData) {
  const list = (adminData && adminData.admins) || [];
  $("#adminListSummary").textContent = `共 ${list.length} 个管理员账号`;
  $("#adminList").innerHTML = list.map(a => `
    <div class="row-item admin-row">
      <div>
        <div class="name">${esc(a.username)} <span class="tag">${esc(a.role_label || "内容管理员")}</span> ${a.is_self ? '<span class="tag ok">当前登录</span>' : ""}</div>
        <div class="sub">${a.role === "admin" ? "系统管理员：负责管理员账号的增删，不参与团队数据" : `洛谷凭证：${a.bound ? `${esc(a.luogu_name || "已绑定")}（UID ${a.luogu_uid}）` : "未绑定"} · 名下团队 ${a.team_count} 个`}</div>
      </div>
      <div class="spacer"></div>
      ${a.is_self ? "" : `<button class="mini danger admin-del" data-id="${a.id}" data-name="${esc(a.username)}" type="button">删除账号</button>`}
    </div>`).join("") || `<div class="hint">暂无管理员账号</div>`;

  $$("#adminList .admin-del").forEach(btn => {
    btn.addEventListener("click", () => deleteAdminAccount(Number(btn.dataset.id), btn.dataset.name));
  });
}

async function saveLuoguBind() {
  const client_id = $("#bindClientId").value.trim();
  const uid = $("#bindUid").value.trim();
  if (!client_id || !uid) { toast("请填写 __client_id 和 _uid"); return; }
  const btn = $("#saveLuoguBind");
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "验证中…";
  const data = await api("/settings/luogu", { method: "PUT", body: JSON.stringify({ client_id, uid }) });
  btn.disabled = false; btn.textContent = old;
  toast(data.message || (data.ok ? "绑定成功" : "绑定失败"));
  if (data.ok) {
    $("#bindClientId").value = "";
    $("#bindUid").value = "";
    await loadSettingsPage();
    await loadTeamSwitcher();
  }
}

async function clearLuoguBind() {
  if (!confirm("确定解绑当前管理员的洛谷账号凭证吗？解绑后无法添加团队或同步数据。")) return;
  const data = await api("/settings/luogu", { method: "DELETE" });
  toast(data.message || (data.ok ? "已解绑" : "解绑失败"));
  if (data.ok) {
    await loadSettingsPage();
    await loadTeamSwitcher();
  }
}

async function addAdminAccount() {
  const username = $("#newAdminUsername").value.trim();
  const password = $("#newAdminPassword").value;
  if (!username || !password) { toast("请填写新管理员用户名和初始密码"); return; }
  if (password.length < 6) { toast("初始密码至少 6 位"); return; }
  const role = ($("#newAdminRole") || {}).value || "teacher";
  const data = await api("/settings/admins", { method: "POST", body: JSON.stringify({ username, password, role }) });
  toast(data.message || (data.ok ? "已创建" : "创建失败"));
  if (data.ok) {
    $("#newAdminUsername").value = "";
    $("#newAdminPassword").value = "";
    await loadSettingsPage();
  }
}

async function deleteAdminAccount(id, name) {
  if (!confirm(`确定删除管理员账号「${name}」吗？该账号名下必须没有团队和兴趣组，操作不可恢复。`)) return;
  const data = await api(`/settings/admins/${id}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) await loadSettingsPage();
}

// ================= 团队管理页 =================
async function loadTeamsPage() {
  await Promise.all([loadTeamSwitcher(), loadRules()]);
  if (typeof tcLoadActive === "function") await tcLoadActive();
  const teams = _teamsCache;
  $("#teamsSummary").textContent = `共 ${teams.length} 个团队 · ${teams.reduce((s,t)=>s+t.student_count,0)} 名学生`;
  const grid = $("#teamsGrid");
  if (!teams.length) { grid.innerHTML = `<div class="hint">当前管理员名下还没有团队。请先到「🔐 系统设置」绑定洛谷账号凭证，再到下方添加该洛谷账号拥有管理员权限的团队。</div>`; return; }
  grid.innerHTML = teams.map(t => {
    const synced = t.student_count > 0;
    const isCur = t.luogu_team_id === CURRENT_TEAM;
    return `<div class="team-card" style="--card-color:${isCur ? '#3b82f6' : '#94a3b8'}">
      <div class="team-card-head">
        <div>
          <div class="name">${esc(t.name)} ${isCur ? '<span class="tag ok">当前</span>' : ''}</div>
          <div class="sub">团队 ID ${t.luogu_team_id}</div>
        </div>
        ${isCur ? '' : `<button class="mini primary" onclick="switchTeam(${t.luogu_team_id})">进入</button>`}
      </div>
      <div class="team-stats">
        <div><b>${t.member_count}</b><span>成员</span></div>
        <div><b>${t.student_count}</b><span>学生档案</span></div>
        <div><b>${t.active_count}</b><span>近14天活跃</span></div>
      </div>
      <div class="team-card-foot">
        <span class="tag ${synced ? 'ok' : 'warning'}">${synced ? '已同步' : '待同步'}</span>
        <span class="hint-inline">退队 ${t.left_count || 0} · 毕业 ${t.graduated_count || 0}</span>
        <span>
          <button class="mini" onclick="syncOneTeam(${t.luogu_team_id}, this)">同步成员</button>
          <button class="mini danger" onclick="removeOneTeam(${t.luogu_team_id}, '${esc(t.name)}')">移除</button>
        </span>
      </div>
    </div>`;
  }).join("");
}

async function syncOneTeam(teamId, btn) {
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "同步中…";
  const data = await api(`/teams/${teamId}/sync`, { method: "POST" });
  btn.disabled = false; btn.textContent = old;
  toast(data.message);
  await loadTeamsPage();
}

async function removeOneTeam(teamId, name) {
  if (!confirm(`确定移除团队「${name}」(${teamId})？其成员、学生、作业数据将一并删除，且会从兴趣组中移除这些学生。`)) return;
  const data = await api(`/teams/${teamId}`, { method: "DELETE" });
  toast(data.message);
  await loadTeamSwitcher();
  loadTeamsPage();
}

// ================= 兴趣组（虚拟班级）页 =================
let _pickSelected = new Set();

async function loadGroupsPage() {
  const [groups, roster] = await Promise.all([api("/groups"), api("/students/all")]);
  _roster = roster;
  $("#groupsSummary").textContent = `共 ${groups.length} 个兴趣组`;
  const grid = $("#groupsGrid");
  if (!groups.length) {
    grid.innerHTML = `<div class="hint">还没有兴趣组。点右上「+ 新建兴趣组」，从任意团队挑选学生组成虚拟班级。</div>`;
    return;
  }
  grid.innerHTML = groups.map(g => `
    <div class="team-card" style="--card-color:${esc(g.color)}">
      <div class="team-card-head">
        <div>
          <div class="name"><span class="dot" style="background:${esc(g.color)}"></span>${esc(g.name)}</div>
          <div class="sub">${esc(g.description || '暂无描述')}</div>
        </div>
        <span class="tag">${g.member_count} 人</span>
      </div>
      <div class="group-meta">来自 ${g.team_count} 个团队 · 建于 ${fmtTime(g.created_at).slice(0,10)}</div>
      <div class="team-card-foot">
        <span>
          <button class="mini primary" onclick="openGroupDashboard(${g.id}, '${esc(g.name)}')">查看学习状态</button>
          <button class="mini" onclick="openGroupModal(${g.id})">编辑</button>
          <button class="mini danger" onclick="deleteOneGroup(${g.id}, '${esc(g.name)}')">删除</button>
        </span>
      </div>
    </div>`).join("");
}

let _roster = [];

async function openGroupModal(groupId = null) {
  $("#groupModal").classList.remove("hidden");
  await loadTeamSwitcher();
  const [roster, groups] = await Promise.all([api("/students/all"), api("/groups")]);
  _roster = roster;
  // 团队筛选下拉
  const teams = [...new Map(roster.map(s => [s.luogu_team_id, s.team_name])).entries()];
  $("#studentPickerTeam").innerHTML = `<option value="">全部团队</option>` +
    teams.map(([id, name]) => `<option value="${id}">${esc(name)}（${id}）</option>`).join("");

  if (groupId) {
    const g = groups.find(x => x.id === groupId);
    if (g) {
      $("#groupId").value = g.id;
      $("#groupName").value = g.name;
      $("#groupDesc").value = g.description || "";
      $("#groupColor").value = /^#[0-9a-fA-F]{6}$/.test(g.color) ? g.color : "#8b5cf6";
      $("#groupModalTitle").textContent = "编辑兴趣组";
      const detail = await api(`/groups/${groupId}`);
      _pickSelected = new Set((detail.members || []).flatMap(m => m.student_ids || [m.student_id]));
    }
  } else {
    $("#groupId").value = "";
    $("#groupName").value = "";
    $("#groupDesc").value = "";
    $("#groupColor").value = "#8b5cf6";
    $("#groupModalTitle").textContent = "新建兴趣组";
    _pickSelected = new Set();
  }
  renderPicker();
}

function closeGroupModal() { $("#groupModal").classList.add("hidden"); }

function renderPicker() {
  const kw = ($("#studentPickerSearch").value || "").trim().toLowerCase();
  const team = $("#studentPickerTeam").value;
  const box = $("#studentPicker");
  // 后端已按洛谷 uid 合并：同一账号只出现一条，团队筛选看 team_ids
  const rows = _roster.filter(s => {
    const teams = s.team_ids || [s.luogu_team_id];
    if (team && !teams.some(t => String(t) === team || t === Number(team))) return false;
    if (kw && !`${s.name} ${s.luogu_name} ${s.grade || ""} ${s.class_name} ${(s.team_names || []).join(" ")}`.toLowerCase().includes(kw)) return false;
    return true;
  });
  if (!rows.length) { box.innerHTML = `<div class="hint">没有符合筛选条件的学生。</div>`; }
  else {
    box.innerHTML = rows.map(s => {
      const picked = (s.student_ids || [s.student_id]).some(id => _pickSelected.has(id));
      const multi = (s.team_names || []).length > 1;
      return `
      <label class="pick-item ${picked ? 'checked' : ''}">
        <input type="checkbox" value="${s.student_id}" data-uid="${s.luogu_uid}" ${picked ? 'checked' : ''}
          onchange="togglePickPerson(${s.luogu_uid}, this.checked)" />
        <span class="pick-name">${esc(s.name)}</span>
        <span class="pick-meta">${esc(s.luogu_name)} · ${esc(s.grade || "待确定")} ${esc(s.class_name)}</span>
        <span class="pick-team">${esc(s.team_name)}${multi ? ` <span class="hint-inline">${(s.team_names || []).length}个团队</span>` : ''}</span>
        <span class="pick-solved">${s.solved_count} 题</span>
      </label>`;
    }).join("");
  }
  updatePickCount();
}

// 勾选按洛谷 uid：同一账号的多个档案 id 一起记录，保存时后端仍按 uid 去重
function togglePickPerson(uid, checked) {
  const person = _roster.find(s => s.luogu_uid === uid);
  if (!person) return;
  const ids = person.student_ids || [person.student_id];
  ids.forEach(id => checked ? _pickSelected.add(id) : _pickSelected.delete(id));
  updatePickCount();
  const item = document.querySelector(`.pick-item input[data-uid="${uid}"]`)?.closest('.pick-item');
  if (item) item.classList.toggle("checked", checked);
}

function togglePick(sid, checked) {
  if (checked) _pickSelected.add(sid); else _pickSelected.delete(sid);
  updatePickCount();
  const item = document.querySelector(`.pick-item input[value="${sid}"]`)?.closest('.pick-item');
  if (item) item.classList.toggle("checked", checked);
}

function updatePickCount() { $("#groupPickCount").textContent = `已选 ${_pickSelected.size} 人`; }

function selectAllVisible() {
  document.querySelectorAll("#studentPicker .pick-item input[type=checkbox]").forEach(cb => {
    togglePickPerson(Number(cb.dataset.uid || cb.value), true);
    cb.checked = true; cb.closest('.pick-item').classList.add('checked');
  });
  updatePickCount();
}

function clearSelection() {
  _pickSelected.clear();
  document.querySelectorAll("#studentPicker .pick-item input[type=checkbox]").forEach(cb => {
    cb.checked = false; cb.closest('.pick-item').classList.remove('checked');
  });
  updatePickCount();
}

async function saveGroup() {
  const name = $("#groupName").value.trim();
  if (!name) { toast("请填写兴趣组名称"); return; }
  const id = $("#groupId").value;
  const payload = {
    name,
    description: $("#groupDesc").value.trim(),
    color: $("#groupColor").value,
    student_ids: [..._pickSelected],
  };
  const data = id
    ? await api(`/groups/${id}`, { method: "PUT", body: JSON.stringify(payload) })
    : await api("/groups", { method: "POST", body: JSON.stringify(payload) });
  toast(data.message);
  if (data.ok) { closeGroupModal(); loadGroupsPage(); }
}

async function deleteOneGroup(id, name) {
  if (!confirm(`确定删除兴趣组「${name}」？`)) return;
  const data = await api(`/groups/${id}`, { method: "DELETE" });
  toast(data.message);
  $("#groupDashPanel").classList.add("hidden");
  loadGroupsPage();
}

let _currentGroupId = null;
let _groupLearnData = null;
let _groupContestData = null;
let _groupOfficialData = null;
let _groupTab = "learn";  // learn | contest | official

async function openGroupDashboard(id, name, tab = "learn") {
  const panel = $("#groupDashPanel");
  panel.classList.remove("hidden");
  $("#groupDash").innerHTML = `<div class="hint">加载中…</div>`;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
  if (_currentGroupId !== id) {
    _activityDetail = null;
    _matrixRange = { start: "", end: "" };
    stopActivityPoll();
  }
  _currentGroupId = id;
  _groupTab = tab;
  const [learn, contest, official, activities] = await Promise.all([
    api(`/groups/${id}/dashboard?low_days=14`),
    api(`/groups/${id}/contests`),
    api(`/groups/${id}/luogu-contests`),
    api(`/groups/${id}/activities`),
  ]);
  _groupLearnData = learn;
  _groupContestData = contest;
  _groupOfficialData = official;
  _groupActivitiesData = activities;
  renderGroupDash();
}

function renderGroupDash() {
  // tab 切换栏
  const tabs = `
    <div class="tabs group-tabs">
      <button class="tab ${_groupTab === 'learn' ? 'active' : ''}" onclick="switchGroupTab('learn')">📈 学习概览</button>
      <button class="tab ${_groupTab === 'contest' ? 'active' : ''}" onclick="switchGroupTab('contest')">🏆 团队比赛统计</button>
      <button class="tab ${_groupTab === 'official' ? 'active' : ''}" onclick="switchGroupTab('official')">🥇 官方比赛参与</button>
      <button class="tab ${_groupTab === 'activities' ? 'active' : ''}" onclick="switchGroupTab('activities')">📋 活动与签到</button>
    </div>`;
  $("#groupDash").innerHTML = tabs + `<div id="groupTabContent"></div>`;
  if (_groupTab === "learn") renderGroupLearn(_groupLearnData);
  else if (_groupTab === "contest") renderGroupContest(_groupContestData);
  else if (_groupTab === "official") renderGroupOfficial(_groupOfficialData);
  else renderGroupActivities();
}

function switchGroupTab(tab) {
  stopActivityPoll();
  _groupTab = tab;
  renderGroupDash();
}

// ---------- 兴趣组活动与签到 ----------
let _groupActivitiesData = null;
let _activityDetail = null;
let _activityPollTimer = null;
let _actViewMode = "list";   // list | calendar
let _actCalMonth = "";
let _actTopMode = "create";  // create | matrix（并列切换，互斥显示）
let _matrixRange = { start: "", end: "" };

function stopActivityPoll() {
  if (_activityPollTimer) { clearInterval(_activityPollTimer); _activityPollTimer = null; }
}

function activityStatusTag(status) {
  const cls = status === "open" ? "ok" : status === "closed" ? "muted" : "info";
  const txt = { draft: "未开始", open: "签到中", closed: "已结束" }[status] || status;
  return `<span class="tag ${cls}">${esc(txt)}</span>`;
}

function actLocalTime(dt) {
  if (!dt) return "—";
  const d = new Date(dt);
  if (Number.isNaN(d.getTime())) return String(dt);
  return d.toLocaleString("zh-CN", { hour12: false });
}

function checkinStatusTag(status) {
  const cls = { present: "ok", personal_leave: "warning", sick_leave: "warning", unexcused: "danger", pending: "muted" }[status] || "muted";
  const txt = { present: "✓ 已签到", personal_leave: "事假", sick_leave: "病假", unexcused: "未请假", pending: "待处理" }[status] || status;
  return `<span class="tag ${cls}">${esc(txt)}</span>`;
}

function renderAdminActivityCalendar() {
  const box = $("#actCalendarBox");
  if (!box || typeof renderActivityMonthCalendar !== "function") return;
  renderActivityMonthCalendar({
    container: box,
    items: (_groupActivitiesData && _groupActivitiesData.activities) || [],
    month: _actCalMonth,
    onMonthChange(m) { _actCalMonth = m; renderAdminActivityCalendar(); },
    onSelectActivity(item) { loadActivityDetail(item.id); },
  });
}

function renderGroupActivities() {
  const data = _groupActivitiesData || {};
  const list = data.activities || [];
  const box = $("#groupTabContent");
  if (!box) return;
  const today = new Date();
  const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  box.innerHTML = `
    <div class="act-top-switch">
      <button class="mini ${_actTopMode === "create" ? "primary" : ""}" data-act-top="create" type="button">新建活动</button>
      <button class="mini ${_actTopMode === "matrix" ? "primary" : ""}" data-act-top="matrix" type="button">签到矩阵</button>
    </div>
    <div class="panel ${_actTopMode === "create" ? "" : "hidden"}" id="actCreatePanel">
      <h3 style="margin:0 0 10px;font-size:14px">新建活动</h3>
      <div class="auto-sync-row">
        <input id="actTitle" placeholder="活动名称（如：周末算法训练）" style="width:200px" />
        <input type="date" id="actDate" value="${todayStr}" />
        <input type="time" id="actTime" value="14:00" />
        <span>持续</span><input type="number" id="actDuration" value="90" min="5" max="1440" style="width:76px" /><span>分钟</span>
        <span>签到有效</span><input type="number" id="actCheckinMinutes" value="15" min="1" max="480" style="width:66px" /><span>分钟</span>
        <button class="mini primary" id="actCreateBtn" type="button">＋ 新建活动</button>
      </div>
      <div class="hint">活动建立后<b>学生与家长端立即可见</b>（月历视图）。家长请假、修改与撤销须在<b>活动开始前 30 分钟</b>截止；学生到达设定开始时间自动开放签到，签到窗口为开始时间起 N 分钟，记录访问服务器的 IP 与 MAC。</div>
    </div>
    <div class="panel ${_actTopMode === "matrix" ? "" : "hidden"}" id="actMatrixPanel">
      <h3 style="margin:0 0 10px;font-size:14px">签到矩阵 <span class="hint-inline" id="matrixRangeHint"></span>
        <button class="mini" id="matrixRefreshBtn" type="button">刷新矩阵</button></h3>
      <div class="filter-row">
        <label>统计开始日期：</label><input type="date" id="matrixStartDate" value="${esc(_matrixRange.start)}" />
        <label>结束日期：</label><input type="date" id="matrixEndDate" value="${esc(_matrixRange.end)}" />
        <button class="mini primary" id="matrixApplyBtn" type="button">应用统计区间</button>
        <button class="mini" id="matrixClearBtn" type="button">清除</button>
      </div>
      <div id="matrixContent" style="margin-top:10px"><div class="hint">加载中…</div></div>
    </div>
    <div class="panel">
      <h3 style="margin:0 0 10px;font-size:14px">活动列表 <span class="hint-inline" id="actListHint">${list.length} 场</span>
        <button class="mini ${_actViewMode === "calendar" ? "primary" : ""}" data-act-view="calendar" type="button">月历视图</button>
        <button class="mini ${_actViewMode === "list" ? "primary" : ""}" data-act-view="list" type="button">列表视图</button>
      </h3>
      <div id="actCalendarBox" class="${_actViewMode === "calendar" ? "" : "hidden"}"></div>
      <div id="actList" class="${_actViewMode === "list" ? "" : "hidden"}">${list.length ? list.map(a => {
        const c = a.counts || {};
        return `<div class="row-item admin-row" data-act-id="${a.id}">
          <div>
            <div class="name">${esc(a.title)} ${activityStatusTag(a.status)}</div>
            <div class="sub">${esc(a.activity_date)} ${esc(a.start_time)} · 持续 ${a.duration_minutes} 分钟 · 签到有效 ${a.checkin_minutes || 15} 分钟` +
              (a.leave_deadline_at ? ` · 请假截止 ${esc(actLocalTime(a.leave_deadline_at))}` : "") + `</div>
            <div class="sub">已签到 ${c.present || 0} · 事假 ${c.personal_leave || 0} · 病假 ${c.sick_leave || 0} · 未请假 ${c.unexcused || 0} · 待处理 ${c.pending || 0}（共 ${c.total || 0} 人）</div>
          </div>
          <div class="spacer"></div>
          <div class="btn-row">
            <button class="mini" data-act-action="view" data-id="${a.id}">签到明细</button>
            <button class="mini danger" data-act-action="delete" data-id="${a.id}">删除</button>
            ${a.status !== "closed" ? `<input type="number" class="act-minutes" data-id="${a.id}" value="${a.checkin_minutes || 15}" min="1" max="480" title="签到有效分钟数" style="width:66px" />
            <button class="mini primary" data-act-action="start" data-id="${a.id}">${a.status === "open" ? "重新设置签到" : "设置签到窗口"}</button>
            <button class="mini danger" data-act-action="close" data-id="${a.id}">结束签到</button>` : ""}
          </div>
        </div>`;
      }).join("") : `<div class="hint">暂无活动。先在上方新建一场活动。</div>`}</div>
    </div>
    <div class="panel hidden" id="actDetailPanel">
      <h3 style="margin:0 0 10px;font-size:14px">单次活动签到明细 <button class="mini" id="actRefreshBtn" type="button">刷新</button>
        <button class="mini" id="actDetailClose" type="button">收起</button></h3>
      <div id="actDetailMeta" class="hint"></div>
      <div class="table-wrap" style="margin-top:10px">
        <table class="student-table">
          <thead><tr><th>姓名</th><th>洛谷用户名</th><th>签到状态</th><th>来源</th><th>签到时间</th><th>IP 地址</th><th>MAC 地址</th><th>缺席原因设置</th></tr></thead>
          <tbody id="actCheckinBody"></tbody>
        </table>
      </div>
    </div>`;
  bindActivityPanel();
  if (_actViewMode === "calendar") renderAdminActivityCalendar();
  if (_activityDetail) renderActivityDetail(_activityDetail);
  if (_actTopMode === "matrix") loadActivityMatrix();
}

function bindActivityPanel() {
  $$("[data-act-top]").forEach(btn => btn.addEventListener("click", () => {
    _actTopMode = btn.dataset.actTop;
    renderGroupActivities();
  }));
  $$("[data-act-view]").forEach(btn => btn.addEventListener("click", () => {
    _actViewMode = btn.dataset.actView;
    renderGroupActivities();
  }));
  $("#actCreateBtn")?.addEventListener("click", async () => {
    const payload = {
      title: $("#actTitle").value.trim(),
      activity_date: $("#actDate").value,
      start_time: $("#actTime").value,
      duration_minutes: Number($("#actDuration").value || 90),
      checkin_minutes: Number($("#actCheckinMinutes").value || 15),
    };
    if (!payload.activity_date || !payload.start_time) { toast("请填写日期和开始时间"); return; }
    const data = await api(`/groups/${_currentGroupId}/activities`, {
      method: "POST", body: JSON.stringify(payload),
    });
    toast(data.message || (data.ok ? "活动已创建" : "创建失败"));
    if (data.ok) await reloadGroupActivities();
  });
  $$("[data-act-action]").forEach(btn => btn.addEventListener("click", async () => {
    const id = Number(btn.dataset.id);
    const action = btn.dataset.actAction;
    if (action === "view") { await loadActivityDetail(id); return; }
    if (action === "delete") {
      const item = (list => list.find(x => x.id === id))(_groupActivitiesData?.activities || []);
      if (!confirm(`确定删除活动「${item?.title || id}」吗？该活动的全部签到记录与签到矩阵列也会一并删除，无法恢复。`)) return;
      const data = await api(`/activities/${id}`, { method: "DELETE" });
      toast(data.message || (data.ok ? "活动已删除" : "删除失败"));
      if (data.ok) {
        if (_activityDetail?.activity?.id === id) {
          stopActivityPoll();
          _activityDetail = null;
          $("#actDetailPanel")?.classList.add("hidden");
        }
        await reloadGroupActivities();
      }
      return;
    }
    if (action === "start") {
      const mins = Number(document.querySelector(`.act-minutes[data-id="${id}"]`)?.value || 15);
      const data = await api(`/activities/${id}/start-checkin`, {
        method: "POST", body: JSON.stringify({ checkin_minutes: mins }),
      });
      toast(data.message || (data.ok ? "已开启签到" : "操作失败"));
      if (data.ok) { await reloadGroupActivities(); await loadActivityDetail(id); }
    } else if (action === "close") {
      const data = await api(`/activities/${id}/close`, { method: "POST" });
      toast(data.message || (data.ok ? "签到已结束" : "操作失败"));
      if (data.ok) { await reloadGroupActivities(); await loadActivityDetail(id); }
    }
  }));
  $("#actRefreshBtn")?.addEventListener("click", () => _activityDetail && loadActivityDetail(_activityDetail.activity.id));
  $("#actDetailClose")?.addEventListener("click", () => {
    $("#actDetailPanel").classList.add("hidden");
    stopActivityPoll();
  });
  $("#matrixRefreshBtn")?.addEventListener("click", () => loadActivityMatrix());
  $("#matrixApplyBtn")?.addEventListener("click", () => {
    _matrixRange.start = $("#matrixStartDate").value || "";
    _matrixRange.end = $("#matrixEndDate").value || "";
    if (_matrixRange.start && _matrixRange.end && _matrixRange.start > _matrixRange.end) {
      toast("统计开始日期不能晚于结束日期");
      return;
    }
    loadActivityMatrix();
  });
  $("#matrixClearBtn")?.addEventListener("click", () => {
    _matrixRange = { start: "", end: "" };
    $("#matrixStartDate").value = "";
    $("#matrixEndDate").value = "";
    loadActivityMatrix();
  });
}

async function reloadGroupActivities() {
  const data = await api(`/groups/${_currentGroupId}/activities`);
  _groupActivitiesData = data;
  if (_groupTab === "activities") renderGroupActivities();
}

async function loadActivityDetail(id) {
  const data = await api(`/activities/${id}`);
  _activityDetail = data;
  renderActivityDetail(data);
  stopActivityPoll();
  if (data.activity?.status === "open") {
    _activityPollTimer = setInterval(() => loadActivityDetail(id), 5000);
  }
}

function renderActivityDetail(data) {
  const panel = $("#actDetailPanel");
  if (!panel) return;
  panel.classList.remove("hidden");
  const a = data.activity || {};
  const c = a.counts || {};
  $("#actDetailMeta").innerHTML =
    `<b>${esc(a.title)}</b> ${activityStatusTag(a.status)} · ${esc(a.activity_date)} ${esc(a.start_time)} · ` +
    `已签到 ${c.present || 0} / ${c.total || 0} · 事假 ${c.personal_leave || 0} · 病假 ${c.sick_leave || 0} · 未请假 ${c.unexcused || 0} · 待处理 ${c.pending || 0}` +
    (a.leave_deadline_at ? ` · 请假截止 ${esc(actLocalTime(a.leave_deadline_at))}` : "") +
    (a.checkin_deadline_at ? ` · 签到截止 ${esc(actLocalTime(a.checkin_deadline_at))}` : "");

  const closed = a.status === "closed";
  $("#actCheckinBody").innerHTML = (data.checkins || []).map(row => `
    <tr>
      <td>${esc(row.name || "—")} <span class="hint-inline">${esc(row.grade)} ${esc(row.class_name)}</span></td>
      <td>${esc(row.luogu_name || row.luogu_uid)}</td>
      <td>${checkinStatusTag(row.status)}</td>
      <td>${esc(row.source_label || "—")}</td>
      <td>${esc(row.checkin_at ? actLocalTime(row.checkin_at) : "—")}</td>
      <td>${esc(row.ip_address || "—")}</td>
      <td>${esc(row.mac_address || "—")}</td>
      <td>${closed ? `
        <select class="act-absence-select" data-cid="${row.id}" ${row.status === "present" ? "disabled" : ""}>
          <option value="">— 选择原因 —</option>
          <option value="personal_leave" ${row.status === "personal_leave" ? "selected" : ""}>事假</option>
          <option value="sick_leave" ${row.status === "sick_leave" ? "selected" : ""}>病假</option>
          <option value="unexcused" ${row.status === "unexcused" ? "selected" : ""}>未请假</option>
        </select>` : `<span class="hint">签到结束后设置</span>`}</td>
    </tr>`).join("") || `<tr><td colspan="8" class="hint">暂无签到记录。</td></tr>`;

  $$(".act-absence-select").forEach(sel => sel.addEventListener("change", async () => {
    const status = sel.value;
    if (!status) return;
    const note = prompt("备注说明（可选）：", "") || "";
    const data = await api(`/activities/${a.id}/checkins/${sel.dataset.cid}`, {
      method: "PUT", body: JSON.stringify({ status, note }),
    });
    toast(data.message || (data.ok ? "已保存" : "保存失败"));
    if (data.ok) await loadActivityDetail(a.id);
  }));
}

async function loadActivityMatrix() {
  const box = $("#matrixContent");
  if (!box) return;
  const gid = _currentGroupId;
  const qs = new URLSearchParams();
  if (_matrixRange.start) qs.set("start_date", _matrixRange.start);
  if (_matrixRange.end) qs.set("end_date", _matrixRange.end);
  const data = await api(`/groups/${gid}/activity-matrix${qs.toString() ? "?" + qs : ""}`);
  if (gid !== _currentGroupId || !$("#matrixContent")) return;
  const acts = data.activities || [];
  const students = data.students || [];
  const cells = data.cells || {};
  const hint = $("#matrixRangeHint");
  if (hint) hint.textContent = `统计区间 ${data.start_date || "全部"} ~ ${data.end_date || "全部"} · ${acts.length} 场活动 · ${students.length} 名学生`;
  if (!acts.length) { box.innerHTML = `<div class="hint">所选统计区间内没有活动。</div>`; return; }
  box.innerHTML = `
    <div class="hint" style="margin-bottom:8px">签到矩阵：行=学生，列=活动。✓ 已签到 / 事 事假 / 病 病假 / 未 未请假 / — 待处理；悬停可查看备注与签到 IP。</div>
    <div class="table-wrap"><table class="student-table">
      <thead><tr><th>学生</th>${acts.map(a => `<th title="${esc(a.title)} · ${esc(a.activity_date)} ${esc(a.start_time)}">${esc(a.activity_date.slice(5))}<br><span class="hint-inline">${esc(a.start_time)}</span></th>`).join("")}<th>出勤次数</th></tr></thead>
      <tbody>${students.map(s => {
        const row = cells[String(s.luogu_uid)] || {};
        let present = 0;
        const tds = acts.map(a => {
          const cell = row[String(a.id)] || {};
          const st = cell.status || "pending";
          if (st === "present") present++;
          const txt = { present: "✓", personal_leave: "事", sick_leave: "病", unexcused: "未", pending: "—" }[st] || "—";
          const cls = { present: "ok", personal_leave: "warning", sick_leave: "warning", unexcused: "danger", pending: "muted" }[st] || "muted";
          const title = [cell.label || "", cell.note || "", cell.ip_address ? "IP " + cell.ip_address : ""].filter(Boolean).join(" · ");
          return `<td><span class="tag ${cls}" title="${esc(title)}">${txt}</span></td>`;
        }).join("");
        return `<tr><td>${esc(s.name || s.luogu_name || s.luogu_uid)}</td>${tds}<td>${present} / ${acts.length}</td></tr>`;
      }).join("")}</tbody>
    </table></div>`;
}

const GROUP_STATUS_CLASS = { "积极": "ok", "待提升": "warning", "消极练习": "danger", "无自主练习": "grad" };
let _groupMemberSort = "solved_count";
let _groupMemberDir = "desc";

function renderGroupMemberTable() {
  const d = _groupLearnData;
  if (!d) return;
  const box = $("#groupMemberBody");
  if (!box) return;
  const q = ($("#groupMemberSearch")?.value || "").trim().toLowerCase();
  let members = d.members || [];
  if (q) members = members.filter(m =>
    [m.name, m.luogu_name, m.class_name, m.team_name].some(x => (x || "").toLowerCase().includes(q)));
  const key = _groupMemberSort;
  members = [...members].sort((a, b) => {
    const av = a[key] ?? 0, bv = b[key] ?? 0;
    if (typeof av === "string") return _groupMemberDir === "desc" ? bv.localeCompare(av) : av.localeCompare(bv);
    return _groupMemberDir === "desc" ? bv - av : av - bv;
  });
  box.innerHTML = members.map(m => `<tr>
    <td class="name"><a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a></td>
    <td>${esc(m.grade || "待确定")} · ${esc(m.class_name)}</td>
    <td>${esc(m.team_name)}</td>
    <td><b>${m.solved_count}</b></td>
    <td><b>${m.month_solved_count ?? 0}</b></td>
    <td><b style="color:var(--brand)">${m.content_score ?? 0}</b></td>
    <td class="sub">${m.last_submit_at ? fmtTime(m.last_submit_at) : '从未提交'}</td>
    <td class="sub">${m.last_problem_submit_at ? fmtTime(m.last_problem_submit_at) : '从未提交'}</td>
    <td><span class="tag ${GROUP_STATUS_CLASS[m.practice_status_label] || 'warning'}">${esc(m.practice_status_label || '待确定')}</span></td>
  </tr>`).join("") || `<tr><td colspan="9" class="hint">没有匹配的学生。</td></tr>`;
}

function sortGroupMembers(key) {
  if (_groupMemberSort === key) _groupMemberDir = _groupMemberDir === "desc" ? "asc" : "desc";
  else { _groupMemberSort = key; _groupMemberDir = "desc"; }
  renderGroupMemberTable();
}

function renderGroupLearn(d) {
  if (!d) { $("#groupTabContent").innerHTML = `<div class="hint">加载中…</div>`; return; }
  const members = d.members || [];
  const diff = d.difficulty || {};
  const diffMax = Math.max(1, ...Object.values(diff));
  const diffBars = Object.keys(diff).length
    ? Object.entries(diff).sort((a,b)=>b[1]-a[1]).slice(0, 10).map(([k,v]) => `
        <div class="bar-row"><span class="bar-label">${esc(k)}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${v/diffMax*100}%"></div></div>
          <span class="bar-val">${v}</span></div>`).join("")
    : `<div class="hint">暂无难度数据</div>`;
  const tags = Object.entries(d.tag_summary || {}).slice(0, 24).map(([k,v]) =>
    `<span class="tag algo">${esc(k)} ×${v}</span>`).join("") || `<div class="hint">暂无算法数据</div>`;
  const teamDist = (d.team_distribution || []).map(t =>
    `<span class="tag">${esc(t.team_name)}：${t.count} 人</span>`).join("");
  const status = d.status_distribution || {};
  const statusTotal = Math.max(1, Object.values(status).reduce((a,b)=>a+b,0));
  const statusBar = Object.entries(status).map(([k,v]) => {
    const cls = (GROUP_STATUS_CLASS[k] || "grad").replace("ok","ok").replace("warning","warning").replace("danger","danger");
    return `<div class="status-seg ${cls}" style="width:${v/statusTotal*100}%" title="${esc(k)} ${v}人">${v || ""}</div>`;
  }).join("");
  const statusRow = Object.entries(status)
    .map(([k, v]) => `<span class="tag ${GROUP_STATUS_CLASS[k] || ''}">${esc(k)} ${v}人</span>`).join("");

  const topSolved = [...members].sort((a,b)=>b.solved_count-a.solved_count).slice(0,5);
  const topMonth = [...members].sort((a,b)=>(b.month_solved_count||0)-(a.month_solved_count||0)).slice(0,5);
  const leader = (list, field) => list.length
    ? list.map((m,i) => `<div class="notice-item"><span class="rank-chip ${i===0?'top1':i===1?'top2':i===2?'top3':''}">${i+1}</span>
        <a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a>
        <span class="sub">${esc(m.class_name)}</span><span class="spacer"></span><b>${m[field]}</b></div>`).join("")
    : `<div class="hint">暂无数据</div>`;

  const low = d.low_active || [];
  const reasonOrder = ["从未有题库提交", "题库31-60天未提交", "题库61-89天未提交",
    "题库90-180天未提交", "题库超过180天未提交"];
  const grouped = {};
  low.forEach(m => { const g = m.reason_group || "其他"; (grouped[g] || (grouped[g] = [])).push(m); });
  const cols = reasonOrder.filter(g => grouped[g] && grouped[g].length)
    .concat(Object.keys(grouped).filter(g => !reasonOrder.includes(g)));
  const lowHtml = cols.length
    ? `<div class="table-wrap"><table class="student-table reason-table">
        <thead><tr>${cols.map(g => `<th>${esc(g)} <span class="hint-inline">${grouped[g].length}人</span></th>`).join("")}</tr></thead>
        <tbody><tr>${cols.map(g => `<td>${grouped[g].map(m =>
          `<div class="reason-name"><a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a><span class="sub"> ${esc(m.team_name)}</span></div>`
        ).join("")}</td>`).join("")}</tr></tbody>
      </table></div>`
    : `<div class="hint">组内学生近期都在保持练习 ✔</div>`;

  const monthSolved = members.reduce((s,m)=>s+(m.month_solved_count||0),0);
  $("#groupTabContent").innerHTML = `
    <div class="profile-summary">
      <div class="pstat"><div class="num">${d.member_count}</div><div class="lbl">组内学生</div></div>
      <div class="pstat"><div class="num">${d.team_count}</div><div class="lbl">覆盖团队</div></div>
      <div class="pstat"><div class="num">${d.total_solved}</div><div class="lbl">累计解题</div></div>
      <div class="pstat"><div class="num" style="color:var(--brand)">${monthSolved}</div><div class="lbl">本月解题</div></div>
      <div class="pstat"><div class="num">${d.active_count}</div><div class="lbl">积极练习</div></div>
      <div class="pstat"><div class="num" style="color:var(--danger)">${d.idle_count}</div><div class="lbl">需关注</div></div>
    </div>
    <div class="pbox" style="margin-top:12px"><h4>练习状态分布 <span class="hint-inline">${statusRow}</span></h4>
      <div class="status-bar">${statusBar}</div>
      <div class="hint">只看洛谷官方题库提交：≤14天积极、15-30天待提升、31-89天消极练习、≥90天或从未提交为无自主练习。</div>
    </div>
    <div class="filter-row" style="margin-top:10px">${teamDist || '<span class="hint">尚无成员</span>'}
      <span class="hint-inline" title="同一洛谷账号只算一个人；跨团队的学生会在所属每个团队各计一次，因此各团队人数之和可能大于组内总人数">团队分布说明 ⓘ</span></div>
    <div class="grid-2 profile-grid" style="margin-top:12px">
      <div class="pbox"><h4>🏅 累计解题 Top5</h4>${leader(topSolved, 'solved_count')}</div>
      <div class="pbox"><h4>📈 本月解题 Top5</h4>${leader(topMonth, 'month_solved_count')}</div>
    </div>
    <div class="grid-2 profile-grid" style="margin-top:12px">
      <div class="pbox"><h4>难度分布</h4>${diffBars}</div>
      <div class="pbox"><h4>算法标签</h4><div class="tag-cloud">${tags}</div></div>
    </div>
    <div class="pbox" style="margin-top:14px"><h4>提交趋势（近90天）</h4>
      <div id="groupDailyChart" class="chart-box"></div></div>
    <div class="pbox" style="margin-top:14px"><h4>组内学生明细 <span class="hint-inline">点击表头可排序</span></h4>
      <div class="filter-row"><input id="groupMemberSearch" class="mini-input" placeholder="搜索姓名 / 洛谷名 / 班级 / 团队" oninput="renderGroupMemberTable()" /></div>
      <div class="table-wrap"><table class="student-table">
        <thead><tr>
          <th onclick="sortGroupMembers('name')">姓名</th><th>年级/班级</th><th>所属团队</th>
          <th onclick="sortGroupMembers('solved_count')">已解题</th><th onclick="sortGroupMembers('month_solved_count')">本月已解题</th>
          <th onclick="sortGroupMembers('content_score')">内容评分</th>
          <th title="全部提交：含私有题库（U/T 开头）与比赛提交，取最近一次">最近提交 ⓘ</th>
          <th title="仅洛谷官方题库：排除 U/T 私有题与比赛提交，练习状态按此列判定">题库最近提交 ⓘ</th><th>状态</th>
        </tr></thead>
        <tbody id="groupMemberBody"></tbody>
      </table></div>
    </div>
    <div class="panel" style="margin-top:14px;box-shadow:none;border:none;padding:0">
      <h4>需关注的学生 <span class="hint-inline">按关注理由分档（均按题库提交）</span></h4>${lowHtml}
    </div>`;
  renderGroupMemberTable();
  drawTrend($("#groupDailyChart"), (d.daily || []).map(x => ({ date: x.date, count: x.count, ac: 0 })));
}

// ===== 兴趣组：团队比赛统计 =====
async function syncGroupContests() {
  if (!_currentGroupId) { toast("请先打开兴趣组"); return; }
  if (!confirm("同步该兴趣组涉及的所有团队的比赛列表与排行榜？可能需要 1-2 分钟。")) return;
  toast("正在同步比赛数据，请稍候…");
  const data = await api(`/groups/${_currentGroupId}/contests/sync`, {
    method: "POST",
  });
  toast(data.message);
  if (data.ok && _currentGroupId) {
    _groupContestData = await api(`/groups/${_currentGroupId}/contests`);
    renderGroupDash();
  }
}

let _groupContestSub = "ranking";  // ranking | list | details | matrix
let _groupContestFlat = [];

function switchGroupContestSub(sub) {
  _groupContestSub = sub;
  if (_groupContestData) renderGroupContest(_groupContestData);
}

function renderGroupContest(d) {
  if (!d || !d.group) { $("#groupTabContent").innerHTML = `<div class="hint">加载中…</div>`; return; }
  const ranking = d.ranking || [];
  const contests = d.contests || [];
  const rule = d.rule || "";

  const summary = `
    <div class="profile-summary">
      <div class="pstat"><div class="num">${contests.length}</div><div class="lbl">参赛比赛场数</div></div>
      <div class="pstat"><div class="num">${ranking.filter(m => m.contest_count > 0).length}</div><div class="lbl">参与人数</div></div>
      <div class="pstat"><div class="num">${ranking.reduce((s,m)=>s+m.contest_count,0)}</div><div class="lbl">参赛人次</div></div>
      <div class="pstat"><div class="num" style="color:var(--warn)">${ranking[0]?.total_points ?? 0}</div><div class="lbl">最高积分</div></div>
    </div>`;

  const subTabs = `
    <div class="tabs group-tabs contest-subtabs">
      <button class="tab ${_groupContestSub === 'ranking' ? 'active' : ''}" onclick="switchGroupContestSub('ranking')">🏆 积分总榜</button>
      <button class="tab ${_groupContestSub === 'list' ? 'active' : ''}" onclick="switchGroupContestSub('list')">📅 比赛清单</button>
      <button class="tab ${_groupContestSub === 'details' ? 'active' : ''}" onclick="switchGroupContestSub('details')">📋 参赛明细</button>
      <button class="tab ${_groupContestSub === 'matrix' ? 'active' : ''}" onclick="switchGroupContestSub('matrix')">📊 名次矩阵</button>
    </div>`;

  let body = "";
  if (_groupContestSub === "ranking") {
    const rankRows = ranking.length
      ? ranking.map(m => {
          const medal = m.position === 1 ? "🥇" : m.position === 2 ? "🥈" : m.position === 3 ? "🥉" : m.position;
          return `<tr>
            <td class="name" style="font-size:16px">${medal}</td>
            <td class="name"><a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a></td>
            <td>${esc(m.grade || "待确定")} · ${esc(m.class_name)}</td>
            <td>${esc(m.team_name)}</td>
            <td>${m.contest_count}</td>
            <td>${m.best_rank ? '第'+m.best_rank+'名' : '—'}</td>
            <td><b style="color:var(--brand);font-size:15px">${m.total_points}</b></td>
          </tr>`;
        }).join("")
      : `<tr><td colspan="7" class="hint">组内暂无比赛数据，请先同步比赛，或把参赛学生加入兴趣组。</td></tr>`;
    body = `<div class="pbox"><h4>🏆 积分总榜 <span class="hint-inline">按名次阶梯积分，点击查看其他视角</span></h4>
      <div class="table-wrap"><table class="student-table">
        <thead><tr><th>名次</th><th>姓名</th><th>年级/班级</th><th>团队</th><th>参赛场数</th><th>最佳名次</th><th>总积分</th></tr></thead>
        <tbody>${rankRows}</tbody>
      </table></div></div>`;
  } else if (_groupContestSub === "list") {
    const listRows = contests.map(c => `
      <tr class="contest-list-row" onclick="openContestDetail(${c.contest_id})">
        <td class="sub">${esc(c.date || "—")}</td>
        <td class="name">${esc(c.name)}</td>
        <td>${c.participants}</td>
        <td>${c.total_participants || "—"}</td>
        <td>${c.best_rank ? '第'+c.best_rank+'名' : '—'}</td>
        <td>${c.avg_rank ?? "—"}</td>
        <td>${c.avg_score ?? "—"}</td>
        <td><b style="color:var(--brand)">${c.total_points}</b></td>
        <td><button class="mini" onclick="event.stopPropagation();openContestDetail(${c.contest_id})">详情</button></td>
      </tr>`).join("") || `<tr><td colspan="9" class="hint">暂无比赛，请先同步比赛数据。</td></tr>`;
    body = `<div class="pbox"><h4>📅 比赛清单 <span class="hint-inline">按开赛时间倒序，点击任意一行查看该场比赛详情</span></h4>
      <div class="table-wrap contest-list-wrap"><table class="student-table compact-table">
        <thead><tr><th>日期</th><th>比赛名称</th><th>组内参赛</th><th>全场人数</th><th>最佳名次</th><th>平均名次</th><th>平均成绩</th><th>组内积分</th><th>操作</th></tr></thead>
        <tbody>${listRows}</tbody>
      </table></div></div>`;
  } else if (_groupContestSub === "details") {
    _groupContestFlat = [];
    ranking.forEach(m => (m.records || []).forEach(r => {
      _groupContestFlat.push({ ...r, name: m.name, luogu_uid: m.luogu_uid, grade: m.grade, class_name: m.class_name, team_name: m.team_name });
    }));
    _groupContestFlat.sort((a, b) =>
      (b.contest_date || "").localeCompare(a.contest_date || "") || b.contest_id - a.contest_id || a.rank - b.rank);
    body = `<div class="pbox"><h4>📋 参赛明细 <span class="hint-inline">按比赛日期倒序，可按姓名 / 比赛 / 班级筛选</span></h4>
      <div class="filter-row">
        <input id="contestDetailSearch" class="mini-input" placeholder="搜索姓名 / 比赛 / 班级 / 团队" oninput="onContestDetailSearch()" />
        <select id="contestDetailPageSize" class="mini-input" onchange="onContestDetailSearch()">
          <option value="20">每页 20 条</option><option value="50">每页 50 条</option><option value="100">每页 100 条</option>
        </select>
      </div>
      <div class="table-wrap"><table class="student-table compact-table">
        <thead><tr><th>姓名</th><th>年级/班级</th><th>比赛名称</th><th>日期</th><th>名次</th><th>成绩</th><th>积分</th></tr></thead>
        <tbody id="contestDetailRows"></tbody>
      </table></div>
      <div id="contestDetailPager" class="pager"></div></div>`;
  } else {
    const people = ranking.filter(m => (m.records || []).length);
    const shown = contests.slice(0, 12);
    const matrix = people.length && shown.length ? `
      <div class="table-wrap matrix-wrap"><table class="student-table matrix-table">
        <thead><tr><th>学生</th>${shown.map(c => `<th title="${esc(c.name)}"><div class="matrix-head">${esc(c.date || "—")}</div><div class="matrix-sub">${esc(c.name.length > 10 ? c.name.slice(0, 10) + '…' : c.name)}</div></th>`).join("")}</tr></thead>
        <tbody>${people.map(m => {
          const byCid = {};
          (m.records || []).forEach(r => { byCid[r.contest_id] = r; });
          return `<tr><td class="name">${esc(m.name)}</td>${shown.map(c => {
            const r = byCid[c.contest_id];
            return `<td class="matrix-cell">${r ? `<span class="rank-pill ${r.rank <= 3 ? 'top' + r.rank : ''}" title="${esc(c.name)} · 得分 ${r.score}">${r.rank}</span>` : '<span class="sub">—</span>'}</td>`;
          }).join("")}</tr>`;
        }).join("")}</tbody>
      </table></div>` : `<div class="hint">暂无名次矩阵数据。</div>`;
    body = `<div class="pbox"><h4>📊 学生 × 比赛名次矩阵 <span class="hint-inline">最新 12 场（按开赛时间倒序）；单元格为名次，悬停看得分</span></h4>${matrix}</div>`;
  }

  $("#groupTabContent").innerHTML = `
    ${summary}
    <div class="filter-row" style="margin-top:10px">
      <span class="hint-inline">${esc(rule)}</span>
      <button class="mini" onclick="syncGroupContests()">🔄 同步比赛数据</button>
    </div>
    ${subTabs}
    ${body}`;
  if (_groupContestSub === "details") renderContestDetailsTable();
}

// 通用分页条：与「学生档案」分页风格一致
function buildTablePager(total, page, totalPages, pageSize, goFn) {
  if (!total) return `共 0 条`;
  if (totalPages <= 1) return `共 ${total} 条 · 每页 ${pageSize} 条`;
  return `共 ${total} 条 · 每页 ${pageSize} 条 · 第 ${page}/${totalPages} 页
    <button class="mini" type="button" onclick="${goFn}(1)" ${page === 1 ? "disabled" : ""}>首页</button>
    <button class="mini" type="button" onclick="${goFn}(${page - 1})" ${page === 1 ? "disabled" : ""}>上一页</button>
    <button class="mini" type="button" onclick="${goFn}(${page + 1})" ${page === totalPages ? "disabled" : ""}>下一页</button>
    <button class="mini" type="button" onclick="${goFn}(${totalPages})" ${page === totalPages ? "disabled" : ""}>末页</button>`;
}

let _groupContestDetailPage = 1;

function onContestDetailSearch() {
  _groupContestDetailPage = 1;
  renderContestDetailsTable();
}

function goContestDetailPage(n) {
  _groupContestDetailPage = Math.max(1, Number(n) || 1);
  renderContestDetailsTable();
}

function renderContestDetailsTable() {
  const box = $("#contestDetailRows");
  if (!box) return;
  const q = ($("#contestDetailSearch")?.value || "").trim().toLowerCase();
  const filtered = (_groupContestFlat || []).filter(r =>
    !q || [r.name, r.contest_name, r.class_name, r.team_name].some(x => (x || "").toLowerCase().includes(q)));
  const pageSize = Number($("#contestDetailPageSize")?.value) || 20;
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  if (_groupContestDetailPage > totalPages) _groupContestDetailPage = totalPages;
  const pageRows = filtered.slice((_groupContestDetailPage - 1) * pageSize, _groupContestDetailPage * pageSize);
  box.innerHTML = pageRows.map(r => `<tr>
    <td class="name"><a href="https://www.luogu.com.cn/user/${r.luogu_uid}" target="_blank" rel="noopener">${esc(r.name)}</a></td>
    <td>${esc(r.grade || '')} · ${esc(r.class_name || '')}</td>
    <td>${esc(r.contest_name)}</td>
    <td class="sub">${esc(r.contest_date || '—')}</td>
    <td>${r.rank ? `<span class="rank-pill ${r.rank <= 3 ? 'top' + r.rank : ''}">${r.rank}</span>` : '—'}</td>
    <td>${r.score || 0}</td>
    <td><b>${r.points}</b></td>
  </tr>`).join("") || `<tr><td colspan="7" class="hint">没有匹配的参赛记录。</td></tr>`;
  const pager = $("#contestDetailPager");
  if (pager) pager.innerHTML = buildTablePager(filtered.length, _groupContestDetailPage, totalPages, pageSize, "goContestDetailPage");
}

function openContestDetail(cid) {
  const d = _groupContestData;
  if (!d) return;
  const c = (d.contests || []).find(x => x.contest_id === cid);
  if (!c) return;
  $("#contestDetailTitle").textContent = c.name;
  $("#contestDetailInfo").textContent = `${c.date || "日期未知"} · 组内 ${c.participants} 人参赛 · 全场 ${c.total_participants || "?"} 人`;
  $("#contestDetailStats").innerHTML = [
    ["组内参赛", c.participants],
    ["全场人数", c.total_participants || "—"],
    ["最佳名次", c.best_rank ? "第" + c.best_rank + "名" : "—"],
    ["平均名次", c.avg_rank ?? "—"],
    ["平均成绩", c.avg_score ?? "—"],
    ["组内积分", c.total_points],
  ].map(([k, v]) => `<div class="pstat"><div class="num">${v}</div><div class="lbl">${k}</div></div>`).join("");
  const rows = [];
  (d.ranking || []).forEach(m => {
    const r = (m.records || []).find(x => x.contest_id === cid);
    if (r) rows.push({ ...r, name: m.name, luogu_uid: m.luogu_uid, class_name: m.class_name });
  });
  rows.sort((a, b) => (a.rank || 99999) - (b.rank || 99999));
  $("#contestDetailBody").innerHTML = `<table class="student-table compact-table">
    <thead><tr><th>姓名</th><th>名次</th><th>成绩</th><th>积分</th></tr></thead>
    <tbody>${rows.map(r => `<tr>
      <td class="name"><a href="https://www.luogu.com.cn/user/${r.luogu_uid}" target="_blank" rel="noopener">${esc(r.name)}</a><span class="sub"> ${esc(r.class_name || '')}</span></td>
      <td>${r.rank ? '第' + r.rank + '名' : '—'}</td>
      <td>${r.score || 0}</td>
      <td><b>${r.points}</b></td>
    </tr>`).join("") || `<tr><td colspan="4" class="hint">暂无组内参赛记录。</td></tr>`}</tbody>
  </table>`;
  $("#contestDetailModal").classList.remove("hidden");
}

function closeContestDetail() {
  $("#contestDetailModal").classList.add("hidden");
}

// ===== 兴趣组：洛谷官方比赛参与 =====
async function syncGroupOfficialContests(scope) {
  if (!_currentGroupId) { toast("请先打开兴趣组"); return; }
  const label = { month: "本月", quarter: "三个月内", year: "本年度", "3years": "三年内" }[scope] || "全部";
  if (!confirm(`同步该兴趣组学生的洛谷官方公开赛成绩（${label}）？将下载完整榜单并在后台执行。`)) return;
  const data = await api(`/groups/${_currentGroupId}/luogu-contests/sync?scope=${encodeURIComponent(scope)}`, { method: "POST" });
  toast(data.message || (data.ok ? "已启动后台同步" : "同步失败"));
  if (data.ok) pollGroupOfficialSync();  // 后台完成后自动刷新表格
}

let _groupOfficialSub = "students";  // students | records | matrix

function switchGroupOfficialSub(sub) {
  _groupOfficialSub = sub;
  if (_groupOfficialData) renderGroupOfficial(_groupOfficialData);
}

function renderGroupOfficial(d) {
  if (!d) { $("#groupTabContent").innerHTML = `<div class="hint">加载中…</div>`; return; }
  const s = d.summary || {};
  const students = d.students || [];
  const contests = d.contests || [];

  const summary = `
    <div class="profile-summary">
      <div class="pstat"><div class="num">${s.participants || 0}</div><div class="lbl">组内学生</div></div>
      <div class="pstat"><div class="num" style="color:var(--brand)">${s.student_count || 0}</div><div class="lbl">有官方赛记录</div></div>
      <div class="pstat"><div class="num">${s.contest_count || 0}</div><div class="lbl">涉及比赛</div></div>
      <div class="pstat"><div class="num">${s.record_count || 0}</div><div class="lbl">记录总数</div></div>
      <div class="pstat"><div class="num" style="color:var(--warn)">${s.bronze_count || 0}</div><div class="lbl">铜牌记录</div></div>
      <div class="pstat"><div class="num">${s.best_rank ? '第'+s.best_rank+'名' : '—'}</div><div class="lbl">最佳名次</div></div>
    </div>`;

  const subTabs = `
    <div class="tabs group-tabs contest-subtabs">
      <button class="tab ${_groupOfficialSub === 'students' ? 'active' : ''}" onclick="switchGroupOfficialSub('students')">🥇 学生榜</button>
      <button class="tab ${_groupOfficialSub === 'records' ? 'active' : ''}" onclick="switchGroupOfficialSub('records')">📋 全部记录</button>
      <button class="tab ${_groupOfficialSub === 'matrix' ? 'active' : ''}" onclick="switchGroupOfficialSub('matrix')">📊 名次矩阵</button>
    </div>`;

  let body = "";
  if (_groupOfficialSub === "students") {
    const studentRows = students.length ? students.map((m, i) => {
      const medal = i === 0 ? "🥇" : i === 1 ? "🥈" : i === 2 ? "🥉" : i + 1;
      return `<tr>
        <td class="name" style="font-size:16px">${medal}</td>
        <td class="name"><a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a></td>
        <td>${esc(m.grade || "待确定")} · ${esc(m.class_name)}</td>
        <td>${esc(m.team_name)}</td>
        <td>${m.contest_count}</td>
        <td>${m.best_rank ? '第'+m.best_rank+'名' : '—'}</td>
        <td>${m.bronze_count}</td><td>${m.iron_count}</td>
        <td><b style="color:var(--brand)">${m.total_points}</b></td>
      </tr>`;
    }).join("") : `<tr><td colspan="9" class="hint">暂无官方比赛记录。可先同步。</td></tr>`;
    body = `<div class="pbox"><h4>🥇 学生榜（按内容评分）</h4>
      <div class="table-wrap"><table class="student-table">
        <thead><tr><th>名次</th><th>姓名</th><th>年级/班级</th><th>团队</th><th>参赛场次</th><th>最佳名次</th><th>铜牌</th><th>铁牌</th><th>评分</th></tr></thead>
        <tbody>${studentRows}</tbody>
      </table></div></div>`;
  } else if (_groupOfficialSub === "records") {
    body = `<div class="pbox"><h4>📋 全部记录（姓名 / 排名 / 成绩）</h4>
      <div class="filter-row">
        <select id="officialRecordDivision" class="mini-input" onchange="onOfficialRecordFilter()">
          <option value="">全部分区</option>
          <option value="1">Div.1</option><option value="2">Div.2</option>
          <option value="3">Div.3</option><option value="4">Div.4</option>
        </select>
        <select id="officialRecordPageSize" class="mini-input" onchange="onOfficialRecordFilter()">
          <option value="20">每页 20 条</option><option value="50">每页 50 条</option><option value="100">每页 100 条</option>
        </select>
      </div>
      <div class="table-wrap"><table class="student-table">
        <thead><tr><th>姓名</th><th>年级/班级</th><th>比赛</th><th>级别</th><th>日期</th><th>排名</th><th>成绩</th><th>评级</th><th>评分</th></tr></thead>
        <tbody id="officialRecordRows"></tbody>
      </table></div>
      <div id="officialRecordPager" class="pager"></div></div>`;
  } else {
    // 名次矩阵：行=学生，列=最新 12 场比赛，单元格=名次（按奖牌配色）
    const shown = contests.slice(0, 12);
    const byUid = {};
    (d.records || []).forEach(r => {
      const key = r.luogu_uid + ":" + r.contest_id;
      if (!byUid[key] || r.rank < byUid[key].rank) byUid[key] = r;
    });
    const matrix = students.length && shown.length ? `
      <div class="table-wrap matrix-wrap"><table class="student-table matrix-table">
        <thead><tr><th>学生</th>${shown.map(c => `<th title="${esc(c.contest_name)}">
          <div class="matrix-head">Div.${c.division} · ${esc(c.contest_date || '')}</div>
          <div class="matrix-sub">${esc(c.contest_name.length > 14 ? c.contest_name.slice(0, 14) + '…' : c.contest_name)}</div>
        </th>`).join("")}</tr></thead>
        <tbody>${students.map(m => `<tr>
          <td class="name"><a href="https://www.luogu.com.cn/user/${m.luogu_uid}" target="_blank" rel="noopener">${esc(m.name)}</a></td>
          ${shown.map(c => {
            const r = byUid[m.luogu_uid + ":" + c.contest_id];
            return `<td class="matrix-cell">${r ? `<span class="rank-pill medal-${esc(r.level)}" title="${esc(c.contest_name)} · 第 ${r.rank} 名 · ${r.score} 分 · ${esc(MEDAL_LABEL[r.level] || '')}${'★'.repeat(r.stars || 0)}">${r.rank}</span>` : '<span class="sub">—</span>'}</td>`;
          }).join("")}
        </tr>`).join("")}</tbody>
      </table></div>` : `<div class="hint">暂无名次矩阵数据。</div>`;
    body = `<div class="pbox"><h4>📊 学生 × 比赛名次矩阵 <span class="hint-inline">最新 12 场官方赛；单元格为名次，悬停看比赛/分数/评级</span></h4>${matrix}</div>`;
  }

  $("#groupTabContent").innerHTML = `
    ${summary}
    <div class="filter-row" style="margin-top:10px">
      <span class="hint-inline">仅统计洛谷官方 Rated Div.1~4 比赛，系统按完整榜单自动评级，无需审批。第 1~500 名铜级、501~1500 名铁级、其余非 0 分记活跃度。</span>
      <button class="mini primary" onclick="syncGroupOfficialContests('month')">🔄 同步本月</button>
      <button class="mini primary" onclick="syncGroupOfficialContests('quarter')">🔄 同步三月内</button>
      <button class="mini" onclick="pollGroupOfficialSync()">查看同步进度</button>
      <span class="hint-inline" id="groupOfficialSyncHint"></span>
    </div>
    ${subTabs}
    ${body}`;
  if (_groupOfficialSub === "records") renderOfficialRecordTable();
}

let _officialRecordPage = 1;

function onOfficialRecordFilter() {
  _officialRecordPage = 1;
  renderOfficialRecordTable();
}

function goOfficialRecordPage(n) {
  _officialRecordPage = Math.max(1, Number(n) || 1);
  renderOfficialRecordTable();
}

function renderOfficialRecordTable() {
  const box = $("#officialRecordRows");
  if (!box) return;
  const div = $("#officialRecordDivision")?.value || "";
  const all = (_groupOfficialData?.records || []).filter(r => !div || String(r.division || "") === div);
  const pageSize = Number($("#officialRecordPageSize")?.value) || 20;
  const totalPages = Math.max(1, Math.ceil(all.length / pageSize));
  if (_officialRecordPage > totalPages) _officialRecordPage = totalPages;
  const rows = all.slice((_officialRecordPage - 1) * pageSize, _officialRecordPage * pageSize);
  box.innerHTML = rows.length ? rows.map(r => {
    const rankText = r.rank > 0 ? `第 ${r.rank} / ${r.participant_count || '?'} 名` : `未参赛/0分`;
    return `<tr>
      <td class="name">${esc(r.name)}</td>
      <td>${esc(r.grade || '')} · ${esc(r.class_name)}</td>
      <td>${esc(r.contest_name)}</td>
      <td><span class="tag">Div.${r.division}</span></td>
      <td>${esc(r.contest_date || '—')}</td>
      <td>${esc(rankText)}</td>
      <td>${r.score || 0}</td>
      <td>${medalTag(r.level)}${r.stars ? ' ' + '★'.repeat(r.stars) : ''}</td>
      <td><b>${r.points}</b></td>
    </tr>`;
  }).join("") : `<tr><td colspan="9" class="hint">暂无记录。</td></tr>`;
  const pager = $("#officialRecordPager");
  if (pager) pager.innerHTML = buildTablePager(all.length, _officialRecordPage, totalPages, pageSize, "goOfficialRecordPage");
}

async function pollGroupOfficialSync() {
  const box = $("#groupOfficialSyncHint");
  if (!box) return;
  for (let i = 0; i < 24; i++) {
    const s = await api("/luogu-contests/sync/status");
    const progress = s.running && s.contest_total
      ? ` · 比赛 ${s.current_index || 0}/${s.contest_total}`
      : "";
    const current = s.running && s.current_contest ? ` · ${s.current_contest}` : "";
    box.textContent = s.running
      ? `同步中 ${s.done}/${s.total}${progress}${current}${s.note ? " · " + s.note : ""}`
      : (s.message || "");
    if (!s.running) {
      // 同步完成后重新拉取最新数据并刷新表格，否则页面仍显示旧结果。
      if (_currentGroupId) {
        try {
          _groupOfficialData = await api(`/groups/${_currentGroupId}/luogu-contests`);
          if (_groupTab === "official") renderGroupOfficial(_groupOfficialData);
          loadDashboard(); loadNotices();
        } catch (e) { /* 刷新失败不影响状态提示 */ }
      }
      break;
    }
    await new Promise(r => setTimeout(r, 5000));
  }
}

// ================= 更新操作页 =================
let _syncStudents = [];  // 供同步范围下拉与人数预估使用

async function loadSyncScope() {
  _syncStudents = await api("/students");
  const stuSel = $("#syncStudent");
  const cur = stuSel.value;
  stuSel.innerHTML = `<option value="">— 不指定（按上面的范围）—</option>` +
    _syncStudents.map(s => `<option value="${s.luogu_uid}">${esc(
      `${s.grade && s.grade !== "待确定" ? s.grade + " " : ""}${s.class_name === "待确定" ? "" : s.class_name + " · "}${s.name}`
    )} @${esc(s.luogu_name)}</option>`).join("");
  stuSel.value = _syncStudents.some(s => String(s.luogu_uid) === cur) ? cur : "";
  // 活跃度默认跟随顶部全局过滤，用户也可在此单独调整
  $("#syncActive").value = GLOBAL_ACTIVE;
  updateSyncScopeHint();
}

// 计算当前同步范围命中哪些学生（与后端筛选逻辑一致）
function syncScopeMembers() {
  const uid = $("#syncStudent").value;
  if (uid) return _syncStudents.filter(s => String(s.luogu_uid) === uid);
  const days = $("#syncActive").value ? Number($("#syncActive").value) : null;
  return _syncStudents.filter(s => isActive(s.last_submit_at, days));
}

function updateSyncScopeHint() {
  const members = syncScopeMembers();
  const uid = $("#syncStudent").value;
  const days = $("#syncActive").value;
  let label = "全部学生";
  if (uid) label = "指定学生";
  else if (days) label = `近${days}天活跃学生`;
  $("#syncScopeHint").textContent =
    `当前范围：${label}，将同步 ${members.length} / ${_syncStudents.length} 人。` +
    (uid ? "只更新该学生的提交。" : "活跃度按最近提交时间判定；首次同步前无记录的学生不计入活跃范围。");
}

async function loadRules() {
  const list = await api("/rules");
  const box = $("#rules");
  if (!list.length) { box.innerHTML = `<div class="hint">暂无规则。</div>`; return; }
  const km = { no_submit_days: "连续N天无提交", score_below: "总分低于阈值", unsolved_assignments: "N个作业未解题" };
  box.innerHTML = list.map(r => `<div class="row-item"><div>
    <div class="name">${esc(r.name)}</div>
    <div class="sub">${km[r.kind] || esc(r.kind)} · 阈值 ${r.threshold} · ${r.enabled ? "启用" : "停用"}</div>
    </div></div>`).join("");
}

async function loadOpsPage() {
  await Promise.all([loadSyncScope(), loadAutoSync()]);
}

let _autoSyncEnabled = true;

async function loadAutoSync() {
  const data = await api("/settings/auto-sync");
  if (!data || !data.ok) {
    const state = $("#autoSyncState");
    state.className = "auto-sync-status off";
    state.textContent = "加载失败";
    return;
  }
  _autoSyncEnabled = !!data.enabled;
  $("#autoSyncStart").value = data.window_start || "01:00";
  $("#autoSyncEnd").value = data.window_end || "01:10";
  const state = $("#autoSyncState");
  state.className = "auto-sync-status " + (_autoSyncEnabled ? "on" : "off");
  state.textContent = _autoSyncEnabled
    ? (data.run_time ? `有效 · 今日 ${data.run_time}` : "有效")
    : "已关闭";
  const btn = $("#autoSyncToggle");
  btn.textContent = _autoSyncEnabled ? "关闭任务" : "启动任务";
  btn.className = "mini" + (_autoSyncEnabled ? "" : " primary");
  $("#autoSyncStart").disabled = !_autoSyncEnabled;
  $("#autoSyncEnd").disabled = !_autoSyncEnabled;

  const last = data.last_run_at ? fmtTime(data.last_run_at) : "尚未执行";
  const status = data.last_status === "ok" ? "成功" : data.last_status === "error" ? "失败" : data.last_status === "skipped" ? "跳过" : "";
  $("#autoSyncDetail").innerHTML =
    `仅执行增量任务：成员名册 upsert、按 record_id 增量拉取提交、本地成绩快照、团队比赛增量同步、公开赛增量同步（近 30 天已结束比赛，已有名次自动跳过）；不做全量历史回拉或已完成榜单重算。` +
    ` 上次执行：${esc(last)}${status ? `（${status}）` : ""}` +
    (data.last_message ? ` · ${esc(data.last_message)}` : "");
}

async function saveAutoSync(payload) {
  const data = await api("/settings/auto-sync", {
    method: "PUT", body: JSON.stringify(payload),
  });
  if (!data || !data.ok) {
    toast((data && (data.message || data.detail)) || "保存失败");
    await loadAutoSync();
    return false;
  }
  await loadAutoSync();
  return true;
}

function bindAutoSync() {
  $("#autoSyncToggle")?.addEventListener("click", async () => {
    const btn = $("#autoSyncToggle");
    btn.disabled = true;
    const next = !_autoSyncEnabled;
    const ok = await saveAutoSync({
      enabled: next,
      window_start: $("#autoSyncStart").value,
      window_end: $("#autoSyncEnd").value,
    });
    btn.disabled = false;
    if (ok) toast(next ? "每日自动增量更新已启动" : "每日自动增量更新已关闭");
  });
  const onWindowChange = async () => {
    const ok = await saveAutoSync({
      enabled: _autoSyncEnabled,
      window_start: $("#autoSyncStart").value,
      window_end: $("#autoSyncEnd").value,
    });
    if (ok) toast("每日随机时间窗已更新");
  };
  $("#autoSyncStart")?.addEventListener("change", onWindowChange);
  $("#autoSyncEnd")?.addEventListener("change", onWindowChange);
}

function setSyncStatus(text, kind = "") {
  const box = $("#syncStatusBox");
  if (!box) return;
  box.textContent = text || "";
  box.className = `sync-status-box${kind ? " " + kind : ""}`;
}

function bindSync() {
  $$("[data-sync]").forEach(btn => btn.addEventListener("click", async () => {
    const kind = btn.dataset.sync;
    btn.disabled = true;
    setSyncStatus(`正在执行：${btn.textContent.trim()}…`, "running");
    let data;
    if (kind === "members") data = await api("/sync/members", { method: "POST" });
    else if (kind === "students") data = await api("/sync/students", { method: "POST" });
    else if (kind === "submissions") {
      // 优先单个学生；否则按活跃度范围；都不选则全量
      const uid = $("#syncStudent").value;
      const days = $("#syncActive").value;
      const params = [];
      if (uid) params.push("uid=" + encodeURIComponent(uid));
      else if (days) params.push("active_days=" + encodeURIComponent(days));
      const qs = params.length ? "?" + params.join("&") : "";
      data = await api("/sync/submissions" + qs, { method: "POST" });
    }
    else if (kind === "snapshots") data = await api("/sync/snapshots", { method: "POST" });
    else if (kind === "evaluate") data = await api("/monitor/evaluate", { method: "POST" });
    else if (kind === "team-contests") data = await api("/sync/contests", { method: "POST" });
    else if (kind === "luogu-contests") {
      const scope = btn.dataset.scope || "incremental";
      const months = Number(btn.dataset.months || 0);
      data = await api(`/luogu-contests/sync?scope=${encodeURIComponent(scope)}&months=${months}`, { method: "POST" });
      if (data.ok) {
        toast("已启动后台同步");
        setSyncStatus("后台同步中：正在发现比赛…", "running");
        for (let i = 0; i < 24; i++) {
          await new Promise(r => setTimeout(r, 5000));
          const s = await api("/luogu-contests/sync/status");
          const progress = s.contest_total ? `比赛 ${s.current_index || 0}/${s.contest_total}` : "准备中";
          const current = s.current_contest ? ` · 当前：${s.current_contest}` : "";
          const note = s.note ? ` · ${s.note}` : "";
          const skipped = s.skipped ? ` · 跳过 ${s.skipped} 场` : "";
          setSyncStatus(
            `${s.running ? "后台同步中" : "同步结束"}：${progress}${current}${note}${skipped}`,
            s.running ? "running" : "done"
          );
          if (!s.running) {
            setSyncStatus(s.message || "同步完成", "done");
            break;
          }
        }
        btn.disabled = false;
        loadDashboard(); loadNotices();
        return;
      }
    }
    btn.disabled = false;
    const msg = data && data.message ? data.message : (data && data.ok ? "完成" : "失败");
    setSyncStatus(msg, data && data.ok ? "done" : "error");
    toast(msg);
    loadDashboard(); loadNotices();
  }));
}

function bindOps() {
  $("#searchProblem").addEventListener("click", async () => {
    const data = await api("/problems/search", { method: "POST", body: JSON.stringify({ keyword: $("#pSearch").value, page: 1 }) });
    const box = $("#searchResult");
    box.innerHTML = (data.problems || []).length
      ? data.problems.map(p => `<div class="row-item"><div><div class="name">${esc(p.pid)}</div>
          <div class="sub">${esc(p.title || "")}</div></div><div class="spacer"></div>
          <span class="tag">难度 ${p.difficulty ?? "-"}</span></div>`).join("")
      : `<div class="hint">无结果。</div>`;
  });
  $("#addRule").addEventListener("click", async () => {
    const data = await api("/rules", { method: "POST", body: JSON.stringify({
      name: $("#ruleName").value, kind: $("#ruleKind").value,
      threshold: Number($("#ruleThreshold").value) || 0 }) });
    toast(data.message); if (data.ok) loadRules();
  });
  $("#refreshRules").addEventListener("click", loadRules);
}

// ================= 内容评分排名页 =================
let _scoreRows = [];

async function loadScoreboardPage() {
  const data = await api("/content-scores/team");
  _scoreRows = Array.isArray(data.rows) ? data.rows : [];
  $("#scoreboardMeta").textContent = `${data.team || ""} · 共 ${_scoreRows.length} 人`;
  renderScoreboard();
}

function renderScoreboard() {
  const key = $("#scoreboardSort").value || "total";
  const rows = [..._scoreRows].sort((a, b) => (b[key] || 0) - (a[key] || 0) || a.name.localeCompare(b.name));
  const body = $("#scoreboardBody");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="8" class="hint">暂无学生数据。</td></tr>`;
    return;
  }
  body.innerHTML = rows.map((r, i) => {
    const rankCls = i === 0 ? "top1" : i === 1 ? "top2" : i === 2 ? "top3" : "";
    return `<tr>
      <td><span class="rank-chip ${rankCls}">${i + 1}</span></td>
      <td class="name"><a href="javascript:void(0)" onclick="openScoreProfile(${r.uid})">${esc(r.name)}</a><div class="sub">${esc(r.grade || "")} ${esc(r.class_name || "")} · ${esc(r.luogu_name || "")}</div></td>
      <td><b>${r.total}</b></td>
      <td class="sub">${r.certificates}</td>
      <td class="sub">${r.group_contests}</td>
      <td class="sub">${r.luogu_contests}</td>
      <td class="sub">${r.award_count}/${r.group_count}/${r.luogu_count}</td>
      <td><button class="mini" onclick="openScoreProfile(${r.uid})">查看</button></td>
    </tr>`;
  }).join("");
}

async function openScoreProfile(uid) {
  showPage("profile");
  await loadProfilePage();
  const sel = $("#profileStudent");
  if (sel && [...sel.options].some(o => o.value === String(uid))) {
    sel.value = String(uid);
    await loadOneProfile();
  }
}

// ================= 奖项管理页 =================
const MEDAL_LABEL = { diamond: "钻石", gold: "金牌", silver: "银牌", bronze: "铜牌", iron: "铁牌", active: "活跃" };
const MEDAL_EMOJI = { diamond: "💎", gold: "🥇", silver: "🥈", bronze: "🥉", iron: "⚙️", active: "📈" };
const AWARD_STATUS = { pending: "待审批", approved: "已通过", rejected: "已驳回" };
let _awards = [];
let _reviewAwardId = null;
let _certGallery = null;

function medalTag(level, stars) {
  const starText = stars ? " " + "★".repeat(Math.max(1, Math.min(3, Number(stars)))) : "";
  return `<span class="medal-tag medal-${esc(level)}">${MEDAL_EMOJI[level] || "🏅"} ${esc(MEDAL_LABEL[level] || level || "待定级")}${starText}</span>`;
}

function awardActivity(a) {
  return esc(a.activity_label || a.custom_name || a.title || "—");
}

function awardName(a) {
  return esc(a.award_label || a.custom_award || "—");
}

// ---------- 已通过证书分类展示（v0.19.0） ----------
async function loadCertGallery() {
  const box = $("#certGallery");
  if (!box) return;
  const groupBy = $("#certGroupBy").value;
  const level = $("#certLevelFilter").value;
  const keyword = $("#certKeyword").value.trim();
  const data = await api(
    `/awards/certificates?group_by=${encodeURIComponent(groupBy)}`
    + `&level=${encodeURIComponent(level)}&keyword=${encodeURIComponent(keyword)}`
  );
  if (!data || data.ok === false || !Array.isArray(data.groups)) {
    box.innerHTML = `<div class="hint">证书加载失败：${esc((data && data.message) || "未知错误")}</div>`;
    return;
  }
  _certGallery = data;
  const sel = $("#certLevelFilter");
  const keep = sel.value;
  sel.innerHTML = `<option value="">全部等级</option>` + (data.levels || [])
    .map(x => `<option value="${esc(x.key)}">${esc(x.label)}（${Number(x.count) || 0}）</option>`).join("");
  sel.value = keep;
  $("#certGallerySummary").textContent =
    `${data.total} 张证书 · ${data.students} 名学生 · ${(data.groups || []).length} 个分类`;
  if (!data.groups.length) {
    box.innerHTML = `<div class="hint">当前条件下没有已通过审核的证书。学生提交证书并由管理员审批通过后，会按分类出现在这里。</div>`;
    return;
  }
  box.innerHTML = data.groups.map(g => `
    <div class="cert-group">
      <div class="cert-group-head">
        <b>${esc(g.label)}</b><span class="tag info">${Number(g.count) || 0} 张</span>
      </div>
      <div class="cert-grid">${(g.items || []).map(certCard).join("")}</div>
    </div>`).join("");
}

function certCard(d) {
  const url = d.certificate || "";
  const name = d.student_name || d.luogu_name || "—";
  const sub = [d.student_grade, d.student_class, d.award_date].filter(Boolean).join(" · ");
  return `<div class="cert-card">
    <div class="cert-thumb-wrap" data-cert-url="${esc(url)}" title="点击放大查看证书">
      <img class="cert-thumb" src="${esc(url)}" loading="lazy" alt="${esc(name)} 的证书" />
      <span class="cert-zoom">放大查看</span>
    </div>
    <div class="cert-card-body">
      <div class="cert-card-title">${esc(name)} ${medalTag(d.level, d.stars)}</div>
      <div class="cert-card-award">${awardName(d)}</div>
      <div class="sub">${esc(sub || "日期未填")}</div>
      <a class="cert-original" href="${esc(url)}" target="_blank" rel="noopener">查看原图 ↗</a>
    </div>
  </div>`;
}

async function loadAwardsPage() {
  loadCertGallery();
  const status = $("#awardStatusFilter").value;
  const list = await api(`/awards?status=${encodeURIComponent(status)}`);
  _awards = Array.isArray(list) ? list : [];
  const pending = await api("/awards?status=pending");
  const approved = await api("/awards?status=approved");
  $("#awardSummary").textContent = `待审批 ${Array.isArray(pending) ? pending.length : 0} · 已通过 ${Array.isArray(approved) ? approved.length : 0}`;
  $("#awardCount").textContent = `共 ${_awards.length} 条`;
  const body = $("#awardsBody");
  if (!_awards.length) {
    body.innerHTML = `<tr><td colspan="9" class="hint">没有符合条件的奖项。</td></tr>`;
    return;
  }
  body.innerHTML = _awards.map(a => {
    const stCls = a.status === "approved" ? "ok" : a.status === "rejected" ? "danger" : "warning";
    const cert = a.certificate ? `<a href="${esc(a.certificate)}" target="_blank" rel="noopener">查看</a>` : "—";
    const cspRound = a.activity === "csp_j" || a.activity === "csp_s";
    const roundTag = cspRound
      ? ((a.first_round_hints || []).length
          ? `<div class="tag danger" style="margin-top:4px">⚠️ 疑似第一轮，须核对</div>`
          : `<div class="tag warning" style="margin-top:4px">⚠️ 须核对第二轮证书</div>`)
      : "";
    const actions = `<button class="mini" onclick="deleteAwardAdmin(${a.id})">删除</button>`
      + (a.status === "pending" ? `<button class="mini primary" onclick="openAwardReview(${a.id})">审批</button>` : "");
    const finalRating = a.level
      ? medalTag(a.level, a.stars)
      : `<span class="tag warning">待管理员定级</span>`;
    const claimed = a.claimed_level
      ? `${esc(MEDAL_LABEL[a.claimed_level] || a.claimed_level)}<div class="sub">${a.activity === "other" ? "学生自报，待定级" : "系统自动评级"}</div>`
      : "—";
    return `<tr>
      <td class="name">${esc(a.student_name || a.luogu_name || "—")}<div class="sub">${esc(a.student_grade || "")} ${esc(a.student_class || "")}</div></td>
      <td>${awardActivity(a)}${roundTag}</td>
      <td>${awardName(a)}</td>
      <td>${finalRating}</td>
      <td class="sub">${claimed}</td>
      <td class="sub">${esc(a.award_date || "—")}</td>
      <td>${cert}</td>
      <td><span class="tag ${stCls}">${esc(AWARD_STATUS[a.status] || a.status)}</span>${a.review_note ? `<div class="sub">${esc(a.review_note)}</div>` : ""}</td>
      <td>${actions}</td>
    </tr>`;
  }).join("");
}

function openImageLightbox(url) {
  if (!url) return;
  $("#imageLightboxImg").src = url;
  $("#imageLightbox").classList.remove("hidden");
}

function closeImageLightbox() {
  $("#imageLightbox").classList.add("hidden");
  $("#imageLightboxImg").removeAttribute("src");
}

function openAwardReview(id) {
  const a = _awards.find(x => x.id === id);
  if (!a) return;
  _reviewAwardId = id;
  const certUrl = a.certificate || "";
  $("#awardCertPreview").classList.toggle("hidden", !certUrl);
  $("#awardNoCert").classList.toggle("hidden", !!certUrl);
  if (certUrl) {
    $("#awardCertImg").src = certUrl;
    $("#awardCertViewLink").href = certUrl;
  } else {
    $("#awardCertImg").removeAttribute("src");
    $("#awardCertViewLink").removeAttribute("href");
  }
  const activity = a.activity_label || a.custom_name || a.title || "未填写竞赛";
  const award = a.award_label || a.custom_award || "未填写奖项";
  const auto = a.level ? `${MEDAL_LABEL[a.level] || a.level}${"★".repeat(Math.max(1, Math.min(3, Number(a.stars) || 1)))}` : "待管理员定级";
  $("#awardModalInfo").textContent = `${a.student_name || a.luogu_name} · ${activity} · ${award} · 当前评级 ${auto}`;
  const cspRound = a.activity === "csp_j" || a.activity === "csp_s";
  const notice = $("#awardRoundNotice");
  const rejectFirst = $("#rejectFirstRoundAward");
  notice.classList.toggle("hidden", !cspRound);
  rejectFirst.classList.toggle("hidden", !cspRound);
  $("#awardRoundVerified").checked = !!a.second_round_verified;
  if (cspRound) {
    const hints = a.first_round_hints || [];
    const parts = [];
    parts.push(`学生声明：${a.second_round_confirmed ? "已确认上传为第二轮证书" : "未确认（历史记录或漏填）"}`);
    if (a.certificate) parts.push(`<a href="${esc(a.certificate)}" target="_blank" rel="noopener" style="font-weight:600">打开证书核对 ↗</a>`);
    if (hints.length) {
      parts.push(`<div class="csp-round-suspect">⚠️ 疑似第一轮线索（命中：${esc(hints.join("、"))}，来自学生说明或证书原文件名），请务必打开证书核对轮次！</div>`);
    }
    if (a.certificate_original) parts.push(`证书原文件名：${esc(a.certificate_original)}`);
    $("#awardRoundDetail").innerHTML = parts.join("<div style='margin-top:4px'></div>");
  }
  $("#awardReviewLevel").value = a.level || a.claimed_level || "bronze";
  $("#awardReviewStars").value = String(a.stars || 1);
  $("#awardReviewNote").value = "";
  $("#awardModal").classList.remove("hidden");
}

function closeAwardReview() {
  _reviewAwardId = null;
  $("#awardModal").classList.add("hidden");
}

async function submitAwardReview(action) {
  if (!_reviewAwardId) return;
  const a = _awards.find(x => x.id === _reviewAwardId);
  const cspRound = a && (a.activity === "csp_j" || a.activity === "csp_s");
  const verified = !!$("#awardRoundVerified").checked;
  if (action === "approve" && cspRound && !verified) {
    toast("请先打开证书核对为 CSP-J / CSP-S 第二轮成绩，并勾选核对确认");
    $("#awardRoundVerified").focus();
    return;
  }
  const payload = {
    action,
    level: $("#awardReviewLevel").value,
    stars: Number($("#awardReviewStars").value) || 1,
    review_note: $("#awardReviewNote").value,
    second_round_verified: action === "approve" && cspRound ? verified : false,
  };
  const data = await api(`/awards/${_reviewAwardId}/review`, {
    method: "POST", body: JSON.stringify(payload),
  });
  toast(data.message || "审批完成");
  if (data.ok) closeAwardReview();
  loadAwardsPage();
}

async function deleteAwardAdmin(id) {
  if (!confirm("确认删除这条奖项记录？证书图片也会被删除，且不可恢复。")) return;
  const data = await api(`/awards/${id}`, { method: "DELETE" });
  toast(data.message || "已删除");
  loadAwardsPage();
}

// ================= 初始化 =================
function bindCommon() {
  $("#studentScope").addEventListener("change", onStudentFilterChange);
  $("#gradeFilter").addEventListener("change", onStudentFilterChange);
  $("#classFilter").addEventListener("change", onStudentFilterChange);
  $("#solvedWindow").addEventListener("change", onStudentFilterChange);
  $("#solvedMin").addEventListener("input", onStudentFilterChange);
  $("#solvedMax").addEventListener("input", onStudentFilterChange);
  $("#studentSearch").addEventListener("input", onStudentFilterChange);
  $("#activeFilter").addEventListener("change", onStudentFilterChange);
  $("#studentPageSize").addEventListener("change", onStudentFilterChange);
  $("#activeHeader").addEventListener("click", () => {
    _activeSort = _activeSort === "desc" ? "asc" : _activeSort === "asc" ? null : "desc";
    renderStudents();
  });
  // 全局活跃度过滤：初始化同步浏览器可能恢复的选中值，切换时重新加载当前栏目
  const ga = $("#globalActive");
  GLOBAL_ACTIVE = ga.value;
  ga.addEventListener("change", (e) => {
    GLOBAL_ACTIVE = e.target.value;
    refreshCurrentPage();
  });
  $("#refreshStudents").addEventListener("click", () => { loadStudents(); loadNotices(); fillClassSelects(); });
  $("#syncRemarks").addEventListener("click", syncTeamRemarks);
  $("#refreshMembers").addEventListener("click", loadMembers);
  $("#scoreboardSort").addEventListener("change", renderScoreboard);
  $("#refreshScoreboard").addEventListener("click", loadScoreboardPage);
  $("#awardStatusFilter").addEventListener("change", loadAwardsPage);
  $("#refreshAwards").addEventListener("click", loadAwardsPage);
  $("#certGroupBy").addEventListener("change", loadCertGallery);
  $("#certLevelFilter").addEventListener("change", loadCertGallery);
  $("#refreshCertGallery").addEventListener("click", loadCertGallery);
  $("#certKeyword").addEventListener("keydown", (e) => { if (e.key === "Enter") loadCertGallery(); });
  $("#certKeyword").addEventListener("change", loadCertGallery);
  $("#certGallery").addEventListener("click", (e) => {
    const t = e.target.closest("[data-cert-url]");
    if (t) openImageLightbox(t.getAttribute("data-cert-url"));
  });
  $("#cancelAwardReview").addEventListener("click", closeAwardReview);
  $("#awardCertImg").addEventListener("click", () => openImageLightbox($("#awardCertImg").getAttribute("src")));
  $("#imageLightbox").addEventListener("click", closeImageLightbox);
  $("#imageLightboxClose").addEventListener("click", (e) => { e.stopPropagation(); closeImageLightbox(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#imageLightbox").classList.contains("hidden")) closeImageLightbox();
  });
  $("#approveAward").addEventListener("click", () => submitAwardReview("approve"));
  $("#rejectAward").addEventListener("click", () => submitAwardReview("reject"));
  $("#rejectFirstRoundAward").addEventListener("click", () => {
    $("#awardReviewNote").value = "经核对为第一轮成绩证书；本系统只认可 CSP-J / CSP-S 第二轮（上机认证）成绩，请上传第二轮证书后重新申报。";
    submitAwardReview("reject");
  });
  $("#awardModal").addEventListener("click", e => { if (e.target.id === "awardModal") closeAwardReview(); });
  $("#saveEdit").addEventListener("click", saveEdit);
  $("#cancelEdit").addEventListener("click", closeEdit);
  $("#editModal").addEventListener("click", e => { if (e.target.id === "editModal") closeEdit(); });
  // 一键升级
  $("#openUpgrade").addEventListener("click", openUpgradePreview);
  $("#cancelUpgrade").addEventListener("click", closeUpgrade);
  $("#confirmUpgrade").addEventListener("click", confirmUpgrade);
  $("#upgradeModal").addEventListener("click", e => { if (e.target.id === "upgradeModal") closeUpgrade(); });
  $("#profileStudent").addEventListener("change", loadOneProfile);
  $("#syncActive").addEventListener("change", updateSyncScopeHint);
  $("#syncStudent").addEventListener("change", updateSyncScopeHint);
  $("#refreshStats").addEventListener("click", loadStats);
  $("#refreshRetired").addEventListener("click", loadRetired);
  $("#statsDays").addEventListener("change", loadStats);
  $("#statsClass").addEventListener("change", loadStats);
  // 团队管理
  $("#refreshTeams").addEventListener("click", loadTeamsPage);
  $("#addTeamBtn").addEventListener("click", async () => {
    const id = $("#newTeamId").value.trim();
    if (!id || !/^\d+$/.test(id)) { toast("请输入正确的洛谷团队 ID"); return; }
    const data = await api("/teams", { method: "POST", body: JSON.stringify({
      luogu_team_id: Number(id), name: $("#newTeamName").value.trim(),
    })});
    toast(data.message);
    if (data.ok) { $("#newTeamId").value = ""; $("#newTeamName").value = ""; loadTeamsPage(); }
  });
  // 兴趣组
  $("#refreshGroups").addEventListener("click", loadGroupsPage);
  $("#showCreateGroup").addEventListener("click", () => openGroupModal());
  $("#cancelGroup").addEventListener("click", closeGroupModal);
  $("#saveGroup").addEventListener("click", saveGroup);
  $("#groupModal").addEventListener("click", e => { if (e.target.id === "groupModal") closeGroupModal(); });
  $("#groupName").addEventListener("input", () => {});
  $("#studentPickerSearch").addEventListener("input", renderPicker);
  $("#studentPickerTeam").addEventListener("change", renderPicker);
  $("#closeGroupDash").addEventListener("click", () => $("#groupDashPanel").classList.add("hidden"));
  // 管理员会话
  $("#logoutBtn").addEventListener("click", logoutAdmin);
  $("#changePwdBtn").addEventListener("click", openPwdModal);
  $("#cancelPwd").addEventListener("click", closePwdModal);
  $("#savePwd").addEventListener("click", savePwd);
  $("#pwdModal").addEventListener("click", e => { if (e.target.id === "pwdModal") closePwdModal(); });
  // 系统设置
  $("#refreshSettings").addEventListener("click", loadSettingsPage);
  $("#saveLuoguBind").addEventListener("click", saveLuoguBind);
  $("#clearLuoguBind").addEventListener("click", clearLuoguBind);
  $("#addAdminBtn").addEventListener("click", addAdminAccount);
}

bindNav();
bindSync();
bindAutoSync();
bindOps();
bindCommon();

// 先加载团队列表与团队选择器，再打开默认页，保证首个请求就带上正确的 team_id
(async function init() {
  await loadAdminInfo();
  await loadVersion();
  const isSys = !!(ADMIN_ME && ADMIN_ME.is_sysadmin);
  if (!isSys) await loadTeamSwitcher();
  const hash = location.hash.replace("#", "");
  const [page, query] = hash.split("?");
  showPage(PAGE_LOADERS[page] ? page : (isSys ? "settings" : "home"));
  // 深链接：#groups?group=<id>&tab=learn|contest 自动展开兴趣组看板
  if (page === "groups" && query) {
    const params = new URLSearchParams(query);
    const gid = Number(params.get("group"));
    if (gid) {
      const tab = params.get("tab") === "contest" ? "contest" : "learn";
      openGroupDashboard(gid, "", tab);
    }
  }
})();
window.addEventListener("resize", () => {
  if (!$("#page-stats").classList.contains("hidden")) loadStats();
});
