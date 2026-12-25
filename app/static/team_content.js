// 团队管理内容（v0.18.0）：拓展题库（三步向导）、教学资源与洛谷题库算法分类
// 依赖 app.js 提供的 $ / $$ / api / apiForm / esc / toast / _teamsCache

let _tcTab = "basic";
let _tcSub = "courses";
let _tcProblems = [];
let _tcCourses = [];
let _tcStandalone = [];
let _tcModalSubmit = null;

// 洛谷题库算法分类状态
let _bankOverview = null;
let _bankGroup = "algorithm";
let _bankTagId = null;
let _bankOpenRoots = new Set([-2]);
let _bankStudents = [];

// 三步建题向导状态
let _tcWizId = null;
let _tcWizStep = 1;
let _tcWizCases = [];
let _tcWizLuoguPid = "";

const TC_DIFF = ["", "入门", "普及-", "普及+/提高", "提高+/省选-", "省选/NOI-"];

function tcTeamChecks(prefix, selected = []) {
  const ids = (selected || []).map(Number);
  if (!_teamsCache || !_teamsCache.length) {
    return `<div class="hint">当前管理员名下暂无团队，可先不关联，稍后在编辑中勾选。</div>`;
  }
  return `<div class="tc-team-checks">` + _teamsCache.map(t =>
    `<label class="tc-check"><input type="checkbox" name="${prefix}_team" value="${t.id}" ${ids.includes(t.id) ? "checked" : ""} /> ${esc(t.name)}（${t.luogu_team_id}）</label>`
  ).join("") + `</div>`;
}

function tcGetTeams(prefix) {
  return $$(`input[name="${prefix}_team"]:checked`).map(el => Number(el.value));
}

function tcTeamNames(ids) {
  if (!ids || !ids.length) return `<span class="hint-inline">未关联团队</span>`;
  return ids.map(id => {
    const t = (_teamsCache || []).find(x => x.id === id);
    return `<span class="tag">${esc(t ? t.name : ("团队 #" + id))}</span>`;
  }).join(" ");
}

function tcRefreshWizTeams() {
  const box = $("#wzTeamChecks");
  const p = _tcWizId ? _tcProblems.find(x => x.id === _tcWizId) : null;
  if (box) box.innerHTML = tcTeamChecks("wz", p ? p.team_ids : []);
}

async function tcLoadActive() {
  tcRefreshWizTeams();
  if (_tcTab === "problems") {
    await tcLoadProblems();
    if (_tcWizStep === 3 && _tcWizId) await tcWizLoadCases();
    return;
  }
  if (_tcTab === "resources") return _tcSub === "courses" ? tcLoadCourses() : tcLoadStandalone();
  if (_tcTab === "bank") return tcBankLoadOverview();
  return Promise.resolve();
}

function tcSwitchTab(name) {
  _tcTab = name;
  $$("[data-tctab]").forEach(b => b.classList.toggle("active", b.dataset.tctab === name));
  $$(".tc-pane").forEach(p => p.classList.toggle("hidden", p.id !== "tcPane" + name[0].toUpperCase() + name.slice(1)));
  return tcLoadActive();
}

function tcSwitchSub(name) {
  _tcSub = name;
  $$("[data-tcsub]").forEach(b => b.classList.toggle("active", b.dataset.tcsub === name));
  $("#tcSubCourses").classList.toggle("hidden", name !== "courses");
  $("#tcSubFiles").classList.toggle("hidden", name !== "files");
  return tcLoadActive();
}

// ================= 通用弹窗 =================

function tcOpenModal(title, bodyHtml, submitLabel, onSubmit) {
  $("#tcModalTitle").textContent = title;
  $("#tcModalBody").innerHTML = bodyHtml;
  $("#tcModalSubmit").textContent = submitLabel || "保存";
  _tcModalSubmit = onSubmit;
  $("#tcModal").classList.remove("hidden");
}

function tcCloseModal() {
  $("#tcModal").classList.add("hidden");
  _tcModalSubmit = null;
}

// ================= 拓展题库列表 =================

async function tcLoadProblems() {
  const data = await api("/team-content/problems");
  _tcProblems = data.items || [];
  $("#tcProblemSummary").textContent = `共 ${_tcProblems.length} 题`;
  const box = $("#tcProblemList");
  if (!_tcProblems.length) {
    box.innerHTML = `<div class="hint">暂无自建题目。请在上方按「1.题面 → 2.题目设置 → 3.上传测试数据」新建。</div>`;
    return;
  }
  box.innerHTML = _tcProblems.map(p => {
    const pushTag = p.luogu_pid
      ? `<span class="tag ok">洛谷 ${esc(p.luogu_pid)}</span>`
      : (p.push_error ? `<span class="tag warning">推送失败</span>` : `<span class="tag">未推送</span>`);
    return `<div class="tc-item">
      <div class="tc-item-head">
        <span class="name">${esc(p.title)}</span>
        <span class="tag tc-diff-${p.difficulty}">${TC_DIFF[p.difficulty] || ("难度 " + p.difficulty)}</span>
        ${pushTag}
        <span class="spacer"></span>
        <span class="hint-inline">#${p.id}</span>
      </div>
      <div class="tc-item-meta">
        <span>样例 ${(p.examples || []).length} 组 · 测试数据 ${p.testcase_count} 组</span>
        ${(p.tags || []).length ? `<span>标签：${p.tags.map(esc).join("、")}</span>` : ""}
        <span>团队：${tcTeamNames(p.team_ids)}</span>
      </div>
      ${p.push_error ? `<div class="hint" style="color:#b91c1c">洛谷推送失败：${esc(p.push_error)}</div>` : ""}
      <div class="tc-item-actions">
        <button class="mini primary" onclick="tcEditProblem(${p.id})">编辑 / 测试数据</button>
        <a class="mini" href="/api/team-content/problems/${p.id}/testdata/export-zip" download>导出洛谷数据包</a>
        <button class="mini" onclick="tcPushProblem(${p.id}, this)">${p.luogu_pid ? "重新推送洛谷" : "推送洛谷"}</button>
        <button class="mini danger" onclick="tcDeleteProblem(${p.id}, '${esc(p.title)}')">删除</button>
      </div>
    </div>`;
  }).join("");
}

