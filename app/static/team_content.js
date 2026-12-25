// 团队管理内容（v0.17.0）：管理员归属的拓展题库、测试数据与教学资源
// 依赖 app.js 提供的 $ / $$ / api / apiForm / esc / toast / _teamsCache

let _tcTab = "basic";
let _tcSub = "courses";
let _tcProblems = [];
let _tcCourses = [];
let _tcStandalone = [];
let _tcModalSubmit = null;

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

function tcRefreshMdTeams() {
  const box = $("#mdTeamChecks");
  if (box) box.innerHTML = tcTeamChecks("md", []);
}

async function tcLoadActive() {
  tcRefreshMdTeams();
  if (_tcTab === "problems") return tcLoadProblems();
  if (_tcTab === "resources") return _tcSub === "courses" ? tcLoadCourses() : tcLoadStandalone();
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

// ================= 拓展题库 =================

async function tcLoadProblems() {
  const data = await api("/team-content/problems");
  _tcProblems = data.items || [];
  $("#tcProblemSummary").textContent = `共 ${_tcProblems.length} 题`;
  const box = $("#tcProblemList");
  if (!_tcProblems.length) {
    box.innerHTML = `<div class="hint">暂无自建题目。可在上方粘贴完整题面 Markdown 一键导入，或点「模拟洛谷表单建题」。</div>`;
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
        <span>⏱ ${p.time_limit_ms}ms · 💾 ${p.memory_limit_mb}MB</span>
        <span>样例 ${(p.examples || []).length} 组 · 测试数据 ${p.testcase_count} 组</span>
        ${(p.tags || []).length ? `<span>标签：${p.tags.map(esc).join("、")}</span>` : ""}
        <span>团队：${tcTeamNames(p.team_ids)}</span>
      </div>
      ${p.push_error ? `<div class="hint" style="color:#b91c1c">洛谷推送失败：${esc(p.push_error)}</div>` : ""}
      <div class="tc-item-actions">
        <button class="mini primary" onclick="tcEditProblem(${p.id})">编辑</button>
        <button class="mini" onclick="tcOpenTestdata(${p.id})">测试数据（${p.testcase_count}）</button>
        <button class="mini" onclick="tcPushProblem(${p.id}, this)">${p.luogu_pid ? "重新推送洛谷" : "推送洛谷"}</button>
        <button class="mini danger" onclick="tcDeleteProblem(${p.id}, '${esc(p.title)}')">删除</button>
      </div>
    </div>`;
  }).join("");
}

async function tcImportMarkdown() {
  const markdown = $("#mdProblemText").value.trim();
  if (!markdown) { toast("请先粘贴完整题目的 Markdown 代码"); return; }
  const btn = $("#importMdProblem");
  btn.disabled = true; btn.textContent = "解析导入中…";
  const data = await api("/team-content/problems/import-markdown", {
    method: "POST",
    body: JSON.stringify({
      markdown,
      title: $("#mdTitleOverride").value.trim(),
      team_ids: tcGetTeams("md"),
      auto_push: $("#mdAutoPush").checked,
    }),
  });
  btn.disabled = false; btn.textContent = "解析并导入题库";
  const box = $("#mdImportResult");
  box.classList.remove("hidden", "fail");
  box.textContent = data.push_message || data.message || (data.ok ? "导入成功" : "导入失败");
  if (!data.ok) { box.classList.add("fail"); toast(data.message || "导入失败"); return; }
  toast(data.push_message || "已导入题库");
  $("#mdProblemText").value = "";
  $("#mdTitleOverride").value = "";
  await tcLoadProblems();
}

function tcExampleRowsHtml(examples) {
  const list = examples && examples.length ? examples : [{ input: "", output: "" }];
  return `<div id="tcExamples">` + list.map(ex => `
    <div class="tc-example-row">
      <textarea placeholder="样例输入">${esc(ex.input || "")}</textarea>
      <textarea placeholder="样例输出">${esc(ex.output || "")}</textarea>
      <button type="button" class="mini danger" onclick="this.parentElement.remove()">删除</button>
    </div>`).join("") + `</div>
    <button type="button" class="mini" id="tcAddExample">+ 添加样例</button>`;
}

function tcCollectExamples() {
  return $$("#tcExamples .tc-example-row").map(row => ({
    input: row.children[0].value,
    output: row.children[1].value,
  })).filter(ex => ex.input.trim() || ex.output.trim());
}

function tcOpenProblemForm(p = null) {
  const isEdit = !!p;
  const diffOpts = TC_DIFF.map((name, i) =>
    i === 0 ? "" : `<option value="${i}" ${p && p.difficulty === i ? "selected" : ""}>${name}</option>`
  ).join("");
  const body = `
    <label class="tc-field-label">题目标题 *</label>
    <input id="tcFTitle" value="${esc(p ? p.title : "")}" placeholder="如：A+B 问题" />
    <div class="row">
      <div style="flex:1"><label class="tc-field-label">难度</label>
        <select id="tcFDiff">${diffOpts}</select></div>
      <div style="flex:2"><label class="tc-field-label">标签（逗号分隔）</label>
        <input id="tcFTags" value="${esc(p ? (p.tags || []).join(", ") : "")}" placeholder="顺序结构, 循环结构" /></div>
      <div style="flex:1"><label class="tc-field-label">时限 (ms)</label>
        <input id="tcFTime" type="number" value="${p ? p.time_limit_ms : 1000}" /></div>
      <div style="flex:1"><label class="tc-field-label">内存 (MB)</label>
        <input id="tcFMem" type="number" value="${p ? p.memory_limit_mb : 256}" /></div>
    </div>
    <label class="tc-field-label">题目背景</label>
    <textarea id="tcFBackground" rows="2">${esc(p ? p.background : "")}</textarea>
    <label class="tc-field-label">题目描述</label>
    <textarea id="tcFDescription" rows="5">${esc(p ? p.description : "")}</textarea>
    <div class="row">
      <div style="flex:1"><label class="tc-field-label">输入格式</label>
        <textarea id="tcFInput" rows="3">${esc(p ? p.input_format : "")}</textarea></div>
      <div style="flex:1"><label class="tc-field-label">输出格式</label>
        <textarea id="tcFOutput" rows="3">${esc(p ? p.output_format : "")}</textarea></div>
    </div>
    <label class="tc-field-label">样例（输入 / 输出成对填写）</label>
    ${tcExampleRowsHtml(p ? p.examples : [])}
    <label class="tc-field-label">提示</label>
    <textarea id="tcFHint" rows="3">${esc(p ? p.hint : "")}</textarea>
    <label class="tc-field-label">添加到对应团队的团队题库</label>
    ${tcTeamChecks("pf", p ? p.team_ids : [])}
    ${isEdit ? "" : `<label class="tc-check"><input type="checkbox" id="tcFAutoPush" /> 保存后自动推送到洛谷题库</label>`}
  `;
  tcOpenModal(isEdit ? `编辑题目 · #${p.id}` : "模拟洛谷表单建题", body, "保存题目", () => tcSubmitProblemForm(p ? p.id : null));
  $("#tcAddExample").addEventListener("click", () => {
    $("#tcExamples").insertAdjacentHTML("beforeend", `
      <div class="tc-example-row">
        <textarea placeholder="样例输入"></textarea>
        <textarea placeholder="样例输出"></textarea>
        <button type="button" class="mini danger" onclick="this.parentElement.remove()">删除</button>
      </div>`);
  });
}

async function tcSubmitProblemForm(pid) {
  const body = {
    title: $("#tcFTitle").value.trim(),
    difficulty: Number($("#tcFDiff").value) || 1,
    tags: $("#tcFTags").value.split(/[,，\s]+/).map(s => s.trim()).filter(Boolean),
    time_limit_ms: Number($("#tcFTime").value) || 1000,
    memory_limit_mb: Number($("#tcFMem").value) || 256,
    background: $("#tcFBackground").value,
    description: $("#tcFDescription").value,
    input_format: $("#tcFInput").value,
    output_format: $("#tcFOutput").value,
    examples: tcCollectExamples(),
    hint: $("#tcFHint").value,
    team_ids: tcGetTeams("pf"),
    auto_push: !!$("#tcFAutoPush") && $("#tcFAutoPush").checked,
  };
  if (!body.title) { toast("请填写题目标题"); return; }
  const data = pid
    ? await api(`/team-content/problems/${pid}`, { method: "PUT", body: JSON.stringify(body) })
    : await api("/team-content/problems", { method: "POST", body: JSON.stringify(body) });
  toast(data.message || (data.ok ? "已保存" : "保存失败"));
  if (data.ok) { tcCloseModal(); await tcLoadProblems(); }
}

async function tcEditProblem(pid) {
  const p = _tcProblems.find(x => x.id === pid) || (await api("/team-content/problems")).items.find(x => x.id === pid);
  if (p) tcOpenProblemForm(p);
}

async function tcPushProblem(pid, btn) {
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "推送中…";
  const data = await api(`/team-content/problems/${pid}/push-luogu`, { method: "POST" });
  btn.disabled = false; btn.textContent = old;
  toast(data.message || (data.ok ? "推送成功" : "推送失败"));
  await tcLoadProblems();
}

async function tcDeleteProblem(pid, title) {
  if (!confirm(`确定删除题目「${title}」吗？本系统保存的题面与测试数据将一并删除（不影响已推送到洛谷的题目）。`)) return;
  const data = await api(`/team-content/problems/${pid}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) await tcLoadProblems();
}

// ================= 题目测试数据 =================

function tcCasesHtml(pid, items) {
  if (!items.length) return `<div class="hint">暂无测试数据，请在上方选择成对的 .in / .out 文件上传。</div>`;
  return items.map(c => `<div class="tc-item">
    <div class="tc-item-head">
      <span class="name">测试点 #${c.case_index}</span><span class="spacer"></span>
      <button type="button" class="mini danger" onclick="tcDeleteTestdata(${pid}, ${c.id})">删除</button>
    </div>
    <div class="tc-item-meta">
      ${c.input_name ? `<a href="/api/team-content/problems/${pid}/testdata/${c.id}/input" download>⬇ ${esc(c.input_name)}（${c.input_size} B）</a>` : `<span>无输入文件</span>`}
      ${c.output_name ? `<a href="/api/team-content/problems/${pid}/testdata/${c.id}/output" download>⬇ ${esc(c.output_name)}（${c.output_size} B）</a>` : `<span>无输出文件</span>`}
    </div>
  </div>`).join("");
}

async function tcOpenTestdata(pid) {
  const p = _tcProblems.find(x => x.id === pid);
  const data = await api(`/team-content/problems/${pid}/testdata`);
  const items = data.items || [];
  const body = `
    <div class="hint">同名 <code>.in</code> / <code>.out</code> 文件自动配为一组；单文件 ≤5MB。测试数据仅存在本系统，可按测试点下载备份。</div>
    <input type="file" id="tcTestFiles" multiple accept=".in,.out,.txt" />
    <div class="tc-list">${tcCasesHtml(pid, items)}</div>`;
  tcOpenModal(`测试数据 · ${p ? p.title : ("#" + pid)}`, body, "上传测试数据", async () => {
    const files = $("#tcTestFiles").files;
    if (!files.length) { toast("请选择测试数据文件"); return; }
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    const res = await apiForm(`/team-content/problems/${pid}/testdata`, { method: "POST", body: fd });
    toast(res.message || (res.ok ? "上传成功" : "上传失败"));
    if (res.ok) { tcCloseModal(); await tcLoadProblems(); }
  });
}

async function tcDeleteTestdata(pid, caseId) {
  if (!confirm("确定删除该测试点吗？")) return;
  const data = await api(`/team-content/problems/${pid}/testdata/${caseId}`, { method: "DELETE" });
  toast(data.message || (data.ok ? "已删除" : "删除失败"));
  if (data.ok) {
    const fresh = await api(`/team-content/problems/${pid}/testdata`);
    $("#tcModalBody .tc-list").innerHTML = tcCasesHtml(pid, fresh.items || []);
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

// ================= 事件绑定 =================

function tcBind(id, evt, fn) {
  const el = document.getElementById(id);
  if (el) el.addEventListener(evt, fn);
  else console.warn("team_content: 未找到元素 #" + id);
}

function bindTeamContent() {
  $$("[data-tctab]").forEach(b => b.addEventListener("click", () => tcSwitchTab(b.dataset.tctab)));
  $$("[data-tcsub]").forEach(b => b.addEventListener("click", () => tcSwitchSub(b.dataset.tcsub)));
  tcBind("importMdProblem", "click", tcImportMarkdown);
  tcBind("openProblemForm", "click", () => tcOpenProblemForm());
  tcBind("refreshTcProblems", "click", tcLoadProblems);

  tcBind("openCourseForm", "click", () => tcOpenCourseForm());
  tcBind("refreshCourses", "click", tcLoadCourses);
  tcBind("openStandaloneForm", "click", () => tcOpenStandaloneForm());
  tcBind("refreshStandalone", "click", tcLoadStandalone);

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
}

// 本文件在 app.js 之后加载，必须在此自行完成绑定（app.js 执行时本文件尚未就绪）
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bindTeamContent);
} else {
  bindTeamContent();
}
