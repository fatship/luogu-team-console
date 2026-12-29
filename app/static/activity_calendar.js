// 兴趣组活动月历（课程表式）公共渲染器：教师 / 学生 / 家长三端共用。
// 依赖：无；通过 opts 回调把月份切换与活动点击交回各页面处理。

const ACT_CAL_WEEK = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function actCalPad(n) { return String(n).padStart(2, "0"); }

function actCalTodayBJ() {
  const d = new Date(Date.now() + 8 * 3600 * 1000);
  return `${d.getUTCFullYear()}-${actCalPad(d.getUTCMonth() + 1)}-${actCalPad(d.getUTCDate())}`;
}

function actCalMonthShift(month, delta) {
  const [y, m] = String(month).split("-").map(Number);
  const d = new Date(y, (m || 1) - 1 + delta, 1);
  return `${d.getFullYear()}-${actCalPad(d.getMonth() + 1)}`;
}

function actCalEsc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function actCalStatusClass(item) {
  const st = item.status || item.activity_status || "";
  if (st === "open" || st === "present") return "open";
  if (st === "closed") return "closed";
  return "draft";
}

/**
 * 渲染月历。
 * opts = {
 *   container: HTMLElement,
 *   items: [{activity_id|id, activity_date, start_time, title, status, status_label, ...}],
 *   month: 'YYYY-MM',
 *   selectedDate: 'YYYY-MM-DD',
 *   actions(item): [{label, action, cls?, title?}]  // 日历格子内的操作按钮
 *   footNote(item): string                          // 不可操作时的简短提示（如「已截止」）
 *   onMonthChange(month), onSelectDate(dayKey), onSelectActivity(item), onAction(item, action)
 * }
 */
function renderActivityMonthCalendar(opts) {
  const box = opts && opts.container;
  if (!box) return;
  const items = (opts.items || []).filter(x => x && /^\d{4}-\d{2}-\d{2}$/.test(x.activity_date || ""));
  const month = /^\d{4}-\d{2}$/.test(opts.month || "") ? opts.month : actCalTodayBJ().slice(0, 7);
  const today = actCalTodayBJ();
  const [year, mon] = month.split("-").map(Number);
  const first = new Date(year, mon - 1, 1);
  // 周一为一周起点（周日偏移 6）
  const lead = (first.getDay() + 6) % 7;
  const days = new Date(year, mon, 0).getDate();
  const byDay = {};
  for (const it of items) {
    if ((it.activity_date || "").slice(0, 7) !== month) continue;
    const key = it.activity_date;
    (byDay[key] || (byDay[key] = [])).push(it);
  }
  for (const key of Object.keys(byDay)) {
    byDay[key].sort((a, b) => String(a.start_time || "").localeCompare(String(b.start_time || "")));
  }
  const monthItems = Object.values(byDay).reduce((n, arr) => n + arr.length, 0);
  const cells = [];
  for (let i = 0; i < lead; i++) cells.push(`<div class="act-cal-cell blank"></div>`);
  for (let day = 1; day <= days; day++) {
    const key = `${month}-${actCalPad(day)}`;
    const dayItems = byDay[key] || [];
    const cls = [
      "act-cal-cell",
      key === today ? "today" : "",
      key === opts.selectedDate ? "selected" : "",
      dayItems.length ? "has-act" : "",
    ].filter(Boolean).join(" ");
    cells.push(`<div class="${cls}" data-cal-day="${key}">
      <div class="act-cal-day">${day}${key === today ? '<span class="act-cal-today-tag">今天</span>' : ""}</div>
      ${dayItems.map(it => {
        const id = actCalEsc(it.activity_id != null ? it.activity_id : it.id);
        const ops = typeof opts.actions === "function" ? (opts.actions(it) || []) : [];
        const note = !ops.length && typeof opts.footNote === "function" ? opts.footNote(it) : "";
        return `<div class="act-cal-item" data-cal-item="${id}">
          <button type="button" class="act-cal-chip ${actCalStatusClass(it)}"
            data-cal-activity="${id}"
            title="${actCalEsc(`${it.start_time || ""} ${it.title || "活动"}${it.status_label ? " · " + it.status_label : ""}`)}"
          >${actCalEsc(it.start_time || "")} ${actCalEsc(it.title || "活动")}</button>
          ${ops.length ? `<div class="act-cal-ops">${ops.map(op => `<button type="button"
              class="act-cal-op ${actCalEsc(op.cls || "")}" data-cal-op="${actCalEsc(op.action)}"
              data-cal-op-id="${id}" title="${actCalEsc(op.title || op.label)}">${actCalEsc(op.label)}</button>`).join("")}</div>` : ""}
          ${note ? `<div class="act-cal-note">${actCalEsc(note)}</div>` : ""}
        </div>`;
      }).join("")}
    </div>`);
  }
  box.innerHTML = `
    <div class="act-cal">
      <div class="act-cal-head">
        <button type="button" class="mini" data-cal-nav="prev">‹ 上月</button>
        <b>${year} 年 ${mon} 月</b>
        <button type="button" class="mini" data-cal-nav="next">下月 ›</button>
        <button type="button" class="mini" data-cal-nav="today">本月</button>
        <span class="hint-inline">本月 ${monthItems} 场活动</span>
      </div>
      <div class="act-cal-grid">
        ${ACT_CAL_WEEK.map(w => `<div class="act-cal-dow">${w}</div>`).join("")}
        ${cells.join("")}
      </div>
    </div>`;
  box.querySelectorAll("[data-cal-nav]").forEach(btn => btn.addEventListener("click", () => {
    const nav = btn.dataset.calNav;
    const next = nav === "today" ? actCalTodayBJ().slice(0, 7)
      : actCalMonthShift(month, nav === "prev" ? -1 : 1);
    if (opts.onMonthChange) opts.onMonthChange(next);
  }));
  box.querySelectorAll("[data-cal-day]").forEach(cell => cell.addEventListener("click", (e) => {
    if (e.target.closest("[data-cal-activity], [data-cal-op]")) return;
    if (opts.onSelectDate) opts.onSelectDate(cell.dataset.calDay);
  }));
  box.querySelectorAll("[data-cal-activity]").forEach(btn => btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const id = Number(btn.dataset.calActivity);
    const item = items.find(x => Number(x.activity_id != null ? x.activity_id : x.id) === id);
    if (item && opts.onSelectActivity) opts.onSelectActivity(item);
  }));
  box.querySelectorAll("[data-cal-op]").forEach(btn => btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const id = Number(btn.dataset.calOpId);
    const item = items.find(x => Number(x.activity_id != null ? x.activity_id : x.id) === id);
    if (item && opts.onAction) opts.onAction(item, btn.dataset.calOp);
  }));
}