// ================= 三步向导：1. 添加题面 =================

function tcWizExamplesHtml(examples) {
  const list = examples && examples.length ? examples : [{ input: "", output: "" }];
  return `<div id="wzExamples">` + list.map(ex => `
    <div class="tc-example-row">
      <textarea placeholder="样例输入">${esc(ex.input || "")}</textarea>
      <textarea placeholder="样例输出">${esc(ex.output || "")}</textarea>
      <button type="button" class="mini danger" onclick="this.parentElement.remove()">删除</button>
    </div>`).join("") + `</div>
    <button type="button" class="mini" id="wzAddExample">+ 添加样例</button>`;
}

function tcWizCollectExamples() {
  return $$("#wzExamples .tc-example-row").map(row => ({
    input: row.children[0].value,
    output: row.children[1].value,
  })).filter(ex => ex.input.trim() || ex.output.trim());
}

function tcWizFill(p) {
  $("#wzTitle").value = p ? p.title : "";
  $("#wzBackground").value = p ? p.background : "";
  $("#wzDescription").value = p ? p.description : "";
  $("#wzInput").value = p ? p.input_format : "";
  $("#wzOutput").value = p ? p.output_format : "";
  $("#wzHint").value = p ? p.hint : "";
  $("#wzDifficulty").value = p ? String(p.difficulty || 1) : "1";
  $("#wzTags").value = p ? (p.tags || []).join(", ") : "";
  $("#wzTime").value = p ? p.time_limit_ms : 1000;
  $("#wzMem").value = p ? p.memory_limit_mb : 256;
  $("#wzFillTime").value = p ? p.time_limit_ms : 1000;
  $("#wzFillMem").value = p ? p.memory_limit_mb : 256;
  $("#wzFillSubtask").value = 0;
  $("#wzFillScore").value = 10;
  const holder = $("#wzExamples");
  holder.outerHTML = tcWizExamplesHtml(p ? p.examples : []);
  tcBind("wzAddExample", "click", tcWizAddExample);
  tcRefreshWizTeams();
}

function tcWizAddExample() {
  $("#wzExamples").insertAdjacentHTML("beforeend", `
    <div class="tc-example-row">
      <textarea placeholder="样例输入"></textarea>
      <textarea placeholder="样例输出"></textarea>
      <button type="button" class="mini danger" onclick="this.parentElement.remove()">删除</button>
    </div>`);
}

function tcWizReset(p = null) {
  _tcWizId = p ? p.id : null;
  _tcWizLuoguPid = p ? (p.luogu_pid || "") : "";
  _tcWizCases = [];
  tcWizFill(p);
  $("#wzSavedBanner").classList.add("hidden");
  $("#wzCaseTable").innerHTML = `<div class="hint">上传测试数据后，可在此逐点设置时间、空间、子任务与分值。</div>`;
  $("#wzExportZip").setAttribute("href", "#");
  $("#mdProblemText").value = "";
  $("#mdPasteBox").classList.add("hidden");
  $("#mdImportResult").classList.add("hidden");
  tcWizStep(1);
}

function tcWizStep(n) {
  _tcWizStep = n;
  $$("[data-wstep]").forEach(b => b.classList.toggle("active", Number(b.dataset.wstep) === n));
  for (let i = 1; i <= 3; i++) {
    $("#tcWizStep" + i).classList.toggle("hidden", i !== n);
  }
  if (n === 2) tcRefreshWizTeams();
  if (n === 3 && _tcWizId) tcWizLoadCases();
}

function tcWizCollectProblem() {
  return {
    title: $("#wzTitle").value.trim(),
    background: $("#wzBackground").value,
    description: $("#wzDescription").value,
    input_format: $("#wzInput").value,
    output_format: $("#wzOutput").value,
    examples: tcWizCollectExamples(),
    hint: $("#wzHint").value,
    difficulty: Number($("#wzDifficulty").value) || 1,
    tags: $("#wzTags").value.split(/[,，\s]+/).map(s => s.trim()).filter(Boolean),
    time_limit_ms: Number($("#wzTime").value) || 1000,
    memory_limit_mb: Number($("#wzMem").value) || 256,
    team_ids: tcGetTeams("wz"),
    auto_push: false,
  };
}

async function tcParseMdFill() {
  const markdown = $("#mdProblemText").value.trim();
  if (!markdown) { toast("请先粘贴题目的 Markdown 代码"); return; }
  const data = await api("/team-content/problems/import-markdown", {
    method: "POST",
    body: JSON.stringify({ markdown, title: "", dry_run: true }),
  });
  const box = $("#mdImportResult");
  if (!data.ok || !data.parsed) {
    box.classList.remove("hidden"); box.classList.add("fail");
    box.textContent = data.message || "解析失败";
    toast(data.message || "解析失败");
    return;
  }
  const p = data.parsed;
  $("#wzTitle").value = p.title || "";
  $("#wzBackground").value = p.background || "";
  $("#wzDescription").value = p.description || "";
  $("#wzInput").value = p.input_format || "";
  $("#wzOutput").value = p.output_format || "";
  $("#wzHint").value = p.hint || "";
  $("#wzExamples").outerHTML = tcWizExamplesHtml(p.examples || []);
  tcBind("wzAddExample", "click", tcWizAddExample);
  if (p.difficulty) $("#wzDifficulty").value = String(p.difficulty);
  if (p.time_limit_ms) $("#wzTime").value = p.time_limit_ms;
  if (p.memory_limit_mb) $("#wzMem").value = p.memory_limit_mb;
  if ((p.tags || []).length) $("#wzTags").value = p.tags.join(", ");
  box.classList.remove("hidden", "fail");
  box.textContent = `解析成功：${p.title || "未命名"}，${(p.examples || []).length} 组样例。请核对下方内容后点「下一步」。`;
  toast("Markdown 已解析并填入题面表单");
}

async function tcWizSaveProblem() {
  const body = tcWizCollectProblem();
  if (!body.title) { toast("请先填写题目标题"); return false; }
  const url = _tcWizId ? `/team-content/problems/${_tcWizId}` : "/team-content/problems";
  const data = await api(url, { method: _tcWizId ? "PUT" : "POST", body: JSON.stringify(body) });
  toast(data.message || (data.ok ? "已保存" : "保存失败"));
  if (!data.ok) return false;
  if (data.id) _tcWizId = data.id;
  await tcLoadProblems();
  tcWizShowBanner();
  return true;
}

function tcWizShowBanner() {
  const box = $("#wzSavedBanner");
  if (!_tcWizId) { box.classList.add("hidden"); return; }
  const p = _tcProblems.find(x => x.id === _tcWizId);
  _tcWizLuoguPid = p ? (p.luogu_pid || "") : "";
  box.classList.remove("hidden", "fail");
  box.innerHTML = `✅ 题目已保存到本系统（#${_tcWizId}）· ` +
    (_tcWizLuoguPid
      ? `洛谷题号：<b>${esc(_tcWizLuoguPid)}</b>`
      : `洛谷题面尚未推送（可在第 3 步点「推送题面与设置到洛谷」）`) +
    ` · 固定设置：数据下载关闭 / 显示分数（OI 模式）/ 隐藏`;
}

async function tcWizStep1Next() {
  if (!$("#wzTitle").value.trim()) { toast("请先填写题目标题"); return; }
  tcWizStep(2);
}

async function tcWizStep2Next() {
  const ok = await tcWizSaveProblem();
  if (ok) tcWizStep(3);
}

async function tcEditProblem(pid) {
  const p = _tcProblems.find(x => x.id === pid) || (await api("/team-content/problems")).items.find(x => x.id === pid);
  if (!p) return;
  tcWizReset(p);
  $("#wizardPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

// ================= 三步向导：3. 上传测试数据 =================

function tcWizCasesHtml(pid, items) {
  if (!items.length) {
    return `<div class="hint">还没有测试数据。请在上方选择 zip 或 .in/.out 文件后点「上传数据」。</div>`;
  }
  return `<table class="student-table">
    <thead><tr><th>数据点</th><th>时间 (ms)</th><th>空间 (MiB)</th><th>子任务</th><th>分值</th><th>操作</th></tr></thead>
    <tbody>` + items.map(c => `<tr>
      <td class="name">#${c.case_index}: ${esc(c.input_name || "?")} / ${esc(c.output_name || "?")}
        <div class="sub">输入 ${c.input_size} B · 输出 ${c.output_size} B</div></td>
      <td><input class="tc-case-input" data-cid="${c.id}" data-k="time_limit_ms" type="number" value="${c.time_limit_ms}" style="width:90px" /></td>
      <td><input class="tc-case-input" data-cid="${c.id}" data-k="memory_limit_mb" type="number" value="${c.memory_limit_mb}" style="width:80px" /></td>
      <td><input class="tc-case-input" data-cid="${c.id}" data-k="subtask_id" type="number" value="${c.subtask_id}" style="width:70px" /></td>
      <td><input class="tc-case-input" data-cid="${c.id}" data-k="score" type="number" value="${c.score}" style="width:70px" /></td>
      <td>
        <button type="button" class="mini" onclick="tcWizSaveCase(${c.id}, this)">保存</button>
        ${c.input_name ? `<a class="mini" href="/api/team-content/problems/${pid}/testdata/${c.id}/input" download>↓in</a>` : ""}
        ${c.output_name ? `<a class="mini" href="/api/team-content/problems/${pid}/testdata/${c.id}/output" download>↓out</a>` : ""}
        <button type="button" class="mini danger" onclick="tcWizDeleteCase(${c.id})">×</button>
      </td>
    </tr>`).join("") + `</tbody></table>`;
}

async function tcWizLoadCases() {
  if (!_tcWizId) return;
  const data = await api(`/team-content/problems/${_tcWizId}/testdata`);
  _tcWizCases = data.items || [];
  $("#wzCaseTable").innerHTML = tcWizCasesHtml(_tcWizId, _tcWizCases);
  $("#wzExportZip").setAttribute("href", `/api/team-content/problems/${_tcWizId}/testdata/export-zip`);
  tcWizShowBanner();
}

function tcWizFillValues() {
  return {
    time_limit_ms: Number($("#wzFillTime").value) || 1000,
    memory_limit_mb: Number($("#wzFillMem").value) || 256,
    subtask_id: Number($("#wzFillSubtask").value) || 0,
    score: Number($("#wzFillScore").value) || 0,
  };
}

async function tcWizUploadTests() {
  if (!_tcWizId) { toast("请先完成第 2 步保存题目"); return; }
  const files = $("#wzTestFiles").files;
  if (!files.length) { toast("请选择 .in/.out 文件或 zip 数据包"); return; }
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  const vals = tcWizFillValues();
  for (const [k, v] of Object.entries(vals)) fd.append(k, String(v));
  const btn = $("#wzUploadTests");
  btn.disabled = true; btn.textContent = "上传中…";
  const data = await apiForm(`/team-content/problems/${_tcWizId}/testdata`, { method: "POST", body: fd });
  btn.disabled = false; btn.textContent = "上传数据";
  toast(data.message || (data.ok ? "上传成功" : "上传失败"));
  if (data.ok) {
    $("#wzTestFiles").value = "";
    await tcWizLoadCases();
    await tcLoadProblems();
  }
}

async function tcWizApplyFill() {
  if (!_tcWizId) { toast("请先保存题目"); return; }
  const data = await api(`/team-content/problems/${_tcWizId}/testdata/batch`, {
    method: "PUT", body: JSON.stringify(tcWizFillValues()),
  });
  toast(data.message || (data.ok ? "已一键填充" : "填充失败"));
  if (data.ok) await tcWizLoadCases();
}

async function tcWizSaveCase(cid, btn) {
  const row = btn.closest("tr");
  const payload = { time_limit_ms: 1000, memory_limit_mb: 256, subtask_id: 0, score: 10 };
  row.querySelectorAll(".tc-case-input").forEach(inp => {
    payload[inp.dataset.k] = Number(inp.value) || 0;
  });
  const data = await api(`/team-content/problems/${_tcWizId}/testdata/${cid}`, {
    method: "PUT", body: JSON.stringify(payload),
  });
  toast(data.message || (data.ok ? "已保存" : "保存失败"));
  if (data.ok) await tcWizLoadCases();
}

async function tcWizDeleteCase(cid) {
  if (!confirm("确定删除该测试点吗？")) return;
  const data = await api(`/team-content/problems/${_tcWizId}/testdata/${cid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) { await tcWizLoadCases(); await tcLoadProblems(); }
}

async function tcWizPushLuogu() {
  if (!_tcWizId) { toast("请先保存题目"); return; }
  const ok = await tcWizSaveProblem();
  if (!ok) return;
  const btn = $("#wzPushLuogu");
  btn.disabled = true; btn.textContent = "推送中…";
  const data = await api(`/team-content/problems/${_tcWizId}/push-luogu`, { method: "POST" });
  btn.disabled = false; btn.textContent = "🔗 推送题面与设置到洛谷";
  toast(data.message || (data.ok ? "推送成功" : "推送失败"));
  await tcLoadProblems();
  tcWizShowBanner();
}

async function tcPushProblem(pid, btn) {
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "推送中…";
  const data = await api(`/team-content/problems/${pid}/push-luogu`, { method: "POST" });
  btn.disabled = false; btn.textContent = old;
  toast(data.message || (data.ok ? "推送成功" : "推送失败"));
  await tcLoadProblems();
  if (_tcWizId === pid) tcWizShowBanner();
}

async function tcDeleteProblem(pid, title) {
  if (!confirm(`确定删除题目「${title}」吗？本系统保存的题面与测试数据将一并删除（不影响已推送到洛谷的题目）。`)) return;
  const data = await api(`/team-content/problems/${pid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) {
    if (_tcWizId === pid) tcWizReset();
    await tcLoadProblems();
  }
}

// ================= 课程资源 =================

function tcCourseResHtml(cid, resources) {
  if (!resources.length) return `<div class="hint">该课程下还没有视频或文件资源。</div>`;
  return resources.map(r => {
    const isVideo = r.kind === "video";
    const link = r.file_name
      ? `<a class="tag ok" href="/api/team-content/courses/${cid}/resources/${r.id}/download" download>📥 ${esc(r.file_name)}（${esc(r.file_size_text)}）</a>`
      : (r.url ? `<a class="tag ok" href="${esc(r.url)}" target="_blank" rel="noopener">🔗 打开链接 ↗</a>` : `<span class="tag">无文件</span>`);
    return `<div class="tc-res-row">
      <span class="tag">${isVideo ? "🎬 视频" : "📄 文件"}</span>
      <b>${esc(r.title)}</b>
      ${r.description ? `<span class="hint-inline">${esc(r.description)}</span>` : ""}
      ${link}
      <span class="spacer"></span>
      <button type="button" class="mini" onclick="tcOpenCourseResForm(${cid}, ${JSON.stringify(r).replace(/"/g, "&quot;")})">编辑</button>
      <button type="button" class="mini danger" onclick="tcDeleteCourseRes(${cid}, ${r.id})">删除</button>
    </div>`;
  }).join("");
}

async function tcLoadCourses() {
  const data = await api("/team-content/courses");
  _tcCourses = data.items || [];
  $("#courseSummary").textContent = `共 ${_tcCourses.length} 门课程`;
  const box = $("#courseList");
  if (!_tcCourses.length) {
    box.innerHTML = `<div class="hint">还没有课程。点「+ 新建课程」创建后，即可在课程下添加视频与文件资源。</div>`;
    return;
  }
  box.innerHTML = _tcCourses.map(c => `<div class="tc-item">
    <div class="tc-item-head">
      <span class="name">${esc(c.title)}</span>
      <span class="hint-inline">${(c.resources || []).length} 项资源</span>
      <span class="spacer"></span>
      <span class="tc-tags">${tcTeamNames(c.team_ids)}</span>
      <button type="button" class="mini primary" onclick="tcOpenCourseResForm(${c.id})">+ 添加资源</button>
      <button type="button" class="mini" onclick="tcOpenCourseForm(${JSON.stringify(c).replace(/"/g, "&quot;")})">编辑课程</button>
      <button type="button" class="mini danger" onclick="tcDeleteCourse(${c.id}, '${esc(c.title)}')">删除课程</button>
    </div>
    ${c.description ? `<div class="tc-item-meta">${esc(c.description)}</div>` : ""}
    <div class="tc-list" style="margin-top:6px;gap:0">${tcCourseResHtml(c.id, c.resources || [])}</div>
  </div>`).join("");
}

function tcOpenCourseForm(c = null) {
  const isEdit = !!c;
  const body = `
    <label class="tc-field-label">课程名称 *</label>
    <input id="tcCTitle" value="${esc(c ? c.title : "")}" placeholder="如：CSP-J 入门班 · 第 1 讲" />
    <label class="tc-field-label">课程简介</label>
    <textarea id="tcCDesc" rows="3">${esc(c ? c.description : "")}</textarea>
    <label class="tc-field-label">排序号（越小越靠前）</label>
    <input id="tcCOrder" type="number" value="${c ? c.sort_order : 0}" />
    <label class="tc-field-label">关联团队</label>
    ${tcTeamChecks("cf", c ? c.team_ids : [])}`;
  tcOpenModal(isEdit ? `编辑课程 · ${c.title}` : "新建课程", body, "保存课程", async () => {
    const payload = {
      title: $("#tcCTitle").value.trim(),
      description: $("#tcCDesc").value,
      sort_order: Number($("#tcCOrder").value) || 0,
      team_ids: tcGetTeams("cf"),
    };
    if (!payload.title) { toast("请填写课程名称"); return; }
    const data = isEdit
      ? await api(`/team-content/courses/${c.id}`, { method: "PUT", body: JSON.stringify(payload) })
      : await api("/team-content/courses", { method: "POST", body: JSON.stringify(payload) });
    toast(data.message || (data.ok ? "已保存" : "保存失败"));
    if (data.ok) { tcCloseModal(); await tcLoadCourses(); }
  });
}

async function tcDeleteCourse(cid, title) {
  if (!confirm(`确定删除课程「${title}」及其下所有视频与文件资源吗？`)) return;
  const data = await api(`/team-content/courses/${cid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) await tcLoadCourses();
}

function tcOpenCourseResForm(cid, r = null) {
  const isEdit = !!r;
  const kind = r ? r.kind : "video";
  const body = `
    <label class="tc-field-label">资源类型</label>
    <select id="tcRK">
      <option value="video" ${kind === "video" ? "selected" : ""}>🎬 视频资源</option>
      <option value="file" ${kind === "file" ? "selected" : ""}>📄 文件资源</option>
    </select>
    <label class="tc-field-label">资源名称 *</label>
    <input id="tcRTitle" value="${esc(r ? r.title : "")}" placeholder="如：第 1 讲 · 顺序结构" />
    <label class="tc-field-label">说明（可选）</label>
    <input id="tcRDesc" value="${esc(r ? r.description : "")}" placeholder="简短说明" />
    <label class="tc-field-label">视频 / 资源外链（B站、腾讯视频、网盘等，留空则使用本地文件）</label>
    <input id="tcRUrl" value="${esc(r ? r.url : "")}" placeholder="https://…" />
    <label class="tc-field-label">上传本地文件（视频或通用教学文件，≤50MB）</label>
    <input type="file" id="tcRFile" />
    ${r && r.file_name ? `<div class="hint">当前文件：${esc(r.file_name)}（${esc(r.file_size_text)}），不选新文件则保留原文件。</div>` : ""}`;
  tcOpenModal(isEdit ? "编辑课程资源" : "添加课程资源", body, "保存资源", async () => {
    const fd = new FormData();
    fd.append("kind", $("#tcRK").value);
    fd.append("title", $("#tcRTitle").value.trim());
    fd.append("description", $("#tcRDesc").value);
    fd.append("url", $("#tcRUrl").value.trim());
    if ($("#tcRFile").files.length) fd.append("file", $("#tcRFile").files[0]);
    const url = isEdit ? `/team-content/courses/${cid}/resources/${r.id}` : `/team-content/courses/${cid}/resources`;
    const data = await apiForm(url, { method: isEdit ? "PUT" : "POST", body: fd });
    toast(data.message || (data.ok ? "已保存" : "保存失败"));
    if (data.ok) { tcCloseModal(); await tcLoadCourses(); }
  });
}

async function tcDeleteCourseRes(cid, rid) {
  if (!confirm("确定删除该课程资源吗？")) return;
  const data = await api(`/team-content/courses/${cid}/resources/${rid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) await tcLoadCourses();
}

// ================= 独立文件资源 =================

async function tcLoadStandalone() {
  const data = await api("/team-content/resources");
  _tcStandalone = data.items || [];
  $("#standaloneSummary").textContent = `共 ${_tcStandalone.length} 个文件`;
  const box = $("#standaloneList");
  if (!_tcStandalone.length) {
    box.innerHTML = `<div class="hint">还没有独立文件资源，点「+ 上传文件」添加教案、课件、代码模板等资料。</div>`;
    return;
  }
  box.innerHTML = _tcStandalone.map(r => `<div class="tc-item">
    <div class="tc-item-head">
      <span class="name">${esc(r.title)}</span>
      <span class="tag">${esc(r.file_name || "文件")}</span>
      <span class="hint-inline">${esc(r.file_size_text)}</span>
      <span class="spacer"></span>
      <span class="tc-tags">${tcTeamNames(r.team_ids)}</span>
      <a class="mini" href="/api/team-content/resources/${r.id}/download" download>下载</a>
      <button type="button" class="mini" onclick="tcOpenStandaloneForm(${JSON.stringify(r).replace(/"/g, "&quot;")})">编辑</button>
      <button type="button" class="mini danger" onclick="tcDeleteStandalone(${r.id}, '${esc(r.title)}')">删除</button>
    </div>
    ${r.description ? `<div class="tc-item-meta">${esc(r.description)}</div>` : ""}
  </div>`).join("");
}

function tcOpenStandaloneForm(r = null) {
  const isEdit = !!r;
  const body = `
    <label class="tc-field-label">资源名称 *</label>
    <input id="tcSTitle" value="${esc(r ? r.title : "")}" placeholder="如：NOIP 历年真题汇编" />
    <label class="tc-field-label">说明（可选）</label>
    <textarea id="tcSDesc" rows="2">${esc(r ? r.description : "")}</textarea>
    <label class="tc-field-label">关联团队</label>
    ${tcTeamChecks("sf", r ? r.team_ids : [])}
    <label class="tc-field-label">${isEdit ? "替换文件（不选则保留原文件）" : "选择文件 *"}（≤50MB）</label>
    <input type="file" id="tcSFile" />
    ${r && r.file_name ? `<div class="hint">当前文件：${esc(r.file_name)}（${esc(r.file_size_text)}）</div>` : ""}`;
  tcOpenModal(isEdit ? "编辑文件资源" : "上传独立文件资源", body, "保存资源", async () => {
    const title = $("#tcSTitle").value.trim();
    if (!title) { toast("请填写资源名称"); return; }
    const fd = new FormData();
    fd.append("title", title);
    fd.append("description", $("#tcSDesc").value);
    fd.append("team_ids", JSON.stringify(tcGetTeams("sf")));
    if ($("#tcSFile").files.length) fd.append("file", $("#tcSFile").files[0]);
    if (!isEdit && !$("#tcSFile").files.length) { toast("请选择要上传的文件"); return; }
    const data = await apiForm(
      isEdit ? `/team-content/resources/${r.id}` : "/team-content/resources",
      { method: isEdit ? "PUT" : "POST", body: fd }
    );
    toast(data.message || (data.ok ? "已保存" : "保存失败"));
    if (data.ok) { tcCloseModal(); await tcLoadStandalone(); }
  });
}

async function tcDeleteStandalone(rid, title) {
  if (!confirm(`确定删除文件资源「${title}」吗？`)) return;
  const data = await api(`/team-content/resources/${rid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) await tcLoadStandalone();
}

// ================= 洛谷题库算法分类（B 类「入门与面试」） =================

function tcBankCatName() {
  if (!_bankTagId) return "全部题目";
  const tree = _bankOverview?.algorithm_tree || [];
  for (const r of tree) {
    if (r.id === _bankTagId) return r.name;
    const ch = (r.children || []).find(c => c.id === _bankTagId);
    if (ch) return ch.name;
  }
  for (const g of (_bankOverview?.tag_groups || [])) {
    const t = (g.tags || []).find(x => x.id === _bankTagId);
    if (t) return t.name;
  }
  return "标签 #" + _bankTagId;
}

async function tcBankLoadOverview() {
  const btype = $("#bankType").value;
  const qs = btype ? "?type=" + encodeURIComponent(btype) : "";
  const data = await api("/team-content/luogu-bank/overview" + qs);
  if (!data.ok) {
    $("#bankMeta").textContent = data.message || "题库分类加载失败";
    return;
  }
  _bankOverview = data;
  $("#bankSummary").textContent = `共 ${data.total} 道`;
  const meta = data.meta || {};
  const bc = data.bank_type_counts || {};
  const scope = btype === "P" ? "主题库（P）" : btype === "B" ? "入门与面试（B）" : "入门与面试（B）+ 主题库（P）";
  const ckpt = [];
  if (Number(meta.sync_page_B) > 0) ckpt.push(`B 第 ${meta.sync_page_B} 页`);
  if (Number(meta.sync_page_P) > 0) ckpt.push(`P 第 ${meta.sync_page_P} 页`);
  $("#bankMeta").textContent = (meta.last_sync_at
    ? `数据源：洛谷 ${scope} · 最近同步 ${String(meta.last_sync_at).replace("T", " ")}（主题库 P ${bc.P || meta.count_P || 0} 题 / 入门与面试 B ${bc.B || meta.count_B || 0} 题 / ${meta.tag_count || 0} 个官方标签）`
    : "尚未同步洛谷题库，点「同步洛谷题库」拉取全部题目与官方标签。")
    + (ckpt.length ? ` · ⏸ 上次中断于 ${ckpt.join("、")}，再点同步将从断点继续` : "");

  const dist = data.difficulty_distribution || {};
  $("#bankStats").innerHTML = (data.difficulties || []).map(d =>
    `<span class="bank-stat" title="${esc(d.name)}"><i style="background:${esc(d.color)}"></i>${esc(d.name)} <b>${dist[d.id] || 0}</b></span>`
  ).join("");

  const sel = $("#bankDifficulty");
  const old = sel.value;
  sel.innerHTML = `<option value="">全部难度</option>` + (data.difficulties || []).map(d =>
    `<option value="${d.id}">${esc(d.name)}（${dist[d.id] || 0}）</option>`
  ).join("");
  sel.value = old;

  tcBankRenderCats();
  await tcBankLoadProblems(1);
  tcBankLoadStudents();
}

function tcBankRenderCats() {
  const box = $("#bankCatList");
  let html = `<button class="bank-cat-all ${_bankTagId === null ? "active" : ""}" data-bank-tag="">📚 全部题目 <span>${_bankOverview?.total || 0}</span></button>`;
  if (_bankGroup === "algorithm") {
    for (const r of (_bankOverview?.algorithm_tree || [])) {
      const open = _bankOpenRoots.has(r.id);
      const active = _bankTagId === r.id;
      html += `<div class="bank-cat-group">
        <div class="bank-cat-row ${active ? "active" : ""}">
          <button class="bank-caret" type="button" data-bank-expand="${r.id}" title="展开/收起">${open ? "▾" : "▸"}</button>
          <button class="bank-cat-btn" type="button" data-bank-tag="${r.id}">${esc(r.name)}</button>
          <span class="bank-cat-count">${r.subtree_count ?? r.count}</span>
        </div>`;
      if (open) {
        for (const c of (r.children || [])) {
          html += `<div class="bank-cat-row child ${_bankTagId === c.id ? "active" : ""}">
            <span class="bank-caret blank"></span>
            <button class="bank-cat-btn" type="button" data-bank-tag="${c.id}">${esc(c.name)}</button>
            <span class="bank-cat-count">${c.count}</span>
          </div>`;
        }
      }
      html += `</div>`;
    }
  } else {
    const grp = (_bankOverview?.tag_groups || []).find(g => String(g.type) === String(_bankGroup));
    html += `<div class="bank-hint">洛谷官方${esc(grp?.name || "标签")}（按题数排序）</div>`;
    for (const t of (grp?.tags || [])) {
      html += `<div class="bank-cat-row ${_bankTagId === t.id ? "active" : ""}">
        <span class="bank-caret blank"></span>
        <button class="bank-cat-btn" type="button" data-bank-tag="${t.id}">${esc(t.name)}</button>
        <span class="bank-cat-count">${t.count}</span>
      </div>`;
    }
  }
  box.innerHTML = html;
  box.querySelectorAll("[data-bank-tag]").forEach(b => b.addEventListener("click", () => {
    _bankTagId = b.dataset.bankTag ? Number(b.dataset.bankTag) : null;
    tcBankRenderCats();
    tcBankLoadProblems(1);
  }));
  box.querySelectorAll("[data-bank-expand]").forEach(b => b.addEventListener("click", () => {
    const rid = Number(b.dataset.bankExpand);
    if (_bankOpenRoots.has(rid)) _bankOpenRoots.delete(rid);
    else _bankOpenRoots.add(rid);
    tcBankRenderCats();
  }));
}

function tcBankFilters() {
  return {
    type: $("#bankType").value,
    tag_id: _bankTagId,
    difficulty: $("#bankDifficulty").value,
    keyword: $("#bankKeyword").value.trim(),
    sort: $("#bankSort").value,
  };
}

async function tcBankLoadProblems(page = 1) {
  const f = tcBankFilters();
  const qs = new URLSearchParams({ page: String(page), per_page: "30", sort: f.sort });
  if (f.type) qs.set("type", f.type);
  if (f.tag_id) qs.set("tag_id", String(f.tag_id));
  if (f.difficulty) qs.set("difficulty", f.difficulty);
  if (f.keyword) qs.set("keyword", f.keyword);
  const data = await api("/team-content/luogu-bank/problems?" + qs.toString());
  if (!data.ok) {
    $("#bankProblemList").innerHTML = `<div class="hint" style="padding:16px">${esc(data.message || "加载失败")}</div>`;
    return;
  }
  $("#bankListHead").innerHTML = `<b>${esc(tcBankCatName())}</b> <span class="hint-inline">共 ${data.total} 道题 · 第 ${data.page}/${data.total_pages} 页</span>`;
  const box = $("#bankProblemList");
  if (!data.items.length) {
    box.innerHTML = `<div class="hint" style="padding:18px;text-align:center">该分类下没有符合条件的题目</div>`;
  } else {
    box.innerHTML = data.items.map(p => {
      const chips = (p.tags || []).slice(0, 8).map(t =>
        `<button type="button" class="bank-chip ${t.type === 2 ? "alg" : ""}" data-bank-pick="${t.id}" title="点击按此标签筛选">${esc(t.name)}</button>`
      ).join("");
      return `<div class="bank-problem-row">
        <a class="bank-pid" href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.pid)}</a>
        <span class="bank-title">${esc(p.title)}</span>
        <span class="bank-diff" style="background:${esc(p.difficulty_color)}">${esc(p.difficulty_name)}</span>
        <span class="bank-rate" title="提交 ${p.total_submit} / 通过 ${p.total_accepted}">AC ${p.ac_rate}%</span>
        <span class="bank-tags">${chips}</span>
      </div>`;
    }).join("");
    box.querySelectorAll("[data-bank-pick]").forEach(b => b.addEventListener("click", () => {
      _bankTagId = Number(b.dataset.bankPick);
      _bankGroup = "algorithm";
      $$("#bankSideTabs [data-bankgrp]").forEach(x => x.classList.toggle("active", x.dataset.bankgrp === "algorithm"));
      tcBankRenderCats();
      tcBankLoadProblems(1);
    }));
  }
  const pager = $("#bankPager");
  if (data.total_pages <= 1) {
    pager.innerHTML = "";
  } else {
    const go = p => tcBankLoadProblems(p);
    pager.innerHTML = `<button class="mini" data-bp="1" ${data.page === 1 ? "disabled" : ""}>首页</button>
      <button class="mini" data-bp="${data.page - 1}" ${data.page === 1 ? "disabled" : ""}>上一页</button>
      <span class="hint-inline">第 ${data.page} / ${data.total_pages} 页</span>
      <button class="mini" data-bp="${data.page + 1}" ${data.page === data.total_pages ? "disabled" : ""}>下一页</button>
      <button class="mini" data-bp="${data.total_pages}" ${data.page === data.total_pages ? "disabled" : ""}>末页</button>`;
    pager.querySelectorAll("button[data-bp]").forEach(b => b.addEventListener("click", () => go(Number(b.dataset.bp))));
  }
}

async function tcBankLoadStudents() {
  const list = await api("/students/all");
  _bankStudents = Array.isArray(list) ? list : [];
  const sel = $("#bankRecStudent");
  const old = sel.value;
  sel.innerHTML = `<option value="">选择学生（按洛谷 uid）</option>` + _bankStudents.map(s =>
    `<option value="${s.luogu_uid}">${esc(s.name || s.luogu_name)}（${esc(s.luogu_name)} · ${esc(s.class_name || "")}）</option>`
  ).join("");
  sel.value = old;
}

async function tcBankSync() {
  const btn = $("#bankSyncBtn");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "⏳ 同步中（约 1 分钟）…";
  try {
    const data = await api("/team-content/luogu-bank/sync", { method: "POST" });
    toast(data.ok ? `已同步 ${data.total} 道题（主题库 P ${data.per_type?.P || 0} / 入门与面试 B ${data.per_type?.B || 0}）、${data.tag_count} 个官方标签` : (data.message || "同步失败"));
    if (data.ok) await tcBankLoadOverview();
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function tcBankRecommend() {
  const qs = new URLSearchParams({ limit: "20" });
  const btype = $("#bankType").value;
  if (btype) qs.set("type", btype);
  const uid = $("#bankRecStudent").value;
  if (uid) qs.set("uid", uid);
  if (_bankTagId) qs.set("tag_ids", String(_bankTagId));
  const min = $("#bankRecMin").value, max = $("#bankRecMax").value;
  if (min !== "") qs.set("min_difficulty", min);
  if (max !== "") qs.set("max_difficulty", max);
  const data = await api("/team-content/luogu-bank/recommend?" + qs.toString());
  const box = $("#bankRecResult");
  box.classList.remove("hidden");
  if (!data.ok || !data.items.length) {
    box.innerHTML = `<div class="hint">${esc(data.message || "暂无符合条件的推荐题目")}<button type="button" class="mini" id="bankRecClose">收起</button></div>`;
  } else {
    box.innerHTML = `<div class="bank-rec-head">🎯 推荐题目（${data.items.length} 道${uid ? ` · 已排除做过的 ${data.solved_excluded} 道题` : ""} · 标签：${esc(tcBankCatName())}）
        <button type="button" class="mini" id="bankRecClose">收起</button></div>
      <div class="bank-rec-list">` + data.items.map(p =>
        `<div class="bank-rec-row"><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.pid)}</a>
          <span>${esc(p.title)}</span>
          <span class="bank-diff" style="background:${esc(p.difficulty_color)}">${esc(p.difficulty_name)}</span>
          <span class="hint-inline">${esc(p.reason)}</span></div>`
      ).join("") + `</div>`;
  }
  const close = $("#bankRecClose");
  if (close) close.addEventListener("click", () => box.classList.add("hidden"));
}

// ================= 事件绑定 =================

function tcBind(id, evt, fn) {
  const el = document.getElementById(id);
  if (el) el.addEventListener(evt, fn);
  else console.warn("team_content: 未找到元素 #" + id);
}

function bindTeamContent() {
  $$("[data-tctab]").forEach(b => b.addEventListener("click", () => tcSwitchTab(b.dataset.tctab)));
  $$("[data-tcsub]").forEach(b => b.addEventListener("click", () => tcSwitchSub(b.dataset.tcsub)));
  $$("[data-wstep]").forEach(b => b.addEventListener("click", () => tcWizStep(Number(b.dataset.wstep))));

  tcBind("wzResetNew", "click", () => tcWizReset());
  tcBind("toggleMdPaste", "click", () => $("#mdPasteBox").classList.toggle("hidden"));
  tcBind("mdParseOnly", "click", tcParseMdFill);
  tcBind("wzStep1Next", "click", tcWizStep1Next);
  tcBind("wzStep2Prev", "click", () => tcWizStep(1));
  tcBind("wzStep2Next", "click", tcWizStep2Next);
  tcBind("wzStep3Prev", "click", () => tcWizStep(2));
  tcBind("wzUploadTests", "click", tcWizUploadTests);
  tcBind("wzApplyFill", "click", tcWizApplyFill);
  tcBind("wzPushLuogu", "click", tcWizPushLuogu);
  tcBind("wzAddExample", "click", tcWizAddExample);
  tcBind("refreshTcProblems", "click", tcLoadProblems);

  tcBind("openCourseForm", "click", () => tcOpenCourseForm());
  tcBind("refreshCourses", "click", tcLoadCourses);
  tcBind("openStandaloneForm", "click", () => tcOpenStandaloneForm());
  tcBind("refreshStandalone", "click", tcLoadStandalone);

  $$("#bankSideTabs [data-bankgrp]").forEach(b => b.addEventListener("click", () => {
    _bankGroup = b.dataset.bankgrp;
    _bankTagId = null;
    $$("#bankSideTabs [data-bankgrp]").forEach(x => x.classList.toggle("active", x === b));
    tcBankRenderCats();
    tcBankLoadProblems(1);
  }));
  tcBind("bankSyncBtn", "click", tcBankSync);
  tcBind("bankRefreshBtn", "click", tcBankLoadOverview);
  tcBind("bankType", "change", tcBankLoadOverview);
  tcBind("bankSearchBtn", "click", () => tcBankLoadProblems(1));
  tcBind("bankResetBtn", "click", () => {
    _bankTagId = null;
    $("#bankKeyword").value = "";
    $("#bankDifficulty").value = "";
    $("#bankSort").value = "pid";
    tcBankRenderCats();
    tcBankLoadProblems(1);
  });
  tcBind("bankRecBtn", "click", tcBankRecommend);

  tcBind("tcModalClose", "click", tcCloseModal);
  tcBind("tcModalCancel", "click", tcCloseModal);
  tcBind("tcModal", "click", e => { if (e.target.id === "tcModal") tcCloseModal(); });
  tcBind("tcModalSubmit", "click", async () => {
    if (!_tcModalSubmit) return;
    const btn = $("#tcModalSubmit");
    btn.disabled = true;
    try { await _tcModalSubmit(); }
    finally { btn.disabled = false; }
  });

  tcWizFill(null);
}

// 本文件在 app.js 之后加载，必须在此自行完成绑定（app.js 执行时本文件尚未就绪）
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bindTeamContent);
} else {
  bindTeamContent();
}
