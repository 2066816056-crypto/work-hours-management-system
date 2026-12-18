const state = {
  view: "home",
  latestDate: "",
  projectOptions: [],
  selectedProject: "",
  selectedPerson: "",
  employeeRows: [],
  employeeSort: { field: "person_name", direction: "asc" },
  employeeAttendance: null,
  editingEmployeeOriginalName: "",
  summary: null,
  importPreview: null,
  lastImportResult: null,
  projectMetric: "standard",
  personMetric: "actual",
  performanceFixedProjects: [],
  homeInvestView: "project",
  homePeriodView: "",
  homeTodoShowAll: false,
  homeProjectPeople: null,
  missingActionRow: null,
  specialContext: null,
  dailyReviewRows: [],
  dailyReviewAllRows: [],
  dailyReviewWorkTypes: [],
  dailyReviewShowAll: false,
  auth: { authenticated: false, username: "", role: "admin", readonly: false },
};

const columns = {
  project: [
    ["report_date", "日期"],
    ["project_name", "项目"],
    ["people_count", "投入人数", "num"],
    ["total_hours", "总工时", "num"],
    ["people_hours", "人员工时明细", "long-text"],
  ],
  personProjects: [
    ["person_name", "人员"],
    ["project_name", "项目"],
    ["day_count", "投入天数", "num"],
    ["total_hours", "总工时", "num"],
    ["date_hours", "日期工时明细", "long-text"],
  ],
  person: [
    ["report_date", "日期"],
    ["person_name", "人员"],
    ["project_name", "项目"],
    ["total_hours", "投入工时", "num"],
  ],
  dailyAnalysis: [
    ["report_date", "日期"],
    ["project_name", "项目"],
    ["person_name", "人员"],
    ["work_type", "工作类型"],
    ["status", "状态"],
    ["progress", "进度"],
    ["management_summary", "今日真实进展", "long-text"],
    ["risk_text", "P级风险/业务链路", "long-text"],
    ["followup_questions", "未闭环/缺失信息", "long-text"],
    ["next_action", "明日优先事项", "long-text"],
    ["customer_action", "PM协调事项", "long-text"],
    ["analysis_source", "分析来源"],
    ["analysis_model", "AI模型"],
  ],
  imports: [
    ["id", "批次", "num"],
    ["filename", "文件"],
    ["imported_at", "导入时间"],
    ["inserted_count", "新增", "num"],
    ["updated_count", "更新", "num"],
    ["skipped_count", "跳过", "num"],
    ["anomaly_count", "异常", "num"],
    ["action", "操作"],
  ],
  employees: [
    ["person_name", "姓名"],
    ["employee_status", "员工状态"],
    ["department", "部门"],
    ["position", "职位"],
    ["phone", "手机号"],
    ["office_location", "办公地点"],
    ["hire_date", "入职时间"],
    ["resignation_date", "离职日期"],
    ["birth_date", "出生日期"],
    ["needs_daily_report", "需填日报"],
    ["action", "操作"],
  ],
  aliases: [
    ["alias_name", "原始名称"],
    ["standard_name", "标准项目名称"],
    ["active", "启用"],
  ],
  anomalies: [
    ["id", "ID", "num"],
    ["created_at", "时间"],
    ["location", "位置"],
    ["source_row", "源行", "num"],
    ["issue", "问题"],
    ["target", "对象"],
  ],
};

const endpoints = {
  project: "/api/project-daily",
  projectTotal: "/api/project-total",
  personMatrix: "/api/person-project-matrix",
  personProjects: "/api/person-projects",
  person: "/api/person-daily",
  dailyAnalysis: "/api/daily-analysis",
  projectData: "",
  imports: "/api/batches",
  employees: "/api/employees",
  aliases: "/api/project-aliases",
  anomalies: "/api/anomalies",
};

const SIDEBAR_KEY = "daily-report-sidebar-collapsed";

function $(selector) {
  return document.querySelector(selector);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function toast(message, isError = false) {
  const target = $("#toast");
  if (!target) return;
  target.textContent = message;
  target.style.color = isError ? "#b91c1c" : "#475569";
}

function isReadonlyMode() {
  return Boolean(state.auth?.readonly || state.auth?.role === "viewer");
}

async function loadAuthSession() {
  const payload = await api("/api/session");
  state.auth = {
    authenticated: Boolean(payload?.authenticated),
    username: payload?.username || "",
    role: payload?.role || "viewer",
    readonly: Boolean(payload?.readonly || payload?.role === "viewer"),
  };
}

const readonlyWriteKeywords = [
  "导入", "上传", "预检", "确认导入", "取消导入", "保存", "确认", "删除", "新增",
  "修改", "调整", "补录", "修正", "处理", "重建", "停用", "启用", "重新分析",
  "标记", "按实际", "跳过", "修复",
];

const readonlyAllowedIds = new Set([
  "refreshBtn", "filterBtn", "todayBtn", "yesterdayBtn", "prevDayBtn", "nextDayBtn",
  "dailyReviewRefreshBtn", "dailyReviewFilterBtn", "sidebarToggle", "logoutBtn",
  "closeDrawerBtn", "closeProjectTotalDetail", "closePersonMatrixDetail",
]);

function isReadonlyWriteControl(control) {
  if (!control || readonlyAllowedIds.has(control.id)) return false;
  if (control.closest("[data-close-modal]")) return false;
  if (control.closest(".tab")) return false;
  if (control.matches("a") && String(control.getAttribute("href") || "").startsWith("/api/export")) return false;
  if (control.matches("[data-hour-metric], [data-home-invest-view], [data-home-period-view], [data-calendar-filter], [data-split-mode]")) return false;
  const text = String(control.textContent || control.value || control.getAttribute("title") || "").trim();
  if (control.matches("button[type='submit'], input[type='submit']")) return true;
  if (control.matches("input[type='file']")) return true;
  return readonlyWriteKeywords.some((keyword) => text.includes(keyword));
}

let applyingReadonlyMode = false;

function applyReadOnlyMode() {
  if (applyingReadonlyMode) return;
  applyingReadonlyMode = true;
  const readonly = isReadonlyMode();
  document.body.classList.toggle("readonly-mode", readonly);
  $("#readonlyBadge")?.classList.toggle("hidden", !readonly);
  document.querySelectorAll('[data-view="dailyImport"], [data-view="employees"], [data-view="projectData"], [data-view="systemSettings"]').forEach((node) => {
    node.classList.toggle("hidden", readonly);
  });
  document.querySelectorAll("#uploadPanel, #dailyImportPrecheckPanel, #peopleForm, #aiConfigForm, #calendarForm").forEach((node) => {
    node.classList.toggle("hidden", readonly);
  });
  document.querySelectorAll("button, a.button, input[type='submit'], input[type='file']").forEach((control) => {
    const blocked = readonly && isReadonlyWriteControl(control);
    control.toggleAttribute("data-readonly-blocked", blocked);
    control.classList.toggle("readonly-disabled", blocked);
    if (blocked) {
      control.setAttribute("aria-disabled", "true");
      control.setAttribute("title", "当前账号只有查看权限");
    } else if (control.getAttribute("title") === "当前账号只有查看权限") {
      control.removeAttribute("title");
      control.removeAttribute("aria-disabled");
    }
  });
  applyingReadonlyMode = false;
}

document.addEventListener("click", (event) => {
  if (!isReadonlyMode()) return;
  const blocked = event.target.closest("[data-readonly-blocked]");
  if (!blocked) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  toast("当前账号只有查看权限", true);
}, true);

const readonlyObserver = new MutationObserver(() => {
  if (isReadonlyMode()) applyReadOnlyMode();
});

function uniqueValues(rows, field) {
  return [...new Set(rows.map((row) => String(row[field] || "").trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b, "zh-CN"));
}

function distributeEvenlyClient(total, count) {
  if (!count) return [];
  const cents = Math.round(Number(total || 0) * 100);
  const base = Math.floor(cents / count);
  const remainder = cents % count;
  return Array.from({ length: count }, (_, index) => Math.round((base + (index < remainder ? 1 : 0)) / 100 * 100) / 100);
}

function setPageChrome() {
  const titles = {
    home: ["首页", "当天日报导入、填报和异常处理情况"],
    latest: ["日报处理", "当天填报、项目待分配和项目投入结果"],
    dailyImport: ["日报导入", "上传日报、补录工时、检查未填和项目待分配"],
    projectTotal: ["项目投入", "默认按标准工时查看项目投入，可切换真实工时和差异"],
    personMatrix: ["人员投入", "默认按真实工时查看人员项目投入，可切换标准工时和差异"],
    dailyAnalysis: ["日报分析", "基于日报内容提取项目进度、风险与追问问题"],
    employees: ["人员管理", "管理人员档案、日报填报规则与在职状态"],
    projectData: ["数据维护", "维护导入批次与项目别名"],
    systemSettings: ["系统设置", "维护工作日历、应填日报规则和基础配置"],
    anomalies: ["异常处理", "查看日报导入与工时清洗中的异常事项"],
  };
  const [title, subtitle] = titles[state.view] || ["工时项目看板", "按日报项目时间段统计"];
  $("#pageTitle").textContent = title;
  $("#dateRange").textContent = state.view === "latest" && state.summary?.start && state.summary?.end
    ? `数据范围：${state.summary.start} 至 ${state.summary.end}`
    : subtitle;
  $("#globalActions").classList.toggle("hidden", ["employees", "systemSettings"].includes(state.view));
  document.querySelectorAll(".home-title-action").forEach((node) => node.classList.toggle("hidden", state.view !== "home"));
  document.querySelector(".app-main")?.classList.toggle("wide-page", state.view === "employees");
  applyReadOnlyMode();
}

function applySidebarState() {
  const collapsed = localStorage.getItem(SIDEBAR_KEY) === "1";
  document.querySelector(".app-shell")?.classList.toggle("sidebar-collapsed", collapsed);
  const button = $("#sidebarToggle");
  if (button) {
    button.title = collapsed ? "展开菜单" : "折叠菜单";
    button.setAttribute("aria-label", collapsed ? "展开菜单" : "折叠菜单");
  }
}

function toggleSidebar() {
  const shell = document.querySelector(".app-shell");
  if (!shell) return;
  const collapsed = !shell.classList.contains("sidebar-collapsed");
  localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
  applySidebarState();
}

function monthStart(dateText) {
  if (!dateText || !/^\d{4}-\d{2}-\d{2}$/.test(dateText)) return "";
  return `${dateText.slice(0, 7)}-01`;
}

function todayText() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

function normalizeDateText(value) {
  const text = String(value || "").trim().replaceAll("/", "-");
  const match = text.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
  if (!match) return "";
  return `${match[1]}-${match[2].padStart(2, "0")}-${match[3].padStart(2, "0")}`;
}

async function api(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  if (isReadonlyMode() && !["GET", "HEAD"].includes(method) && path !== "/api/logout") {
    throw new Error("当前账号只有查看权限");
  }
  const response = await fetch(path, options);
  if (!response.ok) {
    if (response.status === 401) {
      window.location.href = "/login";
      return null;
    }
    let message = response.statusText;
    try {
      const payload = await response.json();
      message = payload.error || message;
    } catch (_error) {
      // keep default status text
    }
    throw new Error(message);
  }
  return response.json();
}

function filterQuery() {
  const params = new URLSearchParams();
  const start = $("#startDate").value;
  const end = $("#endDate").value;
  const person = $("#personFilter").value.trim();
  const project = $("#projectFilter").value.trim();
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  if (person) params.set("person", person);
  if (project) params.set("project", project);
  if (state.view === "projectTotal") params.set("metric", state.projectMetric || "standard");
  if (state.view === "personMatrix") params.set("metric", state.personMetric || "actual");
  return params.toString();
}

async function loadSummary() {
  const payload = await api("/api/summary");
  const summary = payload.summary;
  state.summary = summary;
  state.latestDate = summary.latest_date || "";
  if (!$("#currentDate").value) $("#currentDate").value = todayText();
  if (state.latestDate && !$("#startDate").value && !$("#endDate").value) {
    $("#startDate").value = monthStart(state.latestDate);
    $("#endDate").value = state.latestDate;
  }
  setPageChrome();
}

async function loadProjectOptions() {
  const payload = await api("/api/project-options");
  state.projectOptions = (payload.rows || []).map((row) => row.project_name).filter(Boolean);
  $("#projectOptions").innerHTML = state.projectOptions
    .map((name) => `<option value="${escapeHtml(name)}"></option>`)
    .join("");
}

async function loadAiConfig() {
  const payload = await api("/api/ai/config");
  const config = payload.config || {};
  $("#aiEnabled").checked = Boolean(config.enabled);
  $("#aiBaseUrl").value = config.base_url || "";
  $("#aiModel").value = config.model || "";
  $("#aiMaxRows").value = config.max_rows || 60;
  $("#aiApiKey").placeholder = config.api_key_saved ? "已保存，留空则不修改" : "请输入 API Key";
}

async function loadDailyImportStatus() {
  const [splits, anomalies] = await Promise.all([
    api("/api/split-items"),
    api("/api/anomalies"),
  ]);
  renderDailyImportOverview(splits.rows || [], anomalies.rows || []);
  renderDailyImportSideDetail(splits.rows || [], anomalies.rows || []);
  renderSplitRows(splits.rows || [], "#dailyImportSplitRows", "暂无项目待分配记录");
  renderImportStatusAnomalies(anomalies.rows || []);
}

function renderDailyImportOverview(splits, anomalies) {
  const missing = anomalies.filter((row) => String(row.issue || "").includes("未提交日报")).length;
  const projectIssues = anomalies.filter((row) => String(row.issue || "").includes("项目")).length + splits.length;
  const importIssues = anomalies.filter((row) => String(row.location || "").includes("导入") || String(row.issue || "").includes("导入")).length;
  $("#dailyImportOverview").innerHTML = [
    renderHomeMetric("预检确认", "两步", "先预检，确认后写入正式数据", "ok"),
    renderHomeMetric("待处理记录", splits.length + anomalies.length, "导入后统一进入日报处理"),
    renderHomeMetric("未填日报", missing, "在日报处理页闭环", missing ? "warn" : "ok"),
    renderHomeMetric("项目/导入异常", projectIssues + importIssues, "项目匹配、时间和字段问题", projectIssues + importIssues ? "warn" : "ok"),
  ].join("");
}

function renderDailyImportSideDetail(splits, anomalies) {
  const affectedPeople = new Set();
  const issueDates = new Set();
  [...(splits || []), ...(anomalies || [])].forEach((row) => {
    if (row.person_name) affectedPeople.add(row.person_name);
    const parsed = parseAnomalyTarget(row.target);
    if (parsed.person) affectedPeople.add(parsed.person);
    if (row.report_date) issueDates.add(row.report_date);
    if (parsed.date) issueDates.add(parsed.date);
  });
  const latestIssues = (anomalies || []).slice(0, 5);
  $("#dailyImportSideDetail").innerHTML = `
    <div class="person-detail-summary">
      <span><small>项目待分配</small><strong>${escapeHtml(splits.length)}条</strong></span>
      <span><small>异常记录</small><strong>${escapeHtml(anomalies.length)}条</strong></span>
      <span><small>涉及人员</small><strong>${escapeHtml(affectedPeople.size)}人</strong></span>
      <span><small>涉及日期</small><strong>${escapeHtml(issueDates.size)}天</strong></span>
    </div>
    <div class="person-detail-section">
      <h3>最近导入异常</h3>
      ${latestIssues.length ? latestIssues.map((row) => `<div class="person-detail-row">
        <span>${escapeHtml(row.created_at || "-")}</span>
        <strong>${escapeHtml(row.issue || "-")}</strong>
        <b>${escapeHtml(row.target || "-")}</b>
      </div>`).join("") : `<div class="empty-panel">暂无导入异常</div>`}
    </div>
    <div class="person-detail-section">
      <h3>处理原则</h3>
      <div class="empty-panel">导入页只负责预检、确认导入和异常预览；补录、项目匹配、时间修正和确认分配统一到日报处理页完成。项目拆分会生成多条工时分配记录，不代表原始日报重复。</div>
    </div>
  `;
}

function parseAnomalyTarget(target) {
  const match = String(target || "").match(/^(\d{4}-\d{2}-\d{2})\s+(.+)$/);
  if (!match) return { date: "", person: String(target || "") };
  return { date: match[1], person: match[2] };
}

function suggestedManualHours(issue) {
  return 8;
}

function manualCandidateType(issue) {
  const text = String(issue || "");
  if (text.includes("未提交日报")) return "未填日报";
  return "";
}

function renderManualCandidates(rows) {
  const candidates = (rows || [])
    .map((row) => ({ ...row, type: manualCandidateType(row.issue), parsed: parseAnomalyTarget(row.target) }))
    .filter((row) => row.type && row.parsed.date && row.parsed.person);
  $("#manualCandidateRows").innerHTML = candidates.length
    ? candidates
        .map((row) => {
          const hours = suggestedManualHours(row.issue);
          return `<div class="manual-candidate">
            <div>
              <strong>${escapeHtml(row.parsed.person)}</strong>
              <span>${escapeHtml(row.parsed.date)} · ${escapeHtml(row.type)} · 建议 ${escapeHtml(hours)}h</span>
            </div>
            <button class="ghost small" type="button" data-manual-candidate="${escapeHtml(row.parsed.person)}" data-date="${escapeHtml(row.parsed.date)}" data-hours="${hours}">补录</button>
          </div>`;
        })
        .join("")
    : `<div class="manual-empty">暂无待补录人员</div>`;
  document.querySelectorAll("[data-manual-candidate]").forEach((button) => {
    button.addEventListener("click", () => fillManualForm(button.dataset.date, button.dataset.manualCandidate, button.dataset.hours));
  });
}

function renderLegacyLatest(payload) {
  const kpi = payload.kpi || {};
  const attendance = payload.attendance || {};
  state.employeeAttendance = attendance;
  const values = [kpi.hours || 0, kpi.people || 0, kpi.projects || 0, attendance.missing_count || 0];
  document.querySelectorAll(".kpi strong").forEach((node, index) => {
    node.textContent = values[index] ?? 0;
  });

  $("#latestPeopleRows").innerHTML = payload.people_rows?.length
    ? payload.people_rows
        .map(
          (row) => `<tr class="${row.status === "待拆分" ? "pending-row" : ""}">
            <td>${escapeHtml(row.person_name)}</td>
            <td>${escapeHtml(row.project_name)}</td>
            <td class="num">${escapeHtml(row.total_hours)}</td>
            <td>${row.status === "待拆分" ? '<span class="badge">待拆分</span>' : "正常"}</td>
          </tr>`,
        )
        .join("")
    : `<tr><td colspan="4">暂无数据</td></tr>`;

  $("#latestProjectRows").innerHTML = payload.project_rows?.length
    ? payload.project_rows
        .map(
          (row) => `<tr>
            <td>${escapeHtml(row.project_name)}</td>
            <td class="num">${escapeHtml(row.people_count)}</td>
            <td class="num">${escapeHtml(row.total_hours)}</td>
            <td class="long-text">${escapeHtml(row.people_hours)}</td>
          </tr>`,
        )
        .join("")
    : `<tr><td colspan="4">暂无正式项目数据</td></tr>`;

  renderSplitRows(payload.split_rows || []);
  renderAttendance(payload.date, attendance);
}

function renderAttendance(reportDate, attendance) {
  const expected = attendance.expected_count || 0;
  const actual = attendance.actual_count || 0;
  const leave = attendance.leave_count || 0;
  const missing = attendance.missing_count || 0;
  const pendingImport = attendance.pending_import_count || 0;
  $("#attendanceSummary").textContent = `应填 ${expected} / 已填 ${actual} / 请假 ${leave} / 未导入 ${pendingImport} / 未填 ${missing}`;

  const missingPeople = attendance.missing_people || [];
  $("#missingPeople").innerHTML = missingPeople.length
    ? missingPeople
        .map(
          (person) => `<div class="person-chip warn-chip">
            <span>${escapeHtml(person)}</span>
            <button class="small" data-fill-missing="${escapeHtml(person)}">补录工时</button>
            <button class="ghost small" data-mark-leave="${escapeHtml(person)}">请假</button>
          </div>`,
        )
        .join("")
    : `<span class="empty-text">暂无未填人员</span>`;

  const leavePeople = attendance.leave_people || [];
  $("#leavePeople").innerHTML = leavePeople.length
    ? leavePeople
        .map(
          (row) => `<button class="person-chip leave-chip" data-cancel-leave="${escapeHtml(row.person_name)}">
            <span>${escapeHtml(row.person_name)}</span><b>${escapeHtml(row.reason || "请假")}</b>
          </button>`,
        )
        .join("")
    : `<span class="empty-text">暂无请假记录</span>`;

  document.querySelectorAll("[data-mark-leave]").forEach((button) => {
    button.addEventListener("click", () => markLeave(reportDate, button.dataset.markLeave));
  });
  document.querySelectorAll("[data-fill-missing]").forEach((button) => {
    button.addEventListener("click", () => startManualFill(reportDate, button.dataset.fillMissing));
  });
  document.querySelectorAll("[data-cancel-leave]").forEach((button) => {
    button.addEventListener("click", () => cancelLeave(reportDate, button.dataset.cancelLeave));
  });
}

function startManualFill(reportDate, personName) {
  state.view = "dailyImport";
  document.querySelectorAll(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.view === "dailyImport"));
  fillManualForm(reportDate || $("#currentDate").value || state.latestDate || "", personName || "", $("#manualHours").value || 8);
  loadCurrentView().then(() => {
    $("#manualPanel").scrollIntoView({ behavior: "smooth", block: "center" });
    $("#manualProject").focus();
  });
}

function fillManualForm(reportDate, personName, hours = 8) {
  $("#manualDate").value = reportDate || "";
  $("#manualPerson").value = personName || "";
  $("#manualHours").value = hours || 8;
  $("#manualProject").focus();
}

async function markLeave(reportDate, personName) {
  if (!reportDate || !personName) return;
  openSpecialModal({ report_date: reportDate, work_date: reportDate, person_name: personName, exception_type: "full_day_leave" });
}

async function cancelLeave(reportDate, personName) {
  if (!reportDate || !personName) return;
  await api(`/api/leave?date=${encodeURIComponent(reportDate)}&person=${encodeURIComponent(personName)}`, {
    method: "DELETE",
  });
  toast(`已取消 ${personName} 的请假标记`);
  await Promise.all([loadSummary(), loadLatest()]);
}

function renderSplitRows(rows, targetSelector = "#splitRows", emptyText = "当前日期没有项目待分配记录") {
  $(targetSelector).innerHTML = rows.length
    ? rows
        .map((row) => {
          const parts = String(row.project_name || "").split("、").filter(Boolean);
          const defaultHours = distributeEvenlyClient(Number(row.hours || 0), parts.length);
          const inputs = parts
            .map(
              (part, index) => `<div class="split-input">
                <input data-split-project="${row.id}" list="projectOptions" value="${escapeHtml(part)}" />
                <input data-split-hours="${row.id}" type="number" min="0" step="0.01" value="${escapeHtml(defaultHours[index] || "")}" placeholder="工时" />
              </div>`,
            )
            .join("");
          return `<tr>
            <td>${escapeHtml(row.report_date)}</td>
            <td>${escapeHtml(row.person_name)}</td>
            <td>${escapeHtml(row.project_name)}</td>
            <td class="num">${escapeHtml(row.hours)}</td>
            <td>
              <div class="split-editor">${inputs}</div>
              <button class="small" data-save-split="${row.id}" data-original-hours="${row.hours}">保存拆分</button>
            </td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5">${escapeHtml(emptyText)}</td></tr>`;
  document.querySelectorAll("[data-save-split]").forEach((button) => {
    button.addEventListener("click", () => saveSplit(button.dataset.saveSplit));
  });
}

async function saveSplit(id) {
  const projects = [...document.querySelectorAll(`[data-split-project="${id}"]`)];
  const hours = [...document.querySelectorAll(`[data-split-hours="${id}"]`)];
  const splits = projects.map((input, index) => ({
    project_name: input.value.trim(),
    hours: Number(hours[index].value || 0),
  }));
  await api("/api/split-log", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, splits }),
  });
  toast("拆分已保存");
  await Promise.all([loadSummary(), loadCurrentView()]);
}

function renderTable(view, rows) {
  const head = columns[view];
  $("#tableHead").innerHTML = `<tr>${head.map(([, label]) => `<th>${label}</th>`).join("")}</tr>`;
  if (view === "employees") return renderEmployees(rows);
  if (view === "aliases") return renderAliases(rows);
  if (view === "imports") return renderImports(rows);
  $("#tableBody").innerHTML = rows.length
    ? rows
        .map(
          (row) => `<tr>${head
            .map(([key, , cls]) => `<td class="${cls || ""}">${escapeHtml(row[key])}</td>`)
            .join("")}</tr>`,
        )
        .join("")
    : `<tr><td colspan="${head.length}">暂无数据</td></tr>`;
}

function compactText(value, fallback = "-") {
  const text = String(value || "").trim();
  return text || fallback;
}

function splitAnalysisText(value) {
  return String(value || "")
    .split(/\n|；|;/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function renderDailyAnalysis(rows) {
  const projectMap = new Map();
  let riskCount = 0;
  let followupCount = 0;
  const sourceSet = new Set();
  rows.forEach((row) => {
    const project = row.project_name || "未识别项目";
    const current = projectMap.get(project) || { project_name: project, count: 0, people: new Set(), summaries: [], risks: [] };
    current.count += 1;
    if (row.person_name) current.people.add(row.person_name);
    if (row.management_summary) current.summaries.push(row.management_summary);
    if (row.risk_text) current.risks.push(row.risk_text);
    projectMap.set(project, current);
    if (row.risk_text) riskCount += splitAnalysisText(row.risk_text).length || 1;
    if (row.followup_questions) followupCount += splitAnalysisText(row.followup_questions).length || 1;
    if (row.analysis_source) sourceSet.add(row.analysis_source);
  });

  $("#analysisTotal").textContent = rows.length;
  $("#analysisProjectCount").textContent = projectMap.size;
  $("#analysisRiskCount").textContent = riskCount;
  $("#analysisFollowupCount").textContent = followupCount;
  $("#analysisSourceText").textContent = sourceSet.has("ai") || sourceSet.has("manual-web-ai")
    ? "含 AI 分析"
    : "规则分析";

  const projects = [...projectMap.values()].sort((a, b) => b.count - a.count);
  $("#analysisProjectCards").innerHTML = projects.length
    ? projects.slice(0, 12).map((project) => `<div class="analysis-card">
        <div><strong>${escapeHtml(project.project_name)}</strong><span>${project.count} 条日报 · ${project.people.size} 人</span></div>
        <p>${escapeHtml(compactText(project.summaries[0], "暂无摘要，建议补充日报内容"))}</p>
      </div>`).join("")
    : `<div class="empty-panel">当前筛选范围暂无可分析日报</div>`;

  const riskRows = rows.filter((row) => row.risk_text || row.followup_questions || row.customer_action || row.next_action);
  $("#analysisRiskList").innerHTML = riskRows.length
    ? riskRows.slice(0, 12).map((row) => `<div class="analysis-card risk">
        <div><strong>${escapeHtml(row.project_name || "-")}</strong><span>${escapeHtml(row.report_date || "-")} · ${escapeHtml(row.person_name || "-")}</span></div>
        <p>${escapeHtml(compactText(row.risk_text || row.followup_questions || row.next_action, "需要补充下一步和闭环信息"))}</p>
      </div>`).join("")
    : `<div class="empty-panel">当前筛选范围未识别到明显风险或追问项</div>`;

  $("#analysisRows").innerHTML = rows.length
    ? rows.slice(0, 100).map((row) => `<div class="analysis-row">
        <div class="analysis-row-meta">
          <strong>${escapeHtml(row.report_date || "-")} · ${escapeHtml(row.person_name || "-")}</strong>
          <span>${escapeHtml(row.project_name || "-")} / ${escapeHtml(row.work_type || "其他")} / ${escapeHtml(row.status || "未明确")}</span>
        </div>
        <p>${escapeHtml(compactText(row.management_summary, "日报内容较弱，未提取到明确进展"))}</p>
        <small>${escapeHtml(compactText(row.next_action || row.followup_questions, "建议补充明日计划、责任人和完成时间"))}</small>
      </div>`).join("")
    : `<div class="empty-panel">暂无分析明细</div>`;
}

function dailyReviewQuery() {
  const params = new URLSearchParams();
  const start = $("#reviewStartDate")?.value || $("#startDate")?.value || "";
  const end = $("#reviewEndDate")?.value || $("#endDate")?.value || "";
  const person = $("#reviewPersonFilter")?.value || "";
  const project = $("#reviewProjectFilter")?.value || "";
  const workType = $("#reviewTypeFilter")?.value || "";
  const status = $("#reviewStatusFilter")?.value || "needs";
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  if (person) params.set("person", person);
  if (project) params.set("project", project);
  if (workType) params.set("work_type", workType);
  if (status) params.set("status", status);
  return params.toString();
}

function initDailyReviewFilters() {
  if ($("#reviewStartDate") && !$("#reviewStartDate").value) $("#reviewStartDate").value = $("#startDate")?.value || "";
  if ($("#reviewEndDate") && !$("#reviewEndDate").value) $("#reviewEndDate").value = $("#endDate")?.value || "";
}

async function ensureDailyReviewFilterOptions() {
  const personSelect = $("#reviewPersonFilter");
  const projectSelect = $("#reviewProjectFilter");
  if (personSelect && personSelect.options.length <= 1) {
    const payload = await api("/api/employees");
    const current = personSelect.value || "";
    const names = uniqueValues(payload.rows || [], "person_name");
    personSelect.innerHTML = `<option value="">全部人员</option>` + names
      .map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`)
      .join("");
    personSelect.value = names.includes(current) ? current : "";
  }
  if (projectSelect && projectSelect.options.length <= 1) {
    if (!state.projectOptions.length) {
      await loadProjectOptions();
    }
    const current = projectSelect.value || "";
    projectSelect.innerHTML = `<option value="">全部项目</option>` + state.projectOptions
      .map((name) => `<option value="${escapeHtml(name)}">${escapeHtml(name)}</option>`)
      .join("");
    projectSelect.value = state.projectOptions.includes(current) ? current : "";
  }
}

function dailyReviewTypes() {
  return state.dailyReviewWorkTypes.length
    ? state.dailyReviewWorkTypes
    : ["需求确认", "功能开发", "问题排查修复", "测试联调验证", "数据报表处理", "配置部署运维", "设备电气调试", "文档会议支持", "其他", "无法判断"];
}

function reviewTypeOptions(selected = "", includeAll = false) {
  const first = includeAll ? `<option value="">全部分类</option>` : `<option value="">请选择</option>`;
  return [first]
    .concat(dailyReviewTypes().map((type) => `<option value="${escapeHtml(type)}"${type === selected ? " selected" : ""}>${escapeHtml(type)}</option>`))
    .join("");
}

function syncDailyReviewTypeFilter() {
  const select = $("#reviewTypeFilter");
  if (!select) return;
  const current = select.value || "";
  select.innerHTML = reviewTypeOptions(current, true);
}

function normalizeReviewType(type = "") {
  const aliases = {
    "需求沟通": "需求确认",
    "开发实现": "功能开发",
    "测试联调": "测试联调验证",
    "问题处理": "问题排查修复",
    "缺陷修复": "问题排查修复",
    "方案/文档": "文档会议支持",
    "文档资料": "文档会议支持",
    "上线部署": "配置部署运维",
    "项目管理/会议": "文档会议支持",
    "数据整理": "数据报表处理",
    "支持答疑": "文档会议支持",
    "设备调试": "设备电气调试",
    "其他事项": "其他",
    "低质量日报": "无法判断",
  };
  return aliases[type] || type;
}

function effectiveReviewType(row) {
  return normalizeReviewType(row.manual_work_type || row.ai_work_type || "");
}

function effectiveReviewScore(row) {
  return Number(row.manual_score || row.ai_score || 0);
}

function isDailyReviewLow(row) {
  const score = effectiveReviewScore(row);
  const selectedType = effectiveReviewType(row);
  return Boolean(Number(row.is_low_quality || 0) || (score > 0 && score < 60) || selectedType === "无法判断");
}

function cleanReviewUnderstanding(value) {
  return String(value || "")
    .trim()
    .replace(/^(AI理解[:：]\s*)/, "")
    .replace(/^(他|她|该员工|该人员|此人|这个人)(今天)?(主要)?(在|是)?/, "")
    .replace(/^主要在/, "")
    .trim();
}
function reviewContent(row) {
  const seen = new Set();
  return [row.work_summary, row.output_content, row.tomorrow_plan, row.raw_content]
    .map((item) => String(item || "").trim())
    .filter(Boolean)
    .filter((item) => {
      const key = item.replace(/\s+/g, "");
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .join("\n");
}

function reviewScoreLabel(score) {
  if (!score) return "未分析";
  if (score >= 70) return "可直接分析";
  if (score >= 45) return "需要补充";
  return "无法判断";
}

function reviewReason(row) {
  return row.manual_comment || row.ai_problems || row.ai_followup_question || "尚未生成打分理由，请先点击AI分析。";
}

function reviewAttentionText(row) {
  const tags = [];
  const score = effectiveReviewScore(row);
  const type = effectiveReviewType(row);
  if (row.review_status === "reviewed") tags.push("已确认");
  if (!score) tags.push("待人工确认");
  if (score > 0 && score < 60) tags.push("需要补充");
  if (type === "无法判断") tags.push("无法判断");
  if (Number(row.needs_followup || 0) || row.ai_followup_question) tags.push("需关注");
  return tags.length ? tags.join(" / ") : "待人工确认";
}

function attachDailyReviewRowEvents() {
  document.querySelectorAll("[data-review-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const id = button.dataset.reviewToggle;
      const detail = document.querySelector(`[data-review-detail="${id}"]`);
      if (!detail) return;
      const hidden = detail.classList.toggle("hidden");
      button.textContent = hidden ? "展开" : "收起";
    });
  });
  document.querySelectorAll("[data-review-save]").forEach((button) => {
    button.addEventListener("click", () => saveDailyReviewRow(button.dataset.reviewSave).catch((error) => toast(error.message, true)));
  });
  document.querySelector("[data-review-show-more]")?.addEventListener("click", () => {
    state.dailyReviewShowAll = true;
    $("#dailyReviewRows").innerHTML = renderDailyReviewTable(state.dailyReviewRows);
    attachDailyReviewRowEvents();
  });
  document.querySelectorAll("[data-review-group-toggle]").forEach((button) => {
    button.addEventListener("click", () => {
      const group = button.closest(".review-group");
      if (!group) return;
      const collapsed = group.classList.toggle("collapsed");
      button.textContent = collapsed ? "展开本类" : "收起本类";
    });
  });
}

function dailyReviewGroupOrder(type) {
  const order = ["需求确认", "功能开发", "问题排查修复", "测试联调验证", "数据报表处理", "配置部署运维", "设备电气调试", "文档会议支持", "其他", "无法判断", "未分析"];
  const idx = order.indexOf(type || "未分析");
  return idx === -1 ? order.length : idx;
}

function reviewNeedsConfirm(row) {
  const score = effectiveReviewScore(row);
  const type = effectiveReviewType(row);
  return !score || score < 60 || type === "无法判断" || Number(row.is_low_quality || 0) || Number(row.needs_followup || 0) || Boolean(row.ai_followup_question);
}

function renderDailyReviewTable(rows) {
  const sortedRows = [...rows].sort((a, b) => {
    const ap = reviewNeedsConfirm(a) ? 0 : 1;
    const bp = reviewNeedsConfirm(b) ? 0 : 1;
    if (ap !== bp) return ap - bp;
    return String(b.report_date || "").localeCompare(String(a.report_date || ""))
      || String(a.person_name || "").localeCompare(String(b.person_name || ""));
  });
  const initialLimit = 80;
  const visibleRows = state.dailyReviewShowAll ? sortedRows : sortedRows.slice(0, initialLimit);
  const hiddenCount = Math.max(sortedRows.length - visibleRows.length, 0);
  return `<table class="review-table review-flat-table">
    <thead>
      <tr>
        <th>日期</th>
        <th>人员</th>
        <th>项目</th>
        <th>原始日报内容</th>
        <th>AI分类</th>
        <th>AI分类理由</th>
        <th>可分析度</th>
        <th>状态</th>
        <th>操作</th>
      </tr>
    </thead>
    <tbody>
      ${visibleRows.map((row) => {
        const score = effectiveReviewScore(row);
        const selectedType = effectiveReviewType(row) || "其他";
        const isLow = isDailyReviewLow(row);
        const content = reviewContent(row);
        const preview = content.length > 74 ? `${content.slice(0, 74)}...` : content;
        const aiText = cleanReviewUnderstanding(row.ai_summary) || "系统已初步分类，可按实际情况修改";
        const reason = reviewReason(row);
        const reasonPreview = reason.length > 64 ? `${reason.slice(0, 64)}...` : reason;
        return `<tr class="${isLow ? "is-low" : ""}" data-review-entry="${row.entry_id}">
          <td>${escapeHtml(row.report_date || "-")}</td>
          <td><strong>${escapeHtml(row.person_name || "-")}</strong></td>
          <td>${escapeHtml(row.project_name || "-")}</td>
          <td><div class="review-content-preview" title="${escapeHtml(content)}">${escapeHtml(preview || "暂无日报内容")}</div></td>
          <td>
            <div class="review-correction inline" data-review-entry="${row.entry_id}">
              <select data-review-type>${reviewTypeOptions(selectedType)}</select>
              <input data-review-score type="hidden" value="${score || ""}" />
              <textarea data-review-comment class="hidden">${escapeHtml(row.manual_comment || "")}</textarea>
              <input data-review-low type="checkbox" class="hidden"${isLow ? " checked" : ""} />
              <input data-review-followup type="checkbox" class="hidden"${Number(row.needs_followup || 0) || row.ai_followup_question ? " checked" : ""} />
            </div>
          </td>
          <td><div class="review-reason-preview" title="${escapeHtml(reason)}">${escapeHtml(reasonPreview)}</div></td>
          <td><strong class="score-pill score-${reviewScoreLabel(score)}">${score ? `${score}分` : "待确认"}</strong></td>
          <td>${escapeHtml(reviewAttentionText(row))}</td>
          <td class="review-actions-cell">
            <button type="button" class="small-btn" data-review-save="${row.entry_id}">保存分类</button>
            <button type="button" class="ghost small-btn" data-review-toggle="${row.entry_id}">看原文</button>
          </td>
        </tr>
        <tr class="review-detail-row hidden" data-review-detail="${row.entry_id}">
          <td colspan="9">
            <div class="review-detail-panel compact-detail">
              <div>
                <h4>原始日报内容</h4>
                <p class="review-scroll-text">${escapeHtml(content || "暂无日报内容")}</p>
              </div>
              <div>
                <h4>AI解读</h4>
                <p>${escapeHtml(aiText)}</p>
                <h4>AI分类理由</h4>
                <p>${escapeHtml(reason)}</p>
              </div>
              <div>
                <h4>当前处理</h4>
                <p>分类可直接在列表中修改，保存后作为人工确认结果。</p>
              </div>
            </div>
          </td>
        </tr>`;
      }).join("")}
    </tbody>
  </table>
  ${hiddenCount ? `<div class="review-more-bar">还有 ${hiddenCount} 条已隐藏，页面默认只保留前 ${initialLimit} 条便于处理。<button type="button" class="ghost small-btn" data-review-show-more>展开全部</button></div>` : ""}`;
}
function renderDailyReview(payload) {
  const rows = payload.rows || [];
  const summary = payload.summary || {};
  state.dailyReviewRows = rows;
  state.dailyReviewAllRows = payload.all_rows || rows;
  state.dailyReviewShowAll = false;
  state.dailyReviewWorkTypes = payload.work_types || [];
  syncDailyReviewTypeFilter();
  $("#reviewPendingCount").textContent = summary.total || rows.length || 0;
  $("#reviewLowQualityCount").textContent = summary.low_quality || 0;
  $("#reviewFollowupCount").textContent = summary.unclear || 0;
  $("#reviewAvgScore").textContent = summary.avg_score || 0;

  const statusLabel = $("#reviewStatusFilter")?.selectedOptions?.[0]?.textContent || "当前筛选";
  $("#dailyReviewRows").innerHTML = rows.length
    ? renderDailyReviewTable(rows)
    : `<div class="empty-panel">${escapeHtml(statusLabel)}范围内暂无需要展示的日报</div>`;

  renderDailyReviewPreview(state.dailyReviewAllRows);
  renderDailyReviewStats(state.dailyReviewAllRows, summary.categories || null);
  attachDailyReviewRowEvents();
}

function renderDailyReviewPreview(rows) {
  const buckets = [
    ["可直接分析", rows.filter((row) => effectiveReviewScore(row) >= 70).length],
    ["需要补充", rows.filter((row) => effectiveReviewScore(row) > 0 && effectiveReviewScore(row) < 70).length],
    ["无法判断", rows.filter((row) => effectiveReviewType(row) === "无法判断").length],
    ["待人工确认", rows.filter((row) => row.review_status !== "reviewed").length],
  ];
  const maxBucket = Math.max(...buckets.map((item) => item[1]), 1);
  const scoredRows = rows.filter((row) => effectiveReviewScore(row) > 0);
  const avg = scoredRows.length
    ? Math.round(scoredRows.reduce((sum, row) => sum + effectiveReviewScore(row), 0) / scoredRows.length)
    : 0;
  $("#dailyReviewPreview").innerHTML = `
    <div>
      <strong>可读性分布</strong>
      <div class="quality-bars">
        ${buckets.map(([label, count]) => `<div class="review-stat-row">
          <span>${label}</span>
          <div><b style="width:${Math.max((count / maxBucket) * 100, count ? 4 : 0)}%"></b></div>
          <strong>${count}条</strong>
        </div>`).join("")}
      </div>
    </div>
    <div>
      <strong>评分说明</strong>
      <p>平均可读性：${avg || "未分析"}${avg ? "分" : ""}</p>
      <p>分数只评价日报是否容易被管理者看懂，不评价员工能力。</p>
      <p>展开明细可查看原文、AI解读和打分理由。</p>
    </div>`;
}

function renderDailyReviewStats(rows, categoryCounts = null) {
  const counts = new Map();
  if (categoryCounts) {
    Object.entries(categoryCounts).forEach(([type, count]) => counts.set(type || "未分析", Number(count || 0)));
  } else {
    rows.forEach((row) => {
      const type = effectiveReviewType(row) || "未分析";
      counts.set(type, (counts.get(type) || 0) + 1);
    });
  }
  const total = [...counts.values()].reduce((sum, count) => sum + count, 0) || rows.length || 1;
  const items = [...counts.entries()].sort((a, b) => b[1] - a[1]);
  $("#dailyReviewStats").innerHTML = items.length
    ? items.map(([type, count]) => {
        const pct = Math.round((count * 1000) / total) / 10;
        return `<div class="review-stat-row">
          <span>${escapeHtml(type)}</span>
          <div><b style="width:${Math.max(pct, 2)}%"></b></div>
          <strong>${count}条 · ${pct}%</strong>
        </div>`;
      }).join("")
    : `<div class="empty-panel">暂无分类统计</div>`;
}

async function loadDailyReview() {
  initDailyReviewFilters();
  await ensureDailyReviewFilterOptions();
  const query = dailyReviewQuery();
  const payload = await api(`/api/daily-review/items${query ? `?${query}` : ""}`);
  renderDailyReview(payload);
}

function collectDailyReviewEdits(onlyVisible = true) {
  const nodes = [...document.querySelectorAll(".review-correction")];
  return nodes.map((node) => ({
    entry_id: Number(node.dataset.reviewEntry || 0),
    manual_work_type: node.querySelector("[data-review-type]")?.value || "",
    manual_score: Number(node.querySelector("[data-review-score]")?.value || 0),
    manual_comment: node.querySelector("[data-review-comment]")?.value || "",
    is_low_quality: Boolean(node.querySelector("[data-review-low]")?.checked),
    needs_followup: Boolean(node.querySelector("[data-review-followup]")?.checked),
  })).filter((row) => row.entry_id && (!onlyVisible || row.manual_work_type || row.manual_score || row.manual_comment || row.is_low_quality || row.needs_followup));
}

function collectDailyReviewRow(entryId) {
  const node = document.querySelector(`.review-correction[data-review-entry="${entryId}"]`);
  if (!node) return null;
  const scoreValue = node.querySelector("[data-review-score]")?.value || "";
  return {
    entry_id: Number(entryId || 0),
    manual_work_type: node.querySelector("[data-review-type]")?.value || "",
    manual_score: scoreValue === "" ? "" : Number(scoreValue),
    manual_comment: node.querySelector("[data-review-comment]")?.value || "",
    is_low_quality: Boolean(node.querySelector("[data-review-low]")?.checked),
    needs_followup: Boolean(node.querySelector("[data-review-followup]")?.checked),
  };
}

async function saveDailyReviewRow(entryId) {
  const row = collectDailyReviewRow(entryId);
  if (!row || !row.entry_id) return;
  const result = await api("/api/daily-review/save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows: [row] }),
  });
  toast(`AI结果纠正已保存：${result.saved || 0} 条`);
  await loadDailyReview();
}

async function runDailyReviewAiSuggest() {
  const ids = (state.dailyReviewAllRows.length ? state.dailyReviewAllRows : state.dailyReviewRows).map((row) => row.entry_id).filter(Boolean);
  if (!ids.length) {
    toast("当前没有可分析日报");
    return;
  }
  const batchSize = 20;
  let processed = 0;
  let failedBatches = 0;
  for (let index = 0; index < ids.length; index += batchSize) {
    const batch = ids.slice(index, index + batchSize);
    toast(`正在 AI 分析 ${index + 1}-${Math.min(index + batch.length, ids.length)} / ${ids.length} 条日报...`);
    try {
      const result = await api("/api/daily-review/ai-suggest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ entry_ids: batch }),
      });
      processed += Number(result.processed || 0);
      if (result.errors?.length) failedBatches += 1;
    } catch (error) {
      failedBatches += 1;
      console.error(error);
    }
  }
  toast(`AI分析完成：${processed} / ${ids.length} 条${failedBatches ? "，部分使用规则兜底或失败" : ""}`);
  await loadDailyReview();
}

async function saveDailyReview() {
  const rows = collectDailyReviewEdits();
  if (!rows.length) {
    toast("没有需要保存的纠正内容");
    return;
  }
  const result = await api("/api/daily-review/save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows }),
  });
  toast(`AI结果纠正已保存：${result.saved || 0} 条`);
  await loadDailyReview();
}

function parsePeopleMix(value) {
  return String(value || "")
    .split("；")
    .filter(Boolean)
    .map((item) => {
      const [person_name, hours, percent] = item.split("|");
      return {
        person_name,
        hours: Number(hours || 0),
        percent: Number(percent || 0),
      };
    });
}

function renderMixBar(people) {
  const palette = ["#155e75", "#166534", "#92400e", "#6d28d9", "#0f766e", "#b91c1c", "#475569", "#2563eb"];
  const visible = people.filter((item) => item.percent > 0);
  if (!visible.length) return `<div class="mix-empty">暂无人员结构</div>`;
  return `<div class="mix-bar" title="${escapeHtml(visible.map((item) => `${item.person_name} ${item.hours}h ${item.percent}%`).join("；"))}">
    ${visible
      .map(
        (item, index) => `<span style="width:${Math.max(item.percent, 2)}%;background:${palette[index % palette.length]}"></span>`,
      )
      .join("")}
  </div>`;
}

function renderProjectTotalDetail(payload) {
  const total = (payload.people || []).reduce((sum, row) => sum + Number(row.total_hours || 0), 0);
  const totalAbs = (payload.people || []).reduce((sum, row) => sum + Math.abs(Number(row.total_hours || 0)), 0);
  const summary = payload.summary || {};
  const metric = payload.metric || state.projectMetric || "standard";
  const totalHoursValue = Number(summary.total_hours || total || 0);
  const activeDays = Number(summary.active_days || 0);
  $("#projectTotalDetail").classList.remove("hidden");
  document.querySelectorAll("[data-project-card]").forEach((button) => {
    button.classList.toggle("selected-row", button.dataset.projectCard === payload.project_name);
  });
  $("#projectDetailTitle").textContent = `项目详情：${payload.project_name}（${metricLabel(metric)}）`;
  $("#projectDetailSummary").innerHTML = [
    [metricHourLabel(metric), `${totalHoursValue.toFixed(1)}h`],
    ["统计口径", metricLabel(metric)],
    ["投入人数", `${summary.people_count || 0}人`],
    ["每日平均", `${Number(summary.daily_avg_hours || 0).toFixed(1)}h`],
    ["投入天数", `${activeDays}天`],
    ["人均投入", `${Number(summary.avg_hours_per_person || 0).toFixed(1)}h`],
    ["最近投入", summary.last_date || "-"],
  ].map(([label, value]) => `<span><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></span>`).join("");
  $("#projectPersonDetail").innerHTML = payload.people?.length
    ? payload.people
        .map((row) => {
          const totalHours = Number(row.total_hours || 0);
          const totalDays = Math.round((totalHours / 8) * 100) / 100;
          const percent = totalAbs ? Math.round((Math.abs(totalHours) * 1000) / totalAbs) / 10 : 0;
          return `<div class="person-invest-row">
            <div class="person-invest-main">
              <strong>${escapeHtml(row.person_name)}</strong>
              <span>${escapeHtml(row.position || row.group_name || "人员")}</span>
              <b>${escapeHtml(totalHours.toFixed(1))}h / ${escapeHtml(totalDays)}人天</b>
              <em>${escapeHtml(percent)}%</em>
            </div>
            <div class="person-invest-track"><span style="width:${Math.max(percent, 2)}%"></span></div>
            <div class="person-invest-dates">投入 ${escapeHtml(row.day_count)} 天，最近 ${escapeHtml(row.last_date || "-")}</div>
          </div>`;
        })
        .join("")
    : `<div class="empty-panel">暂无人员投入明细</div>`;
  $("#projectDailyDetail").innerHTML = payload.days?.length
    ? payload.days.slice(0, 12).map((row) => `<div class="person-detail-row">
        <span>${escapeHtml(row.report_date || "-")}</span>
        <strong>${Number(row.total_hours || 0).toFixed(1)}h</strong>
        <b>${escapeHtml(row.people_count || 0)}人</b>
      </div>`).join("")
    : `<div class="empty-panel">暂无每日投入</div>`;
  $("#projectDiaryDetail").innerHTML = payload.diaries?.length
    ? payload.diaries.slice(0, 50).map((row) => `<div class="person-diary-card">
        <div><strong>${escapeHtml(row.report_date || "-")}</strong><span>${escapeHtml(row.person_name || "-")} · ${Number(row.total_hours || 0).toFixed(1)}h</span></div>
        <p>${escapeHtml(row.summaries || "")}</p>
      </div>`).join("")
    : `<div class="empty-panel">暂无日报内容</div>`;
}

function parseProjectMix(value) {
  return String(value || "")
    .split("；")
    .filter(Boolean)
    .map((item) => {
      const [project_name, hours, percent] = item.split("|");
      return {
        project_name,
        hours: Number(hours || 0),
        percent: Number(percent || 0),
      };
    });
}

function heatLevel(hours, maxHours) {
  if (!hours || !maxHours) return 0;
  return Math.max(1, Math.min(5, Math.ceil((Number(hours) / Number(maxHours)) * 5)));
}

function metricLabel(metric) {
  if (metric === "standard") return "标准视角";
  if (metric === "diff") return "差异视角";
  return "真实视角";
}

function metricHourLabel(metric) {
  if (metric === "standard") return "标准工时";
  if (metric === "diff") return "标准-真实";
  return "真实工时";
}

function metricNote(metric) {
  if (metric === "standard") return "按最终应填工时随项目比例分摊";
  if (metric === "diff") return "标准工时减真实工时，正数表示标准更高";
  return "来自有效日报工时分配";
}

function metricTone(metric, value = 0) {
  if (metric === "standard") return "standard";
  if (metric === "diff") return Number(value || 0) < 0 ? "negative" : "diff";
  return "actual";
}

function signedHours(value) {
  const num = Number(value || 0);
  return `${num > 0 ? "+" : ""}${num.toFixed(1)}h`;
}
function personDays(hours) {
  return Number(hours || 0) / 8;
}

function hoursWithDays(hours, signed = false) {
  const num = Number(hours || 0);
  const prefix = signed && num > 0 ? "+" : "";
  return `${prefix}${num.toFixed(1)}h / ${prefix}${personDays(num).toFixed(1)}人天`;
}

function metricValueForRow(row, metric) {
  if (metric === "standard") return Number(row.standard_hours ?? row.total_hours ?? 0);
  if (metric === "diff") return Number(row.diff_hours ?? (Number(row.actual_hours || 0) - Number(row.standard_hours || 0)));
  return Number(row.actual_hours ?? row.total_hours ?? 0);
}

function signedClass(value) {
  return Number(value || 0) < 0 ? "negative" : "positive";
}

function renderDonutChart(items, centerText = "", centerSub = "") {
  const palette = ["#2563eb", "#0f766e", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#64748b"];
  const rows = (items || []).filter((item) => Number(item.value || 0) > 0);
  const total = rows.reduce((sum, item) => sum + Number(item.value || 0), 0);
  if (!total) return `<div class="empty-panel">暂无可视化数据</div>`;
  let cursor = 0;
  const stops = rows.map((item, index) => {
    const start = cursor;
    const end = cursor + (Number(item.value || 0) / total) * 100;
    cursor = end;
    return `${palette[index % palette.length]} ${start}% ${end}%`;
  }).join(",");
  return `<div class="viz-donut-wrap">
    <div class="viz-donut" style="background:conic-gradient(${stops})">
      <div><strong>${escapeHtml(centerText || total.toFixed(1))}</strong><span>${escapeHtml(centerSub)}</span></div>
    </div>
    <div class="viz-legend">
      ${rows.map((item, index) => {
        const pct = Math.round((Number(item.value || 0) * 1000) / total) / 10;
        return `<span><i style="background:${palette[index % palette.length]}"></i><b>${escapeHtml(item.label)}</b><em>${escapeHtml(Number(item.value || 0).toFixed(1))} · ${escapeHtml(pct.toFixed(1))}%</em></span>`;
      }).join("")}
    </div>
  </div>`;
}

function renderHorizontalBars(rows, options = {}) {
  const data = (rows || []).filter((row) => Math.abs(Number(row.value || 0)) > 0).slice(0, options.limit || 8);
  const max = Math.max(...data.map((row) => Math.abs(Number(row.value || 0))), 0);
  if (!data.length || !max) return `<div class="empty-panel">暂无排行数据</div>`;
  return data.map((row) => {
    const value = Number(row.value || 0);
    const width = Math.max(4, Math.round(Math.abs(value) * 100 / max));
    const sub = row.sub ? `<small>${escapeHtml(row.sub)}</small>` : "";
    return `<div class="viz-bar-row ${signedClass(value)}">
      <div class="viz-bar-label"><strong>${escapeHtml(row.label || "-")}</strong>${sub}</div>
      <div class="viz-bar-track"><span style="width:${width}%"></span></div>
      <b>${escapeHtml(options.signed ? signedHours(value) : `${value.toFixed(1)}h`)}</b>
    </div>`;
  }).join("");
}

function renderComparisonBars(rows, options = {}) {
  const data = (rows || []).slice(0, options.limit || 8);
  const max = Math.max(...data.flatMap((row) => [Number(row.actual || 0), Number(row.standard || 0), Math.abs(Number(row.diff || 0))]), 0);
  if (!data.length || !max) return `<div class="empty-panel">暂无对比数据</div>`;
  return data.map((row) => {
    const actual = Number(row.actual || 0);
    const standard = Number(row.standard || 0);
    const diff = Number(row.diff ?? (actual - standard));
    return `<div class="compare-row">
      <div class="compare-head"><strong>${escapeHtml(row.label || "-")}</strong><span class="${signedClass(diff)}">${escapeHtml(signedHours(diff))}</span></div>
      <div class="compare-bars">
        <span class="actual" style="width:${Math.max(3, Math.round(actual * 100 / max))}%"><em>真实 ${escapeHtml(actual.toFixed(1))}h</em></span>
        <span class="standard" style="width:${Math.max(3, Math.round(standard * 100 / max))}%"><em>标准 ${escapeHtml(standard.toFixed(1))}h</em></span>
      </div>
      ${row.sub ? `<small>${escapeHtml(row.sub)}</small>` : ""}
    </div>`;
  }).join("");
}

function renderPersonHourGroups(rows, metric) {
  const palette = ["#2563eb", "#0f766e", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#64748b", "#ea580c"];
  const buckets = new Map();
  (rows || []).forEach((row) => {
    const rawValue = metricValueForRow(row, metric);
    if (!Number.isFinite(rawValue) || Math.abs(rawValue) <= 0) return;
    const rounded = Math.round(rawValue * 10) / 10;
    const bucketHours = metric === "diff" ? rounded : Math.abs(rounded);
    const key = bucketHours.toFixed(1);
    const bucket = buckets.get(key) || { hours: bucketHours, people: [], total: 0 };
    bucket.people.push({ name: row.person_name || "-", projectCount: row.project_count || 0 });
    bucket.total += bucketHours;
    buckets.set(key, bucket);
  });
  const groups = [...buckets.values()].sort((left, right) => {
    if (right.people.length !== left.people.length) return right.people.length - left.people.length;
    if (Math.abs(right.total) !== Math.abs(left.total)) return Math.abs(right.total) - Math.abs(left.total);
    return Math.abs(right.hours) - Math.abs(left.hours);
  });
  if (!groups.length) return `<div class="empty-panel">暂无工时结构数据</div>`;
  const totalHours = groups.reduce((sum, group) => sum + Math.abs(group.total), 0);
  const totalPeople = groups.reduce((sum, group) => sum + group.people.length, 0);
  let cursor = 0;
  const stops = groups.map((group, index) => {
    const start = cursor;
    const end = cursor + (Math.abs(group.total) / totalHours) * 100;
    cursor = end;
    return `${palette[index % palette.length]} ${start}% ${end}%`;
  }).join(",");
  return `<div class="viz-donut-wrap person-hour-donut-wrap">
    <div class="viz-donut" style="background:conic-gradient(${stops})">
      <div><strong>${escapeHtml(totalHours.toFixed(1))}h</strong><span>${escapeHtml(metricHourLabel(metric))}</span></div>
    </div>
    <div class="viz-legend person-hour-legend">
      <div class="person-hour-summary">共 ${groups.length} 个工时档位，覆盖 ${totalPeople} 人</div>
      ${groups.map((group, index) => {
        const peopleNames = group.people.map((person) => person.name).join("、");
        const hoursLabel = metric === "diff" ? signedHours(group.hours) : `${group.hours.toFixed(1)}h`;
        const totalLabel = metric === "diff" ? signedHours(group.total) : `${Math.abs(group.total).toFixed(1)}h`;
        const pct = totalHours ? Math.round((Math.abs(group.total) * 1000) / totalHours) / 10 : 0;
        return `<span class="person-hour-legend-row ${signedClass(group.total)}" title="${escapeHtml(peopleNames)}">
          <i style="background:${palette[index % palette.length]}"></i>
          <b>${escapeHtml(hoursLabel)}：${group.people.length}人</b>
          <em>共${escapeHtml(totalLabel)} · ${escapeHtml(pct.toFixed(1))}%</em>
          <small>${escapeHtml(peopleNames)}</small>
        </span>`;
      }).join("")}
    </div>
  </div>`;
}
function renderMetricSwitch(metric, owner) {
  const options = [
    ["actual", "真实视角", "按员工日报真实填写工时"],
    ["standard", "标准分摊视角", "按应填工时比例分摊"],
    ["diff", "对比差异", "真实工时 - 标准分摊工时"],
  ];
  return `<div class="board-switch-card">
    <div>
      <span>当前口径</span>
      <strong>${escapeHtml(metricLabel(metric))}</strong>
      <small>${escapeHtml(metricNote(metric))}</small>
    </div>
    <div class="board-segment" role="group" aria-label="${escapeHtml(owner)}统计口径">
      ${options.map(([value, label, title]) => `<button class="${value === metric ? "active" : ""}" type="button" title="${escapeHtml(title)}" data-hour-metric="${escapeHtml(value)}">${escapeHtml(label)}</button>`).join("")}
    </div>
  </div>`;
}

function renderPersonHeatmap(payload, metric) {
  const matrixRows = payload.matrix || [];
  const people = (payload.people || []).map((row) => row.person_name);
  const projectTotals = new Map();
  matrixRows.forEach((row) => {
    projectTotals.set(row.project_name, (projectTotals.get(row.project_name) || 0) + Math.abs(Number(row.total_hours || 0)));
  });
  const projects = [...projectTotals.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([name]) => name);
  if (!people.length || !projects.length) return `<div class="empty-panel">暂无热力矩阵数据</div>`;
  const valueMap = new Map(matrixRows.map((row) => [`${row.person_name}|||${row.project_name}`, Number(row.total_hours || 0)]));
  const max = Math.max(...matrixRows.map((row) => Math.abs(Number(row.total_hours || 0))), 0);
  return `<table class="heat-table">
    <thead><tr><th class="sticky-person">人员</th>${projects.map((project) => `<th>${escapeHtml(project)}</th>`).join("")}</tr></thead>
    <tbody>
      ${people.map((person) => `<tr>
        <td class="sticky-person"><strong>${escapeHtml(person)}</strong></td>
        ${projects.map((project) => {
          const value = valueMap.get(`${person}|||${project}`) || 0;
          const level = heatLevel(Math.abs(value), max);
          return `<td class="heat-cell heat-${level} ${value < 0 ? "heat-negative" : ""}" title="${escapeHtml(person)} · ${escapeHtml(project)} · ${escapeHtml(metricHourLabel(metric))} ${escapeHtml(metric === "diff" ? signedHours(value) : `${value.toFixed(1)}h`)}">${value ? escapeHtml(metric === "diff" ? signedHours(value) : `${value.toFixed(1)}h`) : ""}</td>`;
        }).join("")}
      </tr>`).join("")}
    </tbody>
  </table>`;
}

function renderPersonMatrix(payload) {
  const people = (payload.people || []).filter((row) => Number(row.expected_hours || 0) > 0);
  const rankedPeople = [...people].sort((left, right) => Math.abs(metricValueForRow(right, payload.metric || state.personMetric || "actual")) - Math.abs(metricValueForRow(left, payload.metric || state.personMetric || "actual")));
  const dataStatus = payload.data_status || {};
  const metric = payload.metric || state.personMetric || "actual";
  state.personMetric = metric;
  $("#tableSection").classList.add("hidden");
  const personCount = people.length;
  const expectedTotal = people.reduce((sum, row) => sum + Number(row.expected_hours || 0), 0);
  const currentTotal = people.reduce((sum, row) => sum + Number(row.total_hours || 0), 0);
  const actualTotal = people.reduce((sum, row) => sum + Number(row.actual_hours ?? (metric === "actual" ? row.total_hours : 0)), 0);
  const standardTotal = people.reduce((sum, row) => sum + Number(row.standard_hours || 0), 0);
  const diffTotal = people.reduce((sum, row) => sum + Number(row.diff_hours ?? (Number(row.actual_hours || 0) - Number(row.standard_hours || 0))), 0);
  const completion = expectedTotal ? Math.round((actualTotal * 1000) / expectedTotal) / 10 : 0;
  const notice = $("#personDataNotice");
  if (notice) {
    const noImportedReports = Number(dataStatus.import_batches || 0) === 0 || Number(dataStatus.raw_reports || 0) === 0;
    notice.classList.toggle("hidden", !noImportedReports);
    notice.textContent = noImportedReports
      ? `当前数据库缺少导入批次或原始日报，仅按人员规则和工作日历显示应填工时；实际工时只统计到 ${Number(dataStatus.actual_hours || 0).toFixed(1)}h。请恢复或重新导入日报后再看完整完成率。`
      : "";
  }
  $("#personBoardMetrics").innerHTML = [
    renderMetricSwitch(metric, "人员投入"),
    renderHomeMetric("人员数量", personCount, "当前筛选范围"),
    renderHomeMetric("应填总工时", `${expectedTotal.toFixed(1)}h`, "按工作日历计算"),
    renderHomeMetric(metricHourLabel(metric), hoursWithDays(currentTotal, metric === "diff"), metricNote(metric), "ok"),
    renderHomeMetric("真实 / 标准分摊 / 差异", `${actualTotal.toFixed(1)}h / ${standardTotal.toFixed(1)}h / ${signedHours(diffTotal)}`, `差异=真实-标准分摊，真实完成率 ${completion.toFixed(1)}%`, "ok"),
  ].join("");
  $("#personBoardMetrics").querySelectorAll("[data-hour-metric]").forEach((button) => {
    button.classList.toggle("active", button.dataset.hourMetric === metric);
    button.onclick = async () => {
      state.personMetric = button.dataset.hourMetric || "actual";
      await loadCurrentView();
    };
  });
  $("#personRankBars").innerHTML = renderHorizontalBars(rankedPeople.map((row) => ({
    label: row.person_name,
    value: metricValueForRow(row, metric),
    sub: `应填 ${Number(row.expected_hours || 0).toFixed(1)}h · 项目 ${row.project_count || 0}个`,
  })), { limit: rankedPeople.length || 1, signed: metric === "diff" });
  if (metric === "diff") {
    $("#personRankBars").innerHTML = renderComparisonBars(rankedPeople.map((row) => ({
      label: row.person_name,
      actual: Number(row.actual_hours || 0),
      standard: Number(row.standard_hours || 0),
      diff: Number(row.diff_hours || 0),
      sub: `应填 ${Number(row.expected_hours || 0).toFixed(1)}h · 项目 ${row.project_count || 0}个`,
    })), { limit: rankedPeople.length || 1, signed: true });
  }
  $("#personWorkDonut").innerHTML = renderPersonHourGroups(rankedPeople, metric);
  $("#personMatrixWrap").innerHTML = renderPersonHeatmap({ ...payload, people }, metric);

  $("#personCards").innerHTML = people.length
    ? people
        .map((person) => {
          const projectsMix = parseProjectMix(person.project_mix);
          const expectedHours = Number(person.expected_hours || 0);
          const totalHours = Number(person.total_hours || 0);
          const actualHours = Number(person.actual_hours ?? (metric === "actual" ? totalHours : 0));
          const standardHours = Number(person.standard_hours || 0);
          const diffHours = Number(person.diff_hours ?? (actualHours - standardHours));
          const missingHours = Number(person.missing_hours || 0);
          const anomalyDays = Number(person.anomaly_days || 0);
          const completionRate = Number(person.completion_rate || 0);
          const chips = projectsMix
            .slice(0, 4)
            .map((item) => `<span>${escapeHtml(item.project_name)} ${escapeHtml(item.percent)}%</span>`)
            .join("");
          return `<tr>
            <td><strong>${escapeHtml(person.person_name)}</strong><div class="muted">${escapeHtml(person.position || "-")} · ${escapeHtml(person.group_name || "未分组")}</div></td>
            <td class="num">${escapeHtml(expectedHours.toFixed(1))}h</td>
            <td class="num board-current-value ${metricTone(metric, totalHours)}"><strong>${escapeHtml(metric === "diff" ? signedHours(totalHours) : `${totalHours.toFixed(1)}h`)}</strong><div class="muted">${escapeHtml(metricHourLabel(metric))} · ${escapeHtml(personDays(totalHours).toFixed(1))}人天</div></td>
            <td>
              <div class="hour-stack">
                <span><small>真实</small><b>${escapeHtml(actualHours.toFixed(1))}h</b></span>
                <span><small>标准</small><b>${escapeHtml(standardHours.toFixed(1))}h</b></span>
                <span class="${diffHours < 0 ? "danger-text" : "ok-text"}"><small>差异</small><b>${escapeHtml(signedHours(diffHours))}</b></span>
              </div>
            </td>
            <td>
              <div class="completion-cell">
                <strong>${escapeHtml(completionRate.toFixed(1))}%</strong>
                <div class="completion-mini"><span style="width:${Math.max(0, Math.min(completionRate, 100))}%"></span></div>
                <small class="${missingHours > 0 ? "danger-text" : "ok-text"}">缺口 ${escapeHtml(missingHours.toFixed(1))}h · 异常 ${escapeHtml(anomalyDays)}天</small>
              </div>
            </td>
            <td class="num">${escapeHtml(person.project_count || 0)}</td>
            <td>
              ${renderProjectMixBar(projectsMix)}
              <div class="project-total-chips">${chips || "<span>暂无</span>"}</div>
            </td>
            <td><button class="ghost small" type="button" data-person-matrix="${escapeHtml(person.person_name)}">查看详情</button></td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="8" class="empty-cell">暂无人员投入数据</td></tr>`;
  document.querySelectorAll("[data-person-matrix]").forEach((button) => {
    button.addEventListener("click", () => loadPersonProjectDetail(button.dataset.personMatrix));
  });
}

function renderProjectMixBar(projects) {
  const palette = ["#155e75", "#166534", "#92400e", "#6d28d9", "#0f766e", "#b91c1c", "#475569", "#2563eb"];
  const visible = projects.filter((item) => item.percent > 0);
  if (!visible.length) return `<div class="mix-empty">暂无项目结构</div>`;
  return `<div class="mix-bar" title="${escapeHtml(visible.map((item) => `${item.project_name} ${item.hours}h ${item.percent}%`).join("；"))}">
    ${visible
      .map(
        (item, index) => `<span style="width:${Math.max(item.percent, 2)}%;background:${palette[index % palette.length]}"></span>`,
      )
      .join("")}
  </div>`;
}

async function goDailyProcessingDate(dateText) {
  if (!dateText) return;
  setSingleDailyDate(dateText);
  await switchView("latest");
}

function renderPersonProjectDetail(payload) {
  const total = (payload.projects || []).reduce((sum, row) => sum + Number(row.total_hours || 0), 0);
  const totalAbs = (payload.projects || []).reduce((sum, row) => sum + Math.abs(Number(row.total_hours || 0)), 0);
  const summary = payload.summary || {};
  const metric = payload.metric || state.personMetric || "actual";
  const expected = Number(summary.expected_hours || 0);
  const actual = Number(summary.actual_hours ?? total ?? 0);
  const standard = Number(summary.standard_hours || 0);
  const diff = Number(summary.diff_hours ?? (actual - standard));
  const missing = Number(summary.missing_hours || 0);
  const completion = Number(summary.completion_rate || 0);
  state.selectedPerson = payload.person_name;
  $("#personMatrixDetail").classList.remove("hidden");
  document.querySelectorAll("[data-person-matrix]").forEach((button) => {
    button.closest("tr")?.classList.toggle("selected-row", button.dataset.personMatrix === payload.person_name);
  });
  $("#personDetailTitle").textContent = `人员详情：${payload.person_name}（${metricLabel(metric)}）`;
  $("#personDetailSummary").innerHTML = [
    ["岗位详情", `${summary.position || "-"} · ${summary.group_name || "-"}`],
    ["应填工时", `${expected.toFixed(1)}h`],
    ["当前视角", `${metricLabel(metric)} ${Number(total || (metric === "standard" ? standard : metric === "diff" ? diff : actual)).toFixed(1)}h`],
    ["真实工时", `${actual.toFixed(1)}h`],
    ["标准分摊工时", `${standard.toFixed(1)}h`],
    ["真实-标准分摊", `${signedHours(diff)}`],
    ["缺口", `${missing.toFixed(1)}h`],
    ["完成率", `${completion.toFixed(1)}%`],
    ["项目数", summary.project_count || (payload.projects || []).length],
    ["异常天数", summary.anomaly_days || 0],
  ].map(([label, value]) => `<span><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></span>`).join("");
  $("#personProjectDetail").innerHTML = payload.projects?.length
    ? payload.projects.map((row) => {
        const totalHours = Number(row.total_hours || 0);
        const actualHours = Number(row.actual_hours ?? (metric === "actual" ? totalHours : 0));
        const standardHours = Number(row.standard_hours || 0);
        const diffHours = Number(row.diff_hours ?? (actualHours - standardHours));
        const totalDays = Math.round((totalHours / 8) * 100) / 100;
        const percent = totalAbs ? Math.round((Math.abs(totalHours) * 1000) / totalAbs) / 10 : 0;
        return `<div class="person-invest-row">
          <div class="person-invest-main">
            <strong>${escapeHtml(row.project_name)}</strong>
            <span>${escapeHtml(row.start_date || "-")} 至 ${escapeHtml(row.end_date || "-")}</span>
            <b>${escapeHtml(totalHours.toFixed(1))}h / ${escapeHtml(totalDays)}人天</b>
            <em>${escapeHtml(percent.toFixed(1))}%</em>
          </div>
          <div class="person-invest-track"><span style="width:${Math.max(percent, 2)}%"></span></div>
          <div class="person-invest-dates">投入 ${escapeHtml(row.day_count)} 天，真实 ${escapeHtml(actualHours.toFixed(1))}h / 标准 ${escapeHtml(standardHours.toFixed(1))}h / 差异 ${escapeHtml(diffHours.toFixed(1))}h</div>
        </div>`;
      }).join("")
    : `<div class="empty-panel">暂无项目分布</div>`;
  $("#personDailyDetail").innerHTML = payload.days?.length
    ? payload.days.slice(0, 12).map((row) => {
        const statusText = statusLabels[row.report_status] || row.report_status || "-";
        const expected = Number(row.final_expected_hours || 0);
        const actual = Number(row.total_hours || 0);
        const needsAction = ["pending_import", "missing_report", "invalid_time", "unmatched_project", "pending_split"].includes(row.report_status);
        return `<div class="person-detail-row person-daily-invest-row">
        <span>${escapeHtml(row.report_date || "-")}</span>
        <strong>${escapeHtml(row.project_name || "-")}</strong>
        <b>应填 ${expected.toFixed(1)}h / 真实 ${actual.toFixed(1)}h / 标准 ${Number(row.standard_hours || 0).toFixed(1)}h</b>
        <em>${escapeHtml(statusText)}</em>
        ${needsAction ? `<button class="ghost small" type="button" data-person-day-process="${escapeHtml(row.report_date)}">去处理</button>` : ""}
      </div>`;
      }).join("")
    : `<div class="empty-panel">暂无每日投入</div>`;
  const diaryRows = (payload.days || []).filter((row) => row.summaries);
  $("#personDiaryDetail").innerHTML = diaryRows.length
    ? diaryRows.slice(0, 50).map((row) => `<div class="person-diary-card">
        <div><strong>${escapeHtml(row.report_date || "-")}</strong><span>${escapeHtml(row.project_name || "-")} · ${Number(row.total_hours || 0).toFixed(1)}h</span></div>
        <p>${escapeHtml(row.summaries || "")}</p>
      </div>`).join("")
    : `<div class="empty-panel">暂无日报内容</div>`;
  $("#personDailyDetail").querySelectorAll("[data-person-day-process]").forEach((button) => {
    button.addEventListener("click", () => goDailyProcessingDate(button.dataset.personDayProcess));
  });
}

function activeBatchRows(rows) {
  const activeRows = (rows || []).filter((row) => !String(row.status || "").includes("删除"));
  return activeRows.map((row, index) => ({
    ...row,
    display_batch_no: activeRows.length - index,
    batch_label: `当前批次 ${activeRows.length - index}`,
  }));
}

function renderImports(rows) {
  const head = columns.imports;
  const batchRows = activeBatchRows(rows);
  $("#tableBody").innerHTML = batchRows.length
    ? batchRows
        .map(
          (row) => `<tr>
            <td class="num">${row.display_batch_no}</td>
            <td>${escapeHtml(row.filename)}</td>
            <td>${escapeHtml(row.imported_at)}</td>
            <td class="num">${row.inserted_count}</td>
            <td class="num">${row.updated_count}</td>
            <td class="num">${row.skipped_count}</td>
            <td class="num">${row.anomaly_count}</td>
            <td><button class="danger-soft small" data-delete-batch="${row.id}" data-batch-label="${escapeHtml(row.batch_label)}">删除</button></td>
          </tr>`,
        )
        .join("")
    : `<tr><td colspan="${head.length}">暂无导入批次</td></tr>`;
}

function renderProjectDataImports(rows) {
  const batchRows = activeBatchRows(rows);
  $("#projectDataImportRows").innerHTML = batchRows.length
    ? batchRows
        .map(
          (row) => `<tr>
            <td class="num">${row.display_batch_no}</td>
            <td>${escapeHtml(row.filename)}</td>
            <td>${escapeHtml(row.imported_at)}</td>
            <td class="num">${row.inserted_count}</td>
            <td class="num">${row.updated_count}</td>
            <td class="num">${row.anomaly_count}</td>
            <td><button class="danger-soft small" data-delete-batch="${row.id}" data-batch-label="${escapeHtml(row.batch_label)}">删除</button></td>
          </tr>`,
        )
        .join("")
    : `<tr><td colspan="7">暂无导入批次</td></tr>`;
}

function renderImportStatusAnomalies(rows) {
  $("#dailyImportAnomalyRows").innerHTML = rows.length
    ? rows
        .map(
          (row) => {
            const parsed = parseAnomalyTarget(row.target);
            const canProcess = row.work_date || parsed.date;
            return `<tr>
            <td>${escapeHtml(row.created_at || "-")}</td>
            <td>${escapeHtml(row.location || "-")}</td>
            <td>${escapeHtml(row.issue || "-")}</td>
            <td>${escapeHtml(row.target || "-")}</td>
            <td>${canProcess ? `<button class="ghost small" type="button" data-import-process-date="${escapeHtml(row.work_date || parsed.date)}">去处理</button>` : "-"}</td>
          </tr>`;
          },
        )
        .join("")
    : `<tr><td colspan="5">暂无异常记录</td></tr>`;
  $("#dailyImportAnomalyRows").querySelectorAll("[data-import-process-date]").forEach((button) => {
    button.addEventListener("click", async () => {
      setSingleDailyDate(button.dataset.importProcessDate);
      await switchView("latest");
    });
  });
}

function renderProjectDataAliases(rows) {
  const editable = rows.map(
    (row) => `<tr>
      <td><input class="cell-input wide-input" data-alias-id="${row.id}" data-field="alias_name" value="${escapeHtml(row.alias_name)}" /></td>
      <td><input class="cell-input wide-input" data-alias-id="${row.id}" data-field="standard_name" value="${escapeHtml(row.standard_name)}" /></td>
      <td><input type="checkbox" data-alias-id="${row.id}" data-field="active" ${row.active ? "checked" : ""} /></td>
      <td><button class="ghost small danger-action" type="button" data-delete-alias-id="${row.id}" data-delete-alias-name="${escapeHtml(row.alias_name)}">删除</button></td>
    </tr>`,
  );
  const newRow = `<tr>
    <td><input class="cell-input wide-input" data-new-alias data-field="alias_name" placeholder="例如：夏宝" /></td>
    <td><input class="cell-input wide-input" data-new-alias data-field="standard_name" placeholder="例如：浙江夏宝电器" /></td>
    <td><input type="checkbox" data-new-alias data-field="active" checked /></td>
    <td>-</td>
  </tr>`;
  $("#projectDataAliasRows").innerHTML = editable.join("") + newRow;
  if ($("#saveProjectDataAliasesBtn")) $("#saveProjectDataAliasesBtn").onclick = saveAliases;
  bindAliasDeleteButtons();
}

function renderPerformanceFixedProjects(payload) {
  const rows = payload.rows || [];
  state.performanceFixedProjects = payload.selected || [];
  const target = $("#performanceFixedProjectRows");
  if (!target) return;
  target.innerHTML = rows.length
    ? rows.map((row) => `<label class="project-checkbox-item" title="${escapeHtml(row.project_name)}">
        <input type="checkbox" data-performance-fixed-project value="${escapeHtml(row.project_name)}" ${row.selected ? "checked" : ""} />
        <span>${escapeHtml(row.project_name)}${row.custom ? " <small>自定义列</small>" : ""}</span>
      </label>`).join("")
    : `<div class="empty-text">暂无项目，请先导入日报或维护标准项目。</div>`;
  if ($("#savePerformanceFixedProjectsBtn")) $("#savePerformanceFixedProjectsBtn").onclick = savePerformanceFixedProjects;
}

function renderDataQuality(payload) {
  const rows = payload.checks || [];
  const target = $("#dataQualityRows");
  if (!target) return;
  target.innerHTML = rows.length
    ? rows.map((row) => `<tr>
        <td>${escapeHtml(row.name || row.key || "-")}</td>
        <td class="num">${Number(row.count || 0)}</td>
        <td><span class="badge">${escapeHtml(row.severity || "-")}</span></td>
        <td>${escapeHtml(row.action || "-")}</td>
      </tr>`).join("")
    : `<tr><td colspan="4" class="empty-cell">暂无自检结果</td></tr>`;
}

async function loadDataQuality() {
  if (!$("#dataQualityRows")) return;
  const payload = await api("/api/data-quality");
  renderDataQuality(payload);
}

async function repairDataQuality() {
  const button = $("#repairDataQualityBtn");
  if (button) button.disabled = true;
  try {
    const payload = await api("/api/data-quality-repair", { method: "POST", body: "{}" });
    await loadDataQuality();
    toast(`已重建派生数据，清理旧异常 ${payload.legacy_shortage_anomalies_deleted || 0} 条`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function loadProjectDataPanel() {
  if (!$("#manualDate").value) $("#manualDate").value = $("#currentDate").value || state.latestDate;
  const fixedProjectParams = new URLSearchParams(filterQuery());
  fixedProjectParams.set("metric", state.projectMetric || "standard");
  const [batches, aliases, fixedProjects, quality] = await Promise.all([
    api("/api/batches"),
    api("/api/project-aliases"),
    api(`/api/performance-fixed-projects?${fixedProjectParams.toString()}`),
    api("/api/data-quality"),
  ]);
  renderProjectDataImports(batches.rows || []);
  renderProjectDataAliases(aliases.rows || []);
  renderPerformanceFixedProjects(fixedProjects);
  renderDataQuality(quality);
}

state.calendarFilter = "all";
state.calendarRows = [];

function calendarTypeLabel(type) {
  const map = {
    company_extra_workday: "必须打卡",
    company_rest_day: "无需打卡",
    manual_workday: "手工工作日",
    manual_rest_day: "手工休息日",
    normal_workday: "普通工作日",
    weekend: "周末",
    statutory_holiday: "法定节假日",
  };
  return map[type] || type || "-";
}

function renderCalendarRows() {
  const rows = state.calendarRows.filter((row) => {
    if (state.calendarFilter === "workday") return Number(row.is_workday || 0) === 1;
    if (state.calendarFilter === "rest") return Number(row.is_workday || 0) === 0;
    return true;
  });
  $("#calendarRows").innerHTML = rows.length
    ? rows.map((row) => `<button type="button" class="calendar-row" data-calendar-date="${escapeHtml(row.work_date)}">
        <strong>${escapeHtml(row.work_date)}</strong>
        <span>${escapeHtml(calendarTypeLabel(row.calendar_type))}</span>
        <b>${Number(row.base_expected_hours || 0).toFixed(1)}h</b>
        <em>${escapeHtml(row.source_type || "-")}</em>
      </button>`).join("")
    : `<div class="empty-panel">暂无特殊日期</div>`;
  $("#calendarRows").querySelectorAll("[data-calendar-date]").forEach((button) => {
    button.onclick = () => fillCalendarForm(state.calendarRows.find((row) => row.work_date === button.dataset.calendarDate));
  });
}

function fillCalendarForm(row) {
  if (!row) return;
  $("#calendarDate").value = row.work_date || "";
  $("#calendarType").value = row.calendar_type || (Number(row.is_workday || 0) ? "manual_workday" : "manual_rest_day");
  $("#calendarIsWorkday").value = String(Number(row.is_workday || 0));
  $("#calendarHours").value = Number(row.base_expected_hours || 0);
  $("#calendarRemark").value = row.remark || "";
}

function renderWorkCalendar(payload) {
  const summary = payload.summary || {};
  state.calendarRows = payload.rows || [];
  $("#calendarRuleCards").innerHTML = [
    ["默认工作日", "周一至周五", "基础应填 8h"],
    ["默认休息日", "周六、周日", "基础应填 0h"],
    ["必须打卡", `${summary.extra_workday_count || 0}天`, "特殊日期优先"],
    ["无需打卡", `${summary.rest_day_count || 0}天`, "特殊日期优先"],
    ["手动维护", `${summary.manual_count || 0}天`, "保存后不被初始化覆盖"],
  ].map(([label, value, note]) => `<span><small>${label}</small><b>${escapeHtml(value)}</b><em>${escapeHtml(note)}</em></span>`).join("");
  renderCalendarRows();
}

function renderAttendanceExceptions(payload) {
  const rows = payload.rows || [];
  $("#attendanceExceptionRows").innerHTML = rows.length
    ? rows.map((row) => `<tr>
        <td>${escapeHtml(row.work_date || "-")}</td>
        <td><strong>${escapeHtml(row.person_name || "-")}</strong><div class="muted">${escapeHtml(row.department || row.position || "")}</div></td>
        <td><span class="badge">${escapeHtml(specialTypeLabel(row.exception_type))}</span></td>
        <td class="num">${Number(row.hours || 0).toFixed(2)}h</td>
        <td>${escapeHtml(row.reason || "-")}</td>
        <td>${escapeHtml(row.remark || "-")}</td>
        <td>${escapeHtml(row.updated_at || "-")}</td>
      </tr>`).join("")
    : `<tr><td colspan="7" class="empty-cell">当前筛选范围内暂无考勤例外。</td></tr>`;
}

function renderAttendanceList(payload) {
  const rows = payload.rows || [];
  const summary = payload.summary || [];
  const summaryMap = Object.fromEntries(summary.map((row) => [row.exception_type, row]));
  const item = (key, label) => {
    const row = summaryMap[key] || {};
    return renderHomeMetric(label, row.count || 0, `${Number(row.hours || 0).toFixed(1)}h`);
  };
  const summaryTarget = $("#attendanceListSummary");
  if (summaryTarget) {
    summaryTarget.innerHTML = [
      item("full_day_leave", "请假"),
      item("partial_leave", "部分请假"),
      item("hourly_leave", "小时请假"),
      item("compensatory_leave", "调休"),
      item("exempt", "免填"),
      item("overtime", "加班"),
    ].join("");
  }
  $("#attendanceListRows").innerHTML = rows.length
    ? rows.map((row) => `<tr>
        <td>${escapeHtml(row.work_date || "-")}</td>
        <td><strong>${escapeHtml(row.person_name || "-")}</strong><div class="muted">${escapeHtml(row.department || row.position || "")}</div></td>
        <td><span class="badge">${escapeHtml(specialTypeLabel(row.exception_type))}</span></td>
        <td class="num">${Number(row.hours || 0).toFixed(2)}h</td>
        <td>${escapeHtml(row.reason || "-")}</td>
        <td>${escapeHtml(row.remark || "-")}</td>
        <td>${escapeHtml(row.updated_at || "-")}</td>
        <td><button class="small danger-soft" type="button" data-delete-attendance="${row.id}">删除</button></td>
      </tr>`).join("")
    : `<tr><td colspan="8" class="empty-cell">当前筛选范围内暂无特殊考勤。</td></tr>`;
  $("#attendanceListRows").querySelectorAll("[data-delete-attendance]").forEach((button) => {
    button.onclick = async () => {
      if (!confirm("确认删除这条特殊考勤记录？删除后会重新计算该人员当天应填工时。")) return;
      await api(`/api/leave?id=${encodeURIComponent(button.dataset.deleteAttendance)}`, { method: "DELETE" });
      await Promise.all([loadAttendanceList(), loadAttendanceExceptions(), loadLatest(), loadSummary()]);
      toast("已删除特殊考勤并重新计算");
    };
  });
}

async function loadAttendanceList() {
  if (!$("#attendanceListRows")) return;
  const params = new URLSearchParams();
  const start = $("#dailyRangeStart")?.value || $("#startDate")?.value || "";
  const end = $("#dailyRangeEnd")?.value || $("#endDate")?.value || "";
  const person = $("#attendanceListPerson")?.value.trim() || "";
  const type = $("#attendanceListType")?.value || "";
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  if (person) params.set("person", person);
  if (type) params.set("type", type);
  const payload = await api(`/api/attendance-list?${params.toString()}`);
  renderAttendanceList(payload);
}

async function loadAttendanceExceptions() {
  if (!$("#attendanceExceptionRows")) return;
  const params = new URLSearchParams();
  const start = $("#dailyRangeStart")?.value || $("#startDate")?.value || "";
  const end = $("#dailyRangeEnd")?.value || $("#endDate")?.value || "";
  const person = $("#attendanceExceptionPerson")?.value.trim() || "";
  const type = $("#attendanceExceptionType")?.value || "";
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  if (person) params.set("person", person);
  if (type) params.set("type", type);
  const payload = await api(`/api/attendance-exceptions?${params.toString()}`);
  renderAttendanceExceptions(payload);
}

async function loadSystemSettings() {
  const payload = await api("/api/work-calendar");
  renderWorkCalendar(payload);
  await loadAttendanceExceptions();
  await loadAttendanceList();
}

async function saveCalendarSetting(event) {
  event.preventDefault();
  const payload = {
    work_date: $("#calendarDate").value,
    calendar_type: $("#calendarType").value,
    is_workday: Number($("#calendarIsWorkday").value),
    base_expected_hours: Number($("#calendarHours").value || 0),
    remark: $("#calendarRemark").value.trim(),
  };
  if (!payload.work_date) {
    toast("请选择日期", true);
    return;
  }
  await api("/api/work-calendar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  toast(`已保存 ${payload.work_date} 的工作日历，并重算该日期`);
  await loadSystemSettings();
}

function renderEmployees(rows) {
  state.employeeRows = rows || [];
  renderEmployeeFilterOptions();
  bindEmployeeSortHeaders();
  renderEmployeeRows();
  ["employeeSearch", "employeeDepartmentFilter", "employeePositionFilter", "employeeReportFilter", "employeeStatusFilter"].forEach((id) => {
    const node = $(`#${id}`);
    if (node) node.oninput = renderEmployeeRows;
  });
  if ($("#newEmployeeBtn")) $("#newEmployeeBtn").onclick = () => openEmployeeModal();
}

function bindEmployeeSortHeaders() {
  document.querySelectorAll("[data-employee-sort]").forEach((button) => {
    button.onclick = () => {
      const field = button.dataset.employeeSort;
      const current = state.employeeSort || {};
      state.employeeSort = {
        field,
        direction: current.field === field && current.direction === "asc" ? "desc" : "asc",
      };
      renderEmployeeRows();
    };
  });
}

function updateEmployeeSortHeaders() {
  const current = state.employeeSort || {};
  document.querySelectorAll("[data-employee-sort]").forEach((button) => {
    const active = current.field === button.dataset.employeeSort;
    button.classList.toggle("active", active);
    button.dataset.sortDirection = active ? current.direction : "";
    button.setAttribute("aria-sort", active ? (current.direction === "asc" ? "ascending" : "descending") : "none");
  });
}

function employeeSortDisplayValue(row, field) {
  if (field === "department") return row.department || row.group_name || "";
  if (field === "needs_daily_report") return Number(row.needs_daily_report || 0);
  return row[field] || "";
}

function sortEmployeeRows(rows) {
  const current = state.employeeSort || {};
  if (!current.field) return rows;
  const factor = current.direction === "desc" ? -1 : 1;
  return [...rows].sort((left, right) => {
    const a = employeeSortDisplayValue(left, current.field);
    const b = employeeSortDisplayValue(right, current.field);
    const aBlank = a === "" || a === null || a === undefined;
    const bBlank = b === "" || b === null || b === undefined;
    if (aBlank !== bBlank) return aBlank ? 1 : -1;
    if (typeof a === "number" || typeof b === "number") return (Number(a) - Number(b)) * factor;
    return String(a).localeCompare(String(b), "zh-CN", { numeric: true, sensitivity: "base" }) * factor;
  });
}

function renderEmployeeFilterOptions() {
  const rows = state.employeeRows || [];
  const department = $("#employeeDepartmentFilter")?.value || "";
  const position = $("#employeePositionFilter")?.value || "";
  const status = $("#employeeStatusFilter")?.value || "";
  if ($("#employeeDepartmentFilter")) {
    $("#employeeDepartmentFilter").innerHTML = `<option value="">全部部门</option>` + uniqueValues(rows, "department")
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join("");
    $("#employeeDepartmentFilter").value = department;
  }
  if ($("#employeePositionFilter")) {
    $("#employeePositionFilter").innerHTML = `<option value="">全部职位</option>` + uniqueValues(rows, "position")
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join("");
    $("#employeePositionFilter").value = position;
  }
  if ($("#employeeStatusFilter")) {
    $("#employeeStatusFilter").innerHTML = `<option value="">全部人员状态</option>` + uniqueValues(rows, "employee_status")
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join("");
    $("#employeeStatusFilter").value = status;
  }
}

function employeeFillStatus(row) {
  const attendance = state.employeeAttendance || {};
  const actual = new Set(attendance.actual_people || []);
  const needReport = Boolean(Number(row.needs_daily_report));
  if (!needReport) return "noneed";
  return actual.has(row.person_name) ? "filled" : "missing";
}

function employeeStatusLabel(status) {
  if (status === "filled") return "已填写";
  if (status === "missing") return "未填写";
  return "无需填写";
}

function employeeWorkStatusClass(status) {
  if (status === "正式") return "info";
  if (status === "试用") return "neutral";
  if (status === "离职" || status === "停用") return "muted";
  return "neutral";
}

function isResignedEmployee(row) {
  const status = String(row.employee_status || "").trim();
  const resignationDate = normalizeDateText(row.resignation_date);
  return status === "离职" || status === "停用" || (resignationDate && resignationDate <= todayText());
}

function employeeMatches(row) {
  const keyword = ($("#employeeSearch")?.value || "").trim().toLowerCase();
  const department = $("#employeeDepartmentFilter")?.value || "";
  const position = $("#employeePositionFilter")?.value || "";
  const report = $("#employeeReportFilter")?.value || "";
  const status = $("#employeeStatusFilter")?.value || "";
  const haystack = [row.person_name, row.department, row.group_name, row.position]
    .map((value) => String(value || "").toLowerCase())
    .join(" ");
  if (keyword && !haystack.includes(keyword)) return false;
  if (department && String(row.department || row.group_name || "") !== department) return false;
  if (position && String(row.position || "") !== position) return false;
  if (report === "need" && !Number(row.needs_daily_report)) return false;
  if (report === "noneed" && Number(row.needs_daily_report)) return false;
  if (status && String(row.employee_status || "") !== status) return false;
  return true;
}

function renderEmployeeRows() {
  const rows = state.employeeRows || [];
  const activeRows = rows.filter((row) => Number(row.active) !== 0);
  const needRows = activeRows.filter((row) => Number(row.needs_daily_report));
  const filtered = activeRows.filter((row) => employeeMatches(row));
  const sorted = sortEmployeeRows(filtered);
  const resignedRows = activeRows.filter((row) => isResignedEmployee(row));
  const formalCount = activeRows.filter((row) => row.employee_status === "正式" && !isResignedEmployee(row)).length;
  const probationCount = activeRows.filter((row) => row.employee_status === "试用" && !isResignedEmployee(row)).length;
  const resignedCount = resignedRows.length;
  $("#employeeTotalCount").textContent = activeRows.length;
  $("#employeeNeedReportCount").textContent = needRows.length;
  $("#employeeFilledCount").textContent = formalCount;
  $("#employeeMissingCount").textContent = probationCount;
  $("#employeeResignedCount").textContent = resignedCount;
  $("#employeeStats").textContent = `当前显示 ${sorted.length} 人 / 应填日报 ${needRows.length} 人`;
  updateEmployeeSortHeaders();
  $("#employeeRows").innerHTML = sorted.length
    ? sorted
        .map((row) => {
          const needReport = Number(row.needs_daily_report);
          const statusText = row.employee_status || "";
          return `<tr class="${needReport ? "" : "muted-row"}">
            <td><button class="employee-name-button" data-edit-employee="${escapeHtml(row.person_name)}">${escapeHtml(row.person_name)}</button></td>
            <td>${statusText ? `<span class="status-pill ${employeeWorkStatusClass(statusText)}">${escapeHtml(statusText)}</span>` : ""}</td>
            <td><span class="status-pill ${needReport ? "info" : "muted"}">${needReport ? "是" : "否"}</span></td>
            <td>${escapeHtml(row.department || row.group_name || "-")}</td>
            <td>${escapeHtml(row.position || "-")}</td>
            <td>${escapeHtml(row.phone || "-")}</td>
            <td>${escapeHtml(row.office_location || "-")}</td>
            <td>${escapeHtml(row.hire_date || "-")}</td>
            <td>${escapeHtml(row.resignation_date || "-")}</td>
            <td>${escapeHtml(row.birth_date || "-")}</td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="10" class="empty-cell">暂无匹配人员</td></tr>`;
  document.querySelectorAll("[data-edit-employee]").forEach((button) => {
    button.addEventListener("click", () => {
      const person = button.dataset.editEmployee;
      const row = state.employeeRows.find((item) => item.person_name === person);
      openEmployeeModal(row);
    });
  });
}

function handleEmployeeMenu(action, personName) {
  document.querySelectorAll(".employee-menu").forEach((menu) => menu.classList.add("hidden"));
  const row = state.employeeRows.find((item) => item.person_name === personName);
  if (["edit", "report"].includes(action)) {
    openEmployeeModal(row);
    if (action === "report") $("#editNeedsDailyReport").focus();
    return;
  }
  if (action === "history") {
    switchView("personMatrix").then(() => loadPersonProjectDetail(personName));
    return;
  }
  if (action === "disable" || action === "delete") {
    deleteEmployee(personName, action === "disable" ? "停用" : "删除");
  }
}

function setActiveView(view) {
  const tab = document.querySelector(`.tab[data-view="${view}"]`);
  if (!tab) return false;
  document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
  tab.classList.add("active");
  state.view = view;
  if (view === "latest" && !state.dailyStatusFilter) state.dailyStatusFilter = "pending";
  return true;
}

async function switchView(view) {
  if (!setActiveView(view)) return;
  await loadCurrentView();
}

function openEmployeeModal(row = null) {
  state.editingEmployeeOriginalName = row?.person_name || "";
  $("#employeeModalTitle").textContent = row ? `编辑人员：${row.person_name}` : "新增人员";
  $("#editPersonName").value = row?.person_name || "";
  $("#editPersonName").disabled = Boolean(row);
  $("#editEmployeeStatus").value = row?.employee_status || "";
  $("#editDepartment").value = row?.department || row?.group_name || "";
  $("#editPosition").value = row?.position || "";
  $("#editPhone").value = row?.phone || "";
  $("#editOfficeLocation").value = row?.office_location || "";
  $("#editHireDate").value = row?.hire_date || "";
  $("#editResignationDate").value = row?.resignation_date || "";
  $("#editBirthDate").value = row?.birth_date || "";
  $("#editNeedsDailyReport").checked = row ? Boolean(Number(row.needs_daily_report)) : true;
  $("#deleteEmployeeModal").classList.toggle("hidden", !row);
  $("#employeeModal").classList.remove("hidden");
  $("#employeeModal").setAttribute("aria-hidden", "false");
  $("#editPersonName").focus();
}

function closeEmployeeModal() {
  $("#employeeModal").classList.add("hidden");
  $("#employeeModal").setAttribute("aria-hidden", "true");
  state.editingEmployeeOriginalName = "";
}

async function saveEmployeeFromModal() {
  const row = {
    person_name: $("#editPersonName").value.trim() || state.editingEmployeeOriginalName,
    employee_status: $("#editEmployeeStatus").value.trim(),
    department: $("#editDepartment").value.trim(),
    position: $("#editPosition").value.trim(),
    phone: $("#editPhone").value.trim(),
    office_location: $("#editOfficeLocation").value.trim(),
    hire_date: $("#editHireDate").value.trim(),
    resignation_date: $("#editResignationDate").value.trim(),
    birth_date: $("#editBirthDate").value.trim(),
    needs_daily_report: $("#editNeedsDailyReport").checked ? 1 : 0,
  };
  if (!row.person_name) {
    toast("请填写人员姓名", true);
    return;
  }
  await api("/api/employees", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows: [row] }),
  });
  closeEmployeeModal();
  toast(`已保存人员：${row.person_name}`);
  await Promise.all([loadSummary(), loadCurrentView()]);
}

function renderAliases(rows) {
  const editable = rows.map(
    (row) => `<tr>
      <td><input class="cell-input wide-input" data-alias-id="${row.id}" data-field="alias_name" value="${escapeHtml(row.alias_name)}" /></td>
      <td><input class="cell-input wide-input" data-alias-id="${row.id}" data-field="standard_name" value="${escapeHtml(row.standard_name)}" /></td>
      <td><input type="checkbox" data-alias-id="${row.id}" data-field="active" ${row.active ? "checked" : ""} /></td>
      <td><button class="ghost small danger-action" type="button" data-delete-alias-id="${row.id}" data-delete-alias-name="${escapeHtml(row.alias_name)}">删除</button></td>
    </tr>`,
  );
  const newRow = `<tr>
    <td><input class="cell-input wide-input" data-new-alias data-field="alias_name" placeholder="例如：夏宝" /></td>
    <td><input class="cell-input wide-input" data-new-alias data-field="standard_name" placeholder="例如：浙江夏宝电器" /></td>
    <td><input type="checkbox" data-new-alias data-field="active" checked /></td>
    <td>-</td>
  </tr>`;
  const footer = `<tr><td colspan="4" class="row-actions"><button id="saveAliasesBtn">保存项目别名</button></td></tr>`;
  $("#tableBody").innerHTML = editable.join("") + newRow + footer;
  $("#saveAliasesBtn")?.addEventListener("click", saveAliases);
  bindAliasDeleteButtons();
}

function bindAliasDeleteButtons() {
  document.querySelectorAll("[data-delete-alias-id]").forEach((button) => {
    button.onclick = () => deleteProjectAlias(button.dataset.deleteAliasId, button.dataset.deleteAliasName || "");
  });
}

async function loadCurrentView() {
  setPageChrome();
  const homeMode = state.view === "home";
  const latestMode = state.view === "latest";
  const dailyImportMode = state.view === "dailyImport";
  const projectDataMode = state.view === "projectData";
  const systemSettingsMode = state.view === "systemSettings";
  const focusbarVisible = homeMode || latestMode;
  closeDailyProcessingOverlays();
  document.querySelectorAll("[data-page]").forEach((node) => node.classList.add("hidden"));
  const visiblePage = ["aliases", "imports", "anomalies", "manual"].includes(state.view) ? "workLogs" : state.view;
  document.querySelectorAll(`[data-page="${visiblePage}"]`).forEach((node) => node.classList.remove("hidden"));
  $(".focusbar").classList.toggle("hidden", !focusbarVisible);
  $(".date-control").classList.toggle("hidden", !(homeMode || latestMode));
  const filterHidden = homeMode || latestMode || ["dailyImport", "imports", "employees", "aliases", "anomalies", "manual", "dailyAnalysis", "projectData", "systemSettings"].includes(state.view);
  $(".toolbar").classList.toggle("hidden", filterHidden);
  $("#filterBox").classList.toggle("hidden", filterHidden);

  if (homeMode) {
    await loadHome();
    return;
  }
  if (latestMode) {
    await loadLatest();
    return;
  }
  if (dailyImportMode) {
    $("#tableSection").classList.add("hidden");
    if (!$("#manualDate").value) $("#manualDate").value = $("#currentDate").value || state.latestDate;
    await loadDailyImportStatus();
    if (state.lastImportResult) renderImportResult(state.lastImportResult);
    return;
  }
  if (state.view === "manual") {
    if (!$("#manualDate").value) $("#manualDate").value = $("#currentDate").value || state.latestDate;
    $("#tableSection").classList.add("hidden");
    return;
  }
  if (projectDataMode) {
    $("#tableSection").classList.add("hidden");
    await loadProjectDataPanel();
    return;
  }
  if (systemSettingsMode) {
    $("#tableSection").classList.add("hidden");
    await loadSystemSettings();
    return;
  }
  if (state.view === "dailyAnalysis") {
    $("#tableSection").classList.add("hidden");
    await loadAiConfig();
    await loadDailyReview();
    return;
  }
  if (state.view === "employees") {
    $("#tableSection").classList.add("hidden");
    const [payload, latest] = await Promise.all([
      api(endpoints.employees),
      api(`/api/latest${state.latestDate ? `?date=${encodeURIComponent(state.latestDate)}` : ""}`),
    ]);
    state.employeeAttendance = latest.attendance || null;
    renderEmployees(payload.rows || []);
    return;
  }

  const query = ["employees", "aliases", "imports", "anomalies", "manual"].includes(state.view) ? "" : filterQuery();
  const joiner = query ? `?${query}` : "";
  const payload = await api(`${endpoints[state.view]}${joiner}`);
  if (state.view === "projectTotal") {
    renderProjectTotal(payload);
    const projectNames = new Set((payload.rows || []).map((row) => row.project_name));
    const nextProject = state.selectedProject && projectNames.has(state.selectedProject)
      ? state.selectedProject
      : (payload.rows || [])[0]?.project_name;
    state.selectedProject = nextProject || null;
    if (nextProject) await loadProjectTotalDetail(nextProject, false);
    else $("#projectTotalDetail").classList.add("hidden");
    return;
  }
  if (state.view === "personMatrix") {
    renderPersonMatrix(payload);
    const visiblePeople = (payload.people || []).filter((row) => Number(row.expected_hours || 0) > 0);
    const personNames = new Set(visiblePeople.map((row) => row.person_name));
    const nextPerson = state.selectedPerson && personNames.has(state.selectedPerson)
      ? state.selectedPerson
      : visiblePeople[0]?.person_name;
    state.selectedPerson = nextPerson || null;
    if (nextPerson) await loadPersonProjectDetail(nextPerson, false);
    else $("#personMatrixDetail").classList.add("hidden");
    return;
  }
  renderTable(state.view, payload.rows || []);
}

async function loadProjectTotalDetail(projectName, shouldScroll = true) {
  state.selectedProject = projectName;
  const params = new URLSearchParams(filterQuery());
  params.set("project", projectName);
  const payload = await api(`/api/project-total-detail?${params.toString()}`);
  renderProjectTotalDetail(payload);
  if (shouldScroll) $("#projectTotalDetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadPersonProjectDetail(personName, shouldScroll = true) {
  state.selectedPerson = personName;
  const params = new URLSearchParams(filterQuery());
  params.set("person", personName);
  const payload = await api(`/api/person-project-detail?${params.toString()}`);
  renderPersonProjectDetail(payload);
  if (shouldScroll) $("#personMatrixDetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function saveEmployees() {
  const people = new Map();
  document.querySelectorAll(".employee-input").forEach((input) => {
    const person = input.dataset.person;
    if (!people.has(person)) people.set(person, { person_name: person });
    people.get(person)[input.dataset.field] = input.type === "checkbox" ? (input.checked ? 1 : 0) : input.value.trim();
  });
  const rows = [...people.values()];
  const newRow = {};
  document.querySelectorAll(".employee-new-input").forEach((input) => {
    newRow[input.dataset.field] = input.type === "checkbox" ? (input.checked ? 1 : 0) : input.value.trim();
  });
  if (newRow.person_name) rows.push(newRow);
  await api("/api/employees", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows }),
  });
  toast(`已保存 ${rows.length} 个人员`);
  await Promise.all([loadSummary(), loadCurrentView()]);
}

async function deleteEmployee(personName, actionLabel = "删除") {
  if (!personName) return;
  if (!confirm(`确认${actionLabel}人员「${personName}」吗？历史工时会保留，但该人员不再计入需填日报名单。`)) return;
  await api(`/api/employees?person=${encodeURIComponent(personName)}`, { method: "DELETE" });
  toast(`已${actionLabel}人员：${personName}`);
  await Promise.all([loadSummary(), loadCurrentView()]);
}

async function saveAliases() {
  const rowsById = new Map();
  document.querySelectorAll("[data-alias-id]").forEach((input) => {
    const id = input.dataset.aliasId;
    if (!rowsById.has(id)) rowsById.set(id, {});
    rowsById.get(id)[input.dataset.field] = input.type === "checkbox" ? (input.checked ? 1 : 0) : input.value.trim();
  });
  const rows = [...rowsById.values()];
  const newInputs = [...document.querySelectorAll("[data-new-alias]")];
  const newRow = {};
  newInputs.forEach((input) => {
    newRow[input.dataset.field] = input.type === "checkbox" ? (input.checked ? 1 : 0) : input.value.trim();
  });
  if (newRow.alias_name || newRow.standard_name) rows.push(newRow);
  await api("/api/project-aliases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows }),
  });
  toast(`已保存 ${rows.length} 条项目别名，历史项目已重新归一`);
  await Promise.all([loadSummary(), loadCurrentView()]);
}

async function savePerformanceFixedProjects() {
  const projects = [...document.querySelectorAll("[data-performance-fixed-project]:checked")]
    .map((input) => input.value.trim())
    .filter(Boolean);
  await api("/api/performance-fixed-projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ projects }),
  });
  toast(`已保存 ${projects.length} 个绩效固定项目列`);
  await loadProjectDataPanel();
  updateExportHref();
}

async function deleteProjectAlias(aliasId, aliasName) {
  if (!aliasId) return;
  if (!confirm(`确认删除项目别名“${aliasName || aliasId}”吗？`)) return;
  const result = await api(`/api/project-aliases?id=${encodeURIComponent(aliasId)}`, { method: "DELETE" });
  toast(`已删除 ${result.deleted || 0} 条项目别名`);
  await Promise.all([loadSummary(), loadCurrentView()]);
}

async function deleteBatch(batchId, button = null) {
  const batchLabel = button?.dataset?.batchLabel || "当前批次";
  if (!confirm(`确认删除${batchLabel}以及该批次新增的数据吗？`)) return;
  if (button) button.disabled = true;
  toast(`正在删除${batchLabel}...`);
  try {
    const result = await api(`/api/batches/${batchId}`, { method: "DELETE" });
    toast(`${batchLabel}已删除，关联日报、工时分配和异常记录已同步清理`);
    await Promise.all([loadSummary(), loadCurrentView()]);
  } catch (error) {
    toast(error.message || `${batchLabel}删除失败`, true);
  } finally {
    if (button) button.disabled = false;
  }
}

async function upload(form, endpoint, label) {
  const data = new FormData(form);
  toast(`${label}处理中...`);
  const result = await api(endpoint, { method: "POST", body: data });
  toast(`人员档案已导入：${result.count} 人`);
  form.reset();
  await Promise.all([loadSummary(), loadCurrentView()]);
}

function precheckIssueAction(row) {
  const type = row.issue_type || "";
  if (type === "人员未识别") return { label: "维护人员", action: "employee", primary: true };
  if (type === "项目未匹配") return { label: "维护项目", action: "project", primary: true };
  if (type === "时间异常") return { label: "导入后处理", action: "daily", primary: false };
  if (type === "可正常导入") return { label: "无需处理", action: "none", disabled: true };
  if (type === "重复记录") return { label: "默认跳过", action: "none", disabled: true };
  if (type === "字段缺失") return { label: "修正文件", action: "none", disabled: true };
  return { label: "查看处理", action: "daily", primary: false };
}

async function handlePrecheckIssueAction(index, action) {
  const row = (state.importPreview?.detail_rows || [])[Number(index)];
  if (!row || action === "none") return;
  if (action === "employee") {
    await switchView("employees");
    const existing = state.employeeRows.find((item) => item.person_name === row.person);
    if (existing) {
      openEmployeeModal(existing);
    } else {
      openEmployeeModal();
      $("#editPersonName").value = row.person || "";
    }
    toast("已定位到人员维护，请补齐人员档案后重新预检");
    return;
  }
  if (action === "project") {
    await switchView("projectData");
    const aliasInput = document.querySelector('[data-new-alias][data-field="alias_name"]');
    const standardInput = document.querySelector('[data-new-alias][data-field="standard_name"]');
    if (aliasInput) aliasInput.value = row.project || "";
    if (standardInput && !standardInput.value) standardInput.value = row.project || "";
    aliasInput?.focus();
    toast("已定位到项目别名维护，保存后重新预检");
    return;
  }
  if (action === "daily") {
    if (row.date) setDailyDateRange(row.date, row.date, "single");
    await switchView("latest");
    toast("已切到日报处理页，正式导入后可在这里处理该日期异常");
  }
}

async function goToDailyProcessingRange(start, end) {
  const finalStart = start || end || $("#currentDate")?.value || todayText();
  const finalEnd = end || finalStart;
  setDailyDateRange(finalStart, finalEnd, finalStart === finalEnd ? "single" : "range");
  state.dailyStatusFilter = "pending";
  await switchView("latest");
}

function renderImportResult(result) {
  state.lastImportResult = result;
  $("#dailyImportResultPanel")?.classList.remove("hidden");
  $("#dailyImportResultMeta").textContent = `本次导入 · ${result.date_start || "-"} 至 ${result.date_end || "-"} · 受影响 ${result.affected_people_count || 0} 人 / ${result.affected_date_count || 0} 天`;
  $("#dailyImportResultMetrics").innerHTML = [
    renderHomeMetric("导入结果", "完成", "本次正式导入结果", "ok"),
    renderHomeMetric("实际导入", `${result.inserted || 0}行`, "写入原始日报", "ok"),
    renderHomeMetric("实际跳过", `${result.skipped || 0}行`, "仅统计正式导入时未写入的重复原始日报", result.skipped ? "warn" : "ok"),
    renderHomeMetric("异常数量", `${result.anomalies || 0}条`, "进入日报处理继续闭环", result.anomalies ? "warn" : "ok"),
    renderHomeMetric("受影响人员", `${result.affected_people_count || 0}人`, "只刷新相关人员"),
    renderHomeMetric("受影响日期", `${result.affected_date_count || 0}天`, "只刷新相关日期"),
  ].join("");
}

function renderImportPrecheck(payload) {
  state.importPreview = payload;
  $("#dailyImportPrecheckPanel").classList.remove("hidden");
  $("#confirmImportBtn").disabled = !payload.preview_token;
  $("#cancelImportBtn").disabled = !payload.preview_token;
  $("#dailyImportPrecheckMeta").textContent = `${payload.filename || "-"} · ${payload.date_start || "-"} 至 ${payload.date_end || "-"} · 涉及 ${payload.people_count || 0} 人`;
  $("#dailyImportPrecheckMetrics").innerHTML = [
    renderHomeMetric("Excel行数", payload.total_rows || 0, "只统计原始文件行，不含项目拆分"),
    renderHomeMetric("可导入行", payload.importable_rows || 0, "确认后写入原始日报", "ok"),
    renderHomeMetric("同文件重复", payload.same_file_duplicate_rows || 0, "仅按原始日报行判断", payload.same_file_duplicate_rows ? "warn" : "ok"),
    renderHomeMetric("历史重复", payload.historical_duplicate_rows || 0, "库中已有相同原始日报", payload.historical_duplicate_rows ? "warn" : "ok"),
    renderHomeMetric("人员未识别", payload.unknown_people_count || 0, "需维护人员", payload.unknown_people_count ? "danger" : "ok"),
    renderHomeMetric("项目未匹配", payload.unmatched_project_count || 0, "需维护别名/项目", payload.unmatched_project_count ? "warn" : "ok"),
    renderHomeMetric("时间异常", payload.time_issue_count || 0, "需人工处理", payload.time_issue_count ? "warn" : "ok"),
    renderHomeMetric("字段缺失", payload.missing_field_count || 0, "需修正文件", payload.missing_field_count ? "danger" : "ok"),
    renderHomeMetric("应填人天", payload.expected_person_days || 0, `应填人员 ${payload.expected_people_count || 0} 人`),
    renderHomeMetric("应填未填", payload.missing_expected_count || 0, "应填名单对比", payload.missing_expected_count ? "warn" : "ok"),
    renderHomeMetric("无需填报但有日报", payload.not_required_but_reported_count || 0, "请核对非工作日/免填/调休", payload.not_required_but_reported_count ? "warn" : "ok"),
    renderHomeMetric("特殊考勤", payload.attendance_exception_count || 0, `加班 ${payload.overtime_count || 0} / 扣减 ${payload.leave_or_exempt_count || 0}`),
  ].join("");
  const rows = payload.detail_rows || [];
  $("#dailyImportPrecheckRows").innerHTML = rows.length
    ? rows.map((row, index) => {
        const action = precheckIssueAction(row);
        return `<tr>
        <td class="num">${escapeHtml(row.row || "-")}</td>
        <td>${escapeHtml(row.person || "-")}</td>
        <td>${escapeHtml(row.date || "-")}</td>
        <td>${escapeHtml(row.project || "-")}</td>
        <td>${escapeHtml(row.time || "-")}</td>
        <td><span class="badge precheck-issue-badge no-hover">${escapeHtml(row.issue_type || "-")}</span></td>
        <td>${escapeHtml(row.issue || "-")}</td>
        <td><button class="${action.primary ? "" : "ghost"} small" type="button" data-precheck-action="${escapeHtml(action.action)}" data-precheck-index="${index}" ${action.disabled ? "disabled" : ""}>${escapeHtml(action.label)}</button></td>
      </tr>`;
      }).join("")
    : `<tr><td colspan="8" class="empty-cell">没有异常明细，可确认导入。</td></tr>`;
  $("#dailyImportPrecheckRows").querySelectorAll("[data-precheck-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await handlePrecheckIssueAction(button.dataset.precheckIndex, button.dataset.precheckAction);
      } catch (error) {
        toast(error.message, true);
      }
    });
  });
}

async function precheckReportImport(form) {
  const fileInput = form.querySelector('input[name="file"]');
  if (!fileInput?.files?.length) {
    toast("请先选择日报文件", true);
    return;
  }
  $("#precheckImportBtn").disabled = true;
  toast("正在预检日报文件...");
  try {
    const payload = await api("/api/import-report-preview", { method: "POST", body: new FormData(form) });
    renderImportPrecheck(payload);
    toast(`预检完成：可导入 ${payload.importable_rows || 0} 行，同文件重复 ${payload.same_file_duplicate_rows || 0}，历史重复 ${payload.historical_duplicate_rows || 0}`);
  } finally {
    $("#precheckImportBtn").disabled = false;
  }
}

async function confirmReportImport() {
  if (!state.importPreview?.preview_token) {
    toast("请先完成预检", true);
    return;
  }
  $("#confirmImportBtn").disabled = true;
  $("#cancelImportBtn").disabled = true;
  const mode = $("#reportImportMode")?.value || "incremental";
  toast("正在正式导入...");
  try {
    const result = await api("/api/import-report-confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        preview_token: state.importPreview.preview_token,
        mode,
        adjustment_policy: "invalidate",
      }),
    });
    toast(`导入完成：新增 ${result.inserted}，实际跳过 ${result.skipped}，异常 ${result.anomalies}`);
    state.importPreview = null;
    $("#reportForm").reset();
    $("#dailyImportPrecheckMeta").textContent = `导入完成：实际导入 ${result.inserted} 行，实际跳过 ${result.skipped} 行`;
    renderImportResult(result);
    if (result.date_start) $("#currentDate").value = result.date_start;
    await loadSummary();
    await loadDailyImportStatus();
  } catch (error) {
    $("#confirmImportBtn").disabled = false;
    $("#cancelImportBtn").disabled = false;
    throw error;
  }
}

async function cancelReportImport() {
  if (state.importPreview?.preview_token) {
    await api("/api/import-report-cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preview_token: state.importPreview.preview_token }),
    });
  }
  state.importPreview = null;
  $("#dailyImportPrecheckPanel").classList.add("hidden");
  $("#dailyImportPrecheckRows").innerHTML = "";
  $("#dailyImportPrecheckMetrics").innerHTML = "";
  $("#confirmImportBtn").disabled = true;
  $("#cancelImportBtn").disabled = true;
  toast("已取消本次导入预检");
}

async function saveManualLog(event) {
  event.preventDefault();
  const payload = {
    report_date: $("#manualDate").value,
    person_name: $("#manualPerson").value.trim(),
    project_name: $("#manualProject").value.trim(),
    hours: Number($("#manualHours").value || 0),
    note: $("#manualNote").value.trim(),
  };
  const result = await api("/api/manual-log", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  toast(`补录已保存：${payload.person_name} / ${result.project_name} / ${result.hours || payload.hours}h${result.capped ? "（已按每日8小时封顶）" : ""}`);
  $("#manualHours").value = "";
  $("#manualNote").value = "";
  await Promise.all([loadSummary(), loadProjectOptions(), loadCurrentView()]);
}

async function saveAiConfig(event) {
  event.preventDefault();
  const payload = {
    enabled: $("#aiEnabled").checked,
    base_url: $("#aiBaseUrl").value.trim(),
    model: $("#aiModel").value.trim(),
    api_key: $("#aiApiKey").value.trim(),
    max_rows: Number($("#aiMaxRows").value || 60),
  };
  await api("/api/ai/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  $("#aiApiKey").value = "";
  await loadAiConfig();
  toast("AI 设置已保存");
}

async function runAiAnalysis(scope) {
  const date = $("#currentDate").value || state.latestDate;
  const endpoint = scope === "date" ? "/api/ai/analyze-date" : "/api/ai/analyze-missing";
  const body = scope === "date" ? { date, missing_only: true } : {};
  toast(scope === "date" ? `正在分析 ${date}...` : "正在分析未分析日报...");
  const result = await api(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const suffix = result.remaining_hint ? "，还有剩余记录可再次点击继续" : "";
  toast(`AI分析完成：成功 ${result.processed}，失败 ${result.failed}${suffix}`);
  await loadCurrentView();
}

function downloadManualAiPackage(scope) {
  const params = new URLSearchParams();
  if (scope === "date") {
    params.set("scope", "date");
    params.set("date", $("#currentDate").value || state.latestDate);
  } else {
    params.set("scope", "missing");
  }
  window.location.href = `/api/ai/manual-package?${params.toString()}`;
}

async function importManualAiResult() {
  const text = $("#manualAiResult").value.trim();
  const result = await api("/api/ai/manual-import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  $("#manualAiResult").value = "";
  toast(`网页版AI结果已导入：成功 ${result.imported}，跳过 ${result.skipped}`);
  await loadCurrentView();
}

function bindEvents() {
  applySidebarState();
  $("#sidebarToggle")?.addEventListener("click", toggleSidebar);
  $("#closeEmployeeModal")?.addEventListener("click", closeEmployeeModal);
  $("#editEmployeeStatus")?.addEventListener("change", () => {
    const status = $("#editEmployeeStatus").value;
    if (status === "离职" || status === "停用") $("#editNeedsDailyReport").checked = false;
  });
  $("#deleteEmployeeModal")?.addEventListener("click", async () => {
    if (!state.editingEmployeeOriginalName) return;
    await deleteEmployee(state.editingEmployeeOriginalName);
    closeEmployeeModal();
  });
  $("#saveEmployeeModal")?.addEventListener("click", async () => {
    try {
      await saveEmployeeFromModal();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#employeeModal")?.addEventListener("click", (event) => {
    if (event.target.id === "employeeModal") closeEmployeeModal();
  });
  document.addEventListener("click", () => {
    document.querySelectorAll(".employee-menu").forEach((menu) => menu.classList.add("hidden"));
  });
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-delete-batch]");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    if (button.disabled) return;
    await deleteBatch(button.dataset.deleteBatch, button);
  });
  $("#reportForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await precheckReportImport(event.currentTarget);
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#confirmImportBtn")?.addEventListener("click", async () => {
    try {
      await confirmReportImport();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#cancelImportBtn")?.addEventListener("click", async () => {
    try {
      await cancelReportImport();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#reportForm input[name='file']")?.addEventListener("change", async () => {
    if (state.importPreview?.preview_token) await cancelReportImport();
  });
  $("#peopleForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await upload(event.currentTarget, "/api/import-people", "人员档案");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#importEmployeeBtn")?.addEventListener("click", () => $("#peopleFileInput")?.click());
  $("#peopleFileInput")?.addEventListener("change", () => {
    if ($("#peopleFileInput").files?.length) $("#peopleForm").requestSubmit();
  });
  $("#manualForm").addEventListener("submit", async (event) => {
    try {
      await saveManualLog(event);
    } catch (error) {
      event.preventDefault();
      toast(error.message, true);
    }
  });
  $("#aiConfigForm")?.addEventListener("submit", async (event) => {
    try {
      await saveAiConfig(event);
    } catch (error) {
      event.preventDefault();
      toast(error.message, true);
    }
  });
  $("#aiAnalyzeDateBtn")?.addEventListener("click", async () => {
    try {
      await runAiAnalysis("date");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#aiAnalyzeMissingBtn")?.addEventListener("click", async () => {
    try {
      await runAiAnalysis("missing");
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#manualAiDateBtn")?.addEventListener("click", () => downloadManualAiPackage("date"));
  $("#manualAiMissingBtn")?.addEventListener("click", () => downloadManualAiPackage("missing"));
  $("#manualAiImportBtn")?.addEventListener("click", async () => {
    try {
      await importManualAiResult();
    } catch (error) {
      toast(error.message, true);
    }
  });
  $("#dailyReviewAiBtn")?.addEventListener("click", () => runDailyReviewAiSuggest().catch((error) => toast(error.message, true)));
  $("#dailyReviewSaveBtn")?.addEventListener("click", () => saveDailyReview().catch((error) => toast(error.message, true)));
  $("#dailyReviewRefreshBtn")?.addEventListener("click", () => loadDailyReview().catch((error) => toast(error.message, true)));
  $("#dailyReviewFilterBtn")?.addEventListener("click", () => loadDailyReview().catch((error) => toast(error.message, true)));
  ["#reviewStartDate", "#reviewEndDate", "#reviewPersonFilter", "#reviewProjectFilter", "#reviewStatusFilter", "#reviewTypeFilter"].forEach((selector) => {
    $(selector)?.addEventListener("change", () => loadDailyReview().catch((error) => toast(error.message, true)));
  });
  $("#calendarForm")?.addEventListener("submit", async (event) => {
    try {
      await saveCalendarSetting(event);
    } catch (error) {
      event.preventDefault();
      toast(error.message, true);
    }
  });
  $("#calendarType")?.addEventListener("change", () => {
    const type = $("#calendarType").value;
    const isWorkday = ["manual_workday", "company_extra_workday"].includes(type) ? "1" : "0";
    $("#calendarIsWorkday").value = isWorkday;
    $("#calendarHours").value = isWorkday === "1" ? 8 : 0;
  });
  document.querySelectorAll("[data-calendar-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      state.calendarFilter = button.dataset.calendarFilter || "all";
      renderCalendarRows();
    });
  });
  $("#refreshAttendanceExceptionsBtn")?.addEventListener("click", () => loadAttendanceExceptions().catch((error) => toast(error.message, true)));
  $("#attendanceExceptionPerson")?.addEventListener("input", () => loadAttendanceExceptions().catch((error) => toast(error.message, true)));
  $("#attendanceExceptionType")?.addEventListener("change", () => loadAttendanceExceptions().catch((error) => toast(error.message, true)));
  $("#refreshAttendanceListBtn")?.addEventListener("click", () => loadAttendanceList().catch((error) => toast(error.message, true)));
  $("#addAttendanceRecordBtn")?.addEventListener("click", openAttendanceRecordModal);
  $("#attendanceListPerson")?.addEventListener("input", () => loadAttendanceList().catch((error) => toast(error.message, true)));
  $("#attendanceListType")?.addEventListener("change", () => loadAttendanceList().catch((error) => toast(error.message, true)));
  $("#refreshDataQualityBtn")?.addEventListener("click", () => loadDataQuality().catch((error) => toast(error.message, true)));
  $("#repairDataQualityBtn")?.addEventListener("click", () => repairDataQuality().catch((error) => toast(error.message, true)));
  $("#refreshBtn").addEventListener("click", () => Promise.all([loadSummary(), loadCurrentView()]));
  $("#logoutBtn")?.addEventListener("click", logout);
  $("#filterBtn").addEventListener("click", async () => {
    updateExportHref();
    await loadCurrentView();
  });
  $("#currentDate").addEventListener("change", async () => {
    setSingleDailyDate($("#currentDate").value);
    await loadCurrentDateView();
  });
  $("#todayBtn").addEventListener("click", async () => {
    setSingleDailyDate(todayText());
    await loadCurrentDateView();
  });
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", async () => {
      await switchView(tab.dataset.view);
    });
  });
}

const statusLabels = {
  pending_import: "待导入",
  normal: "已填正常",
  missing_report: "未填日报",
  pending_split: "待确认分配",
  unmatched_project: "项目未匹配",
  invalid_time: "时间异常",
  full_day_leave: "请假",
  partial_leave: "部分请假",
  hourly_leave: "小时请假",
  compensatory_leave: "调休",
  exempt: "免填",
  overtime: "加班",
  manual_entry: "人工补录",
  non_workday_report: "非工作日工时",
  pending_confirmation: "待确认",
  confirmed: "已确认",
};

state.dailyStatusFilter = "pending";
state.currentDailyRows = [];
state.dailyRangeMode = "single";
state.drawerContext = null;
state.manualContext = null;
state.splitContext = null;
state.projectMatchContext = null;
state.timeFixContext = null;

function addDays(dateText, days) {
  const d = new Date(`${dateText || todayText()}T00:00:00`);
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function lunchAdjustedHours(start, end) {
  if (!(start instanceof Date) || !(end instanceof Date) || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) return 0;
  let hours = (end.getTime() - start.getTime()) / 36e5;
  const cursor = new Date(start.getFullYear(), start.getMonth(), start.getDate(), 12, 0, 0);
  while (cursor <= end) {
    const lunchStart = new Date(cursor);
    const lunchEnd = new Date(cursor.getFullYear(), cursor.getMonth(), cursor.getDate(), 13, 30, 0);
    const overlapStart = Math.max(start.getTime(), lunchStart.getTime());
    const overlapEnd = Math.min(end.getTime(), lunchEnd.getTime());
    if (overlapEnd > overlapStart) hours -= (overlapEnd - overlapStart) / 36e5;
    cursor.setDate(cursor.getDate() + 1);
  }
  return Math.round(Math.max(hours, 0) * 100) / 100;
}

function parseOriginalTimeRange(rangeText, fallbackDate = "") {
  const text = String(rangeText || "");
  const matches = [...text.matchAll(/(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2}):(\d{2})/g)];
  const timeOnlyMatches = matches.length >= 2 ? [] : [...text.matchAll(/(\d{1,2}):(\d{2})/g)];
  if (matches.length < 2 && (timeOnlyMatches.length < 2 || !fallbackDate)) return null;
  const toDate = (match) => new Date(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    Number(match[4]),
    Number(match[5]),
    0,
  );
  const toDateWithFallback = (match) => {
    const [year, month, day] = String(fallbackDate).split("-").map(Number);
    return new Date(year, month - 1, day, Number(match[1]), Number(match[2]), 0);
  };
  const start = matches.length >= 2 ? toDate(matches[0]) : toDateWithFallback(timeOnlyMatches[0]);
  const end = matches.length >= 2 ? toDate(matches[1]) : toDateWithFallback(timeOnlyMatches[1]);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return null;
  const sameDay = start.getFullYear() === end.getFullYear()
    && start.getMonth() === end.getMonth()
    && start.getDate() === end.getDate();
  const hours = lunchAdjustedHours(start, end);
  if (!sameDay || hours <= 0) return null;
  const startMinutes = start.getHours() * 60 + start.getMinutes();
  const endMinutes = end.getHours() * 60 + end.getMinutes();
  return {
    hours,
    outsideWorkWindow: startMinutes < 8 * 60 + 30 || endMinutes > 18 * 60,
  };
}

function formatHoursForInput(value) {
  const num = Math.round(Number(value || 0) * 100) / 100;
  return Number.isInteger(num) ? String(num) : String(num);
}

function setDailyDateRange(start, end, mode = "range") {
  const finalStart = start || end || $("#currentDate")?.value || todayText();
  const finalEnd = end || finalStart;
  const orderedStart = finalStart <= finalEnd ? finalStart : finalEnd;
  const orderedEnd = finalStart <= finalEnd ? finalEnd : finalStart;
  state.dailyRangeMode = mode;
  if ($("#startDate")) $("#startDate").value = orderedStart;
  if ($("#endDate")) $("#endDate").value = orderedEnd;
  if ($("#dailyRangeStart")) $("#dailyRangeStart").value = orderedStart;
  if ($("#dailyRangeEnd")) $("#dailyRangeEnd").value = orderedEnd;
  if ($("#currentDate")) $("#currentDate").value = orderedEnd;
  updateExportHref();
}

function setSingleDailyDate(dateText) {
  const day = dateText || todayText();
  setDailyDateRange(day, day, "single");
  if ($("#rangePreset")) $("#rangePreset").value = "custom";
}

function applyRangePreset() {
  const preset = $("#rangePreset")?.value || "this_month";
  const baseDate = todayText();
  const today = new Date(`${baseDate}T00:00:00`);
  const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  let start = "";
  let end = "";
  if (preset === "today") start = end = fmt(today);
  if (preset === "yesterday") {
    const d = new Date(today);
    d.setDate(d.getDate() - 1);
    start = end = fmt(d);
  }
  if (preset === "this_week") {
    const d = new Date(today);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
    start = fmt(d);
    end = fmt(today);
  }
  if (preset === "last_week") {
    const d = new Date(today);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7) - 7);
    start = fmt(d);
    d.setDate(d.getDate() + 6);
    end = fmt(d);
  }
  if (preset === "this_month") {
    start = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-01`;
    end = fmt(today);
  }
  if (preset === "last_month") {
    const d = new Date(today.getFullYear(), today.getMonth(), 0);
    start = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-01`;
    end = fmt(d);
  }
  if (preset === "this_quarter") {
    const month = Math.floor(today.getMonth() / 3) * 3;
    start = fmt(new Date(today.getFullYear(), month, 1));
    end = fmt(today);
  }
  if (preset !== "custom") setDailyDateRange(start, end, "range");
  return { start, end, preset };
}

function updateExportHref() {
  const link = document.querySelector('#globalActions a.button');
  const query = filterQuery();
  if (link) link.href = `/api/export${query ? `?${query}` : ""}`;
  const performanceLink = $("#exportPerformanceScoreBtn");
  if (performanceLink) performanceLink.href = `/api/export-performance-score${query ? `?${query}` : ""}`;
}

async function logout() {
  try {
    await api("/api/logout", { method: "POST" });
  } finally {
    window.location.href = "/login";
  }
}

async function loadLatest() {
  const date = $("#currentDate").value || todayText();
  const params = new URLSearchParams();
  const rangeStart = $("#dailyRangeStart")?.value || $("#startDate")?.value;
  const rangeEnd = $("#dailyRangeEnd")?.value || $("#endDate")?.value;
  if (state.dailyRangeMode === "range" && rangeStart && rangeEnd) {
    params.set("start", rangeStart);
    params.set("end", rangeEnd);
  } else {
    params.set("date", date);
  }
  const payload = await api(`/api/daily-status?${params.toString()}`);
  setDailyDateRange(payload.start || payload.date, payload.end || payload.date, payload.range_mode ? "range" : "single");
  renderDailyProcessing(payload);
}

async function loadCurrentDateView() {
  if (state.view === "home") return loadHome();
  if (state.view === "latest") return loadLatest();
  return loadCurrentView();
}

function renderLatest(payload) {
  renderDailyProcessing(payload);
}

async function loadHome() {
  const date = $("#currentDate").value || todayText();
  const params = new URLSearchParams();
  const rangeStart = $("#dailyRangeStart")?.value || $("#startDate")?.value;
  const rangeEnd = $("#dailyRangeEnd")?.value || $("#endDate")?.value;
  if (state.dailyRangeMode === "range" && rangeStart && rangeEnd) {
    params.set("start", rangeStart);
    params.set("end", rangeEnd);
  } else {
    params.set("date", date);
  }
  const payload = await api(`/api/daily-status?${params.toString()}`);
  $("#currentDate").value = payload.date;
  setDailyDateRange(payload.start || payload.date, payload.end || payload.date, payload.range_mode ? "range" : "single");
  renderHome(payload);
}

function renderHomeMetric(label, value, note, tone = "") {
  return `<div class="home-metric-card ${tone}">
    <span>${escapeHtml(label)}</span>
    <strong>${escapeHtml(value ?? 0)}</strong>
    <small>${escapeHtml(note || "")}</small>
  </div>`;
}

function renderHome(payload) {
  const rows = payload.rows || [];
  const metrics = payload.metrics || {};
  const hasImport = Boolean(payload.has_import);
  const expectedRows = rows.filter((row) => Number(row.final_expected_hours || 0) > 0);
  const pendingRows = rows.filter((row) => !dailyRowCompleted(row, hasImport) && !noReportRequired(row));
  const projectIssues = Number(metrics.pending_split || 0) + Number(metrics.unmatched_project || 0);
  const timeIssues = Number(metrics.invalid_time || 0);
  const homeMetaText = hasImport
    ? `${payload.start || payload.date} 至 ${payload.end || payload.date} · 已导入日报 · 最新导入 ${payload.latest_import_time || "-"}`
    : `${payload.start || payload.date} 至 ${payload.end || payload.date} · 日报文件尚未导入，先导入后再判断未填日报`;
  const homeMeta = $("#homeMeta");
  if (homeMeta) homeMeta.textContent = homeMetaText;
  if (state.view === "home") $("#dateRange").textContent = homeMetaText;
  $("#homeMetrics").innerHTML = [
    renderHomeMetric("导入状态", hasImport ? "已导入" : "待导入", hasImport ? "可以处理异常" : "不要判定未填", hasImport ? "ok" : "warn"),
    renderHomeMetric("应填人数", metrics.expected || expectedRows.length, "按工作日历和人员规则计算"),
    renderHomeMetric("已填人数", metrics.filled || 0, "含有效工时分配", "ok"),
    renderHomeMetric("未填日报", hasImport ? metrics.missing || 0 : 0, hasImport ? "导入后仍无日报" : "待导入时不显示未填", "warn"),
    renderHomeMetric("项目待处理", projectIssues, "项目待分配或未匹配", "warn"),
    renderHomeMetric("时间异常", timeIssues, "原始时间需处理", "danger"),
    renderHomeMetric("请假/调休/免填", metrics.leave || 0, "不计未填", "ok"),
  ].join("");
  const noReportRequiredCount = rows.filter((row) => noReportRequired(row)).length;
  const completedCount = hasImport ? rows.filter((row) => dailyRowCompleted(row, hasImport) && !noReportRequired(row)).length : 0;
  const statusDonutRows = hasImport
    ? [
        { label: "已完成", value: completedCount },
        { label: "未填日报", value: Number(metrics.missing || 0) },
        { label: "项目待确认", value: Number(metrics.pending_split || 0) },
        { label: "项目未识别", value: Number(metrics.unmatched_project || 0) },
        { label: "时间异常", value: timeIssues },
        { label: "无需填报/请假", value: noReportRequiredCount },
      ]
    : [
        { label: "待导入日报", value: expectedRows.length },
        { label: "无需填报/请假", value: noReportRequiredCount },
      ];
  $("#homeStatusDonut").innerHTML = renderDonutChart(
    statusDonutRows,
    `${rows.length}`,
    "人天",
  );
  const projectPeople = payload.project_people || {};
  $("#homeProjectBars").innerHTML = renderComparisonBars((projectPeople.projects || []).map((row) => ({
    label: row.project_name,
    actual: Number(row.actual_hours || 0),
    standard: Number(row.standard_hours || 0),
    diff: Number(row.diff_hours || 0),
    sub: `${row.people_count || 0}人 · 最近 ${row.last_date || "-"}`,
  })), { limit: (projectPeople.projects || []).length || 1 });
  $("#homeExceptionCards").innerHTML = [
    ["missing", "未填日报", hasImport ? metrics.missing || 0 : 0, "导入后仍无日报"],
    ["time", "时间异常", timeIssues, "超出 08:30-18:00 或无法识别"],
    ["project", "项目待确认", metrics.pending_split || 0, "多项目工时需确认"],
    ["project", "项目未识别", metrics.unmatched_project || 0, "需维护项目或别名"],
  ].map(([filter, label, value, note]) => `<button class="exception-mini-card" type="button" data-home-exception="${escapeHtml(filter)}">
    <span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong><small>${escapeHtml(note)}</small>
  </button>`).join("");
  $("#homeExceptionCards").querySelectorAll("[data-home-exception]").forEach((button) => {
    button.onclick = async () => {
      state.dailyStatusFilter = button.dataset.homeException || "pending";
      await switchView("latest");
      $("#dailyStatusFilters")?.scrollIntoView({ behavior: "smooth", block: "start" });
    };
  });
  renderHomeProjectPeople(payload.project_people || {});
  const todoRows = hasImport ? pendingRows : expectedRows;
  const todoLimit = 12;
  const visible = state.homeTodoShowAll ? todoRows : todoRows.slice(0, todoLimit);
  const hiddenTodoCount = Math.max(todoRows.length - visible.length, 0);
  $("#homeTodoRows").innerHTML = visible.length
    ? visible.map((row) => {
        const action = dailyPrimaryAction(row, hasImport);
        return `<div class="home-todo-row">
          <div>
            <strong>${escapeHtml(row.person_name)}</strong>
            <span>${escapeHtml(row.department || row.group_name || row.position || "-")}</span>
          </div>
          <b>${escapeHtml(dailyIssueText(row, hasImport))}</b>
          <small>${Number(row.allocated_hours || 0).toFixed(1)} / ${Number(row.final_expected_hours || 0).toFixed(1)}h</small>
          <button class="small ${action.primary ? "" : "ghost"}" type="button" data-home-action="${escapeHtml(action.action)}" data-employee-id="${escapeHtml(row.employee_id)}">${escapeHtml(action.label)}</button>
        </div>`;
      }).join("") + (hiddenTodoCount
        ? `<div class="review-more-bar">还有 ${hiddenTodoCount} 条待处理未显示，点击展开全部。<button type="button" class="ghost small-btn" data-home-todo-show-all>展开全部</button></div>`
        : "")
    : `<div class="empty-panel">今日暂无待处理事项。</div>`;
  $("#homeRuleRows").innerHTML = [
    ["工作日历", payload.calendar?.is_workday ? "今天是工作日" : "今天是非工作日", `${payload.calendar?.calendar_type || "-"} · 基础 ${Number(payload.calendar?.base_expected_hours || 0).toFixed(1)}h`],
    ["待导入规则", hasImport ? "已进入填报判断" : "未导入时只显示待导入", "未导入不得显示未填日报"],
    ["非工作日日报", `${metrics.non_workday_report || 0} 人`, "正常统计工时，不自动判超额"],
    ["待处理合计", pendingRows.length, "未填、项目待确认和时间异常"],
  ].map(([label, value, note]) => `<div class="home-rule-row"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong><small>${escapeHtml(note)}</small></div>`).join("");
  $("#homeTodoRows").querySelectorAll("[data-home-action]").forEach((button) => {
    button.onclick = async () => {
      const row = rows.find((item) => String(item.employee_id) === button.dataset.employeeId);
      await handleDailyMainAction(row, button.dataset.homeAction);
    };
  });
  $("#homeTodoRows").querySelector("[data-home-todo-show-all]")?.addEventListener("click", () => {
    state.homeTodoShowAll = true;
    renderHome(payload);
  });
}

function renderHomeProjectPeople(payload) {
  state.homeProjectPeople = payload || {};
  const summary = payload.summary || {};
  const view = state.homeInvestView || "project";
  const start = payload.start || "";
  const end = payload.end || start;
  $("#homeProjectPeopleSummary").innerHTML = [
    renderHomeMetric("统计范围", start && end ? `${start} 至 ${end}` : "-", "跟随当前日期筛选"),
    renderHomeMetric("项目 / 人员", `${summary.project_count || 0} / ${summary.person_count || 0}`, "当前有投入或应填人员"),
    renderHomeMetric("真实工时", hoursWithDays(summary.actual_hours || 0), "员工日报填写后确认"),
    renderHomeMetric("标准分摊工时", hoursWithDays(summary.standard_hours || 0), "应填工时按项目比例分摊", "ok"),
    renderHomeMetric("差异", hoursWithDays(summary.diff_hours || 0, true), "真实 - 标准分摊", Number(summary.diff_hours || 0) < 0 ? "danger" : "warn"),
  ].join("");
  document.querySelectorAll("[data-home-invest-view]").forEach((button) => {
    button.classList.toggle("active", button.dataset.homeInvestView === view);
    button.onclick = () => {
      state.homeInvestView = button.dataset.homeInvestView || "project";
      renderHomeProjectPeople(state.homeProjectPeople || {});
    };
  });
  const defaultPeriod = (payload.dates || []).length > 10 ? "week" : "day";
  const periodView = state.homePeriodView || defaultPeriod;
  document.querySelectorAll("[data-home-period-view]").forEach((button) => {
    button.classList.toggle("active", button.dataset.homePeriodView === periodView);
    button.onclick = () => {
      state.homePeriodView = button.dataset.homePeriodView || "";
      renderHomeProjectPeople(state.homeProjectPeople || {});
    };
  });
  renderHomeDynamicMatrix(payload, view);
}

function renderHomeDynamicMatrix(payload, view) {
  const target = $("#homeProjectPeopleCards");
  if (!target) return;
  const dates = payload.dates || [];
  const entries = payload.daily_entries || [];
  if (!dates.length) {
    target.innerHTML = `<div class="empty-panel">当前范围暂无日期数据</div>`;
    return;
  }
  const groupKey = view === "person" ? "person_name" : "project_name";
  const cellKey = view === "person" ? "project_name" : "person_name";
  const groups = (view === "person" ? payload.people || [] : payload.projects || [])
    .map((row) => row[groupKey])
    .filter(Boolean);
  if (!groups.length) {
    target.innerHTML = `<div class="empty-panel">当前范围暂无${view === "person" ? "人员" : "项目"}投入数据</div>`;
    return;
  }
  const defaultPeriod = dates.length > 10 ? "week" : "day";
  const periodView = state.homePeriodView || defaultPeriod;
  const useWeeks = periodView === "week";
  const periods = useWeeks
    ? Array.from({ length: Math.ceil(dates.length / 7) }, (_, index) => {
        const items = dates.slice(index * 7, index * 7 + 7);
        const first = items[0] || {};
        const last = items[items.length - 1] || first;
        return {
          key: `week-${index + 1}`,
          label: `第${index + 1}周`,
          sub: `${first.label || first.date || ""}-${last.label || last.date || ""}`,
          dates: new Set(items.map((item) => item.date)),
        };
      })
    : dates.map((item) => ({
        key: item.date,
        label: item.label || item.date,
        sub: "",
        dates: new Set([item.date]),
      }));
  const dateToPeriod = new Map();
  periods.forEach((period) => {
    period.dates.forEach((date) => dateToPeriod.set(date, period.key));
  });
  const matrix = new Map();
  const entriesByGroup = new Map();
  entries.forEach((row) => {
    const group = row[groupKey] || "-";
    const periodKey = dateToPeriod.get(row.date || "") || row.date || "";
    const key = `${group}|||${periodKey}`;
    const list = matrix.get(key) || [];
    list.push(row);
    matrix.set(key, list);
    const groupList = entriesByGroup.get(group) || [];
    groupList.push(row);
    entriesByGroup.set(group, groupList);
  });
  const minWidth = Math.max(920, 128 + periods.length * (useWeeks ? 170 : 132) + 120);
  target.innerHTML = `<table class="dynamic-matrix ${useWeeks ? "period-week" : "period-day"}" style="--dynamic-matrix-min-width:${minWidth}px">
    <thead>
      <tr>
        <th class="dynamic-sticky">${view === "person" ? "人员" : "项目"}</th>
        ${periods.map((item) => `<th>${escapeHtml(item.label)}${item.sub ? `<small>${escapeHtml(item.sub)}</small>` : ""}</th>`).join("")}
        <th>期间汇总</th>
      </tr>
    </thead>
    <tbody>
      ${groups.map((group) => {
        const groupEntries = entriesByGroup.get(group) || [];
        const actual = groupEntries.reduce((sum, row) => sum + Number(row.actual_hours || 0), 0);
        const standard = groupEntries.reduce((sum, row) => sum + Number(row.standard_hours || 0), 0);
        return `<tr>
          <td class="dynamic-sticky"><strong>${escapeHtml(group)}</strong></td>
          ${periods.map((item) => {
            const sourceRows = matrix.get(`${group}|||${item.key}`) || [];
            const aggregate = new Map();
            sourceRows.forEach((row) => {
              const name = row[cellKey] || "-";
              const current = aggregate.get(name) || { name, actual_hours: 0, standard_hours: 0 };
              current.actual_hours += Number(row.actual_hours || 0);
              current.standard_hours += Number(row.standard_hours || 0);
              aggregate.set(name, current);
            });
            const allCellRows = [...aggregate.values()]
              .sort((a, b) => Number(b.actual_hours || b.standard_hours || 0) - Number(a.actual_hours || a.standard_hours || 0));
            const cellRows = allCellRows.slice(0, 3);
            const hiddenRows = allCellRows.slice(3);
            if (!cellRows.length) return `<td class="dynamic-empty">${useWeeks ? "本周无投入" : "无投入"}</td>`;
            const cellDetail = allCellRows
              .map((row) => `${row.name || "-"} ${Number(row.actual_hours || row.standard_hours || 0).toFixed(1)}h`)
              .join("\n");
            return `<td title="${escapeHtml(cellDetail)}">
              ${cellRows.map((row) => {
                const hours = Number(row.actual_hours || row.standard_hours || 0);
                const tooltip = `${row.name || "-"} ${hours.toFixed(1)}h`;
                return `<span class="dynamic-pill" title="${escapeHtml(tooltip)}" data-tooltip="${escapeHtml(tooltip)}">${escapeHtml(row.name || "-")} <b>${escapeHtml(hours.toFixed(1))}h</b></span>`;
              }).join("")}
              ${hiddenRows.length ? `<details class="dynamic-more-details">
                <summary title="${escapeHtml(hiddenRows.map((row) => `${row.name || "-"} ${Number(row.actual_hours || row.standard_hours || 0).toFixed(1)}h`).join("\n"))}" data-tooltip="${escapeHtml(hiddenRows.map((row) => `${row.name || "-"} ${Number(row.actual_hours || row.standard_hours || 0).toFixed(1)}h`).join("\n"))}">+${hiddenRows.length}${view === "person" ? "\u9879\u76ee" : "\u4eba"}</summary>
                <div class="dynamic-more-list">
                  ${hiddenRows.map((row) => {
                    const hours = Number(row.actual_hours || row.standard_hours || 0);
                    const tooltip = `${row.name || "-"} ${hours.toFixed(1)}h`;
                    return `<span class="dynamic-pill" title="${escapeHtml(tooltip)}" data-tooltip="${escapeHtml(tooltip)}">${escapeHtml(row.name || "-")} <b>${escapeHtml(hours.toFixed(1))}h</b></span>`;
                  }).join("")}
                </div>
              </details>` : ""}
            </td>`;
          }).join("")}
          <td class="dynamic-total"><strong>${escapeHtml(actual.toFixed(1))}h</strong><small>标准 ${escapeHtml(standard.toFixed(1))}h</small></td>
        </tr>`;
      }).join("")}
    </tbody>
  </table>`;
}

function metricCard(key, label, value) {
  const active = state.dailyStatusFilter === key ? " active" : "";
  return `<button type="button" class="status-filter${active}" data-status-filter="${escapeHtml(key)}"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value || 0)}</strong></button>`;
}

function dailyMainGroup(row, hasImport) {
  const imported = dailyRowHasImport(row, hasImport);
  if (!imported && Number(row.final_expected_hours || 0) > 0) return "pending_import";
  if (noReportRequired(row)) return "noneed";
  if (dailyRowCompleted(row, imported)) return "completed";
  if (row.report_status === "missing_report") return "missing";
  if (row.report_status === "unmatched_project" || row.report_status === "pending_split") return "project";
  if (row.report_status === "invalid_time") return "time";
  return "pending";
}

function dailyGroupLabel(group) {
  const labels = {
    pending_import: "待导入",
    missing: "未填日报",
    project: "项目待处理",
    time: "时间异常",
    noneed: "无需填报",
    completed: "已完成",
    pending: "待处理",
  };
  return labels[group] || "待处理";
}

function dailyIssueGroupCount(rows, hasImport, group) {
  return rows.filter((row) => dailyMainGroup(row, hasImport) === group).length;
}

function dailyRowHasImport(row, fallback = false) {
  if (row && Object.prototype.hasOwnProperty.call(row, "has_import_batch")) {
    return Boolean(Number(row.has_import_batch || 0));
  }
  return Boolean(fallback);
}

function noReportRequired(row) {
  return Number(row.final_expected_hours || 0) <= 0 && !["pending_import", "invalid_time", "unmatched_project", "pending_split"].includes(row.report_status);
}

function dailyNeedsEightHourReview(row, hasImport) {
  return false;
}

function dailyRowCompleted(row, hasImport) {
  const imported = dailyRowHasImport(row, hasImport);
  if (!imported && Number(row.final_expected_hours || 0) > 0) return false;
  if (noReportRequired(row)) return true;
  if (["pending_import", "missing_report", "pending_split", "unmatched_project", "invalid_time"].includes(row.report_status)) return false;
  return Boolean(Number(row.has_report || 0)) || Number(row.allocated_hours || 0) > 0;
}

function dailyIssueText(row, hasImport) {
  const imported = dailyRowHasImport(row, hasImport);
  if (!imported && Number(row.final_expected_hours || 0) > 0) return "待导入";
  const map = {
    missing_report: "未填日报",
  pending_split: "待确认分配",
    unmatched_project: "项目未匹配",
    invalid_time: "时间异常",
  };
  if (map[row.report_status]) return map[row.report_status];
  if (noReportRequired(row)) return statusLabels[row.report_status] || "无需填报";
  if (dailyRowCompleted(row, imported)) return "已完成";
  return statusLabels[row.report_status] || row.report_status || "-";
}

function dailyPrimaryAction(row, hasImport) {
  const imported = dailyRowHasImport(row, hasImport);
  const map = {
    missing_report: { label: "处理", action: "missing", primary: true },
    pending_split: { label: "确认分配", action: "split", primary: true },
    unmatched_project: { label: "匹配项目", action: "match", primary: true },
    invalid_time: { label: "确认时间", action: "time", primary: true },
  };
  if (map[row.report_status]) return map[row.report_status];
  if (!imported && Number(row.final_expected_hours || 0) > 0) return { label: "导入日报", action: "import", primary: true };
  if (dailyRowCompleted(row, imported)) return { label: "查看详情", action: "detail", primary: false };
  return { label: "查看", action: "detail", primary: false };
}

function dailyRuleInfo(row, hasImport) {
  const imported = dailyRowHasImport(row, hasImport);
  const finalExpected = Number(row.final_expected_hours || 0);
  const allocated = Number(row.allocated_hours || 0);
  const detected = Number(row.detected_hours || 0);
  const missing = dailyMissingHours(row, finalExpected, allocated);
  const status = row.report_status || "";
  if (!imported && finalExpected > 0) {
    return {
      title: "待导入",
      reason: "当前日期范围内尚未导入日报文件，系统只能按工作日历和人员规则计算应填，不能判定未填日报。",
      recommend: "先进入日报导入完成预检和确认导入。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (status === "missing_report") {
    return {
      title: "未填日报",
      reason: `该人员最终应填 ${formatHours(finalExpected)}，导入后未发现原始日报或有效项目工时。`,
      recommend: "确认是否请假/调休/免填；否则进行手动补录。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (status === "pending_split") {
    return {
      title: "项目待处理",
      reason: "原始日报包含多个项目或重叠时间，需要确认项目投入结构。",
      recommend: "确认当前项目分配，或按实际情况调整项目工时。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (status === "unmatched_project") {
    return {
      title: "项目待处理",
      reason: "原始项目名称没有匹配到标准项目或项目别名。",
      recommend: "选择标准项目，必要时保存为项目别名。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (status === "invalid_time") {
    return {
      title: "时间异常",
      reason: "原始日报时间超出 08:30-18:00、为空、无法识别，或结束时间早于开始时间。",
      recommend: "能计算的时间可直接按系统计算工时确认；无法计算时再手动填写项目和工时。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (noReportRequired(row)) {
    return {
      title: "无需填报",
      reason: "该日期按工作日历、人员规则或考勤例外计算后最终应填为0。",
      recommend: "如人员当天实际有工作，可保留工时统计；否则无需处理。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  if (dailyRowCompleted(row, imported)) {
    return {
      title: "已完成",
      reason: `最终应填 ${formatHours(finalExpected)}，当前有效项目工时 ${formatHours(allocated)}。`,
      recommend: detected && Math.abs(detected - allocated) > 0.01 ? "原始日报和项目分配存在差异，可按需查看明细。" : "无需处理。",
      action: dailyPrimaryAction(row, hasImport),
    };
  }
  return {
    title: statusLabels[status] || status || "待处理",
    reason: "该记录需要进一步查看原始日报、项目工时或异常记录。",
    recommend: "打开详情后按实际情况处理。",
    action: dailyPrimaryAction(row, hasImport),
  };
}

function formatHours(value) {
  const num = Number(value || 0);
  return `${num.toFixed(2)}h`;
}

function dailyAuditNumbers(row) {
  const base = Number(row.base_expected_hours || row.expected_hours || 0);
  const leave = Number(row.leave_hours || 0);
  const exemption = Number(row.exemption_hours || 0);
  const overtime = Number(row.overtime_hours || 0);
  const finalExpected = Number(row.final_expected_hours || 0);
  const detected = Number(row.detected_hours || 0);
  const allocated = Number(row.allocated_hours || 0);
  const missing = dailyMissingHours(row, finalExpected, allocated);
  return { base, leave, exemption, overtime, finalExpected, detected, allocated, missing };
}

function dailyMissingHours(row, finalExpected = 0, allocated = 0) {
  if (row && Object.prototype.hasOwnProperty.call(row, "missing_hours")) {
    return Math.max(Number(row.missing_hours || 0), 0);
  }
  return Math.max(Number(finalExpected || 0) - Number(allocated || 0), 0);
}

function renderDailyAuditSummary(rows, hasImport) {
  const totals = rows.reduce((acc, row) => {
    const n = dailyAuditNumbers(row);
    acc.base += n.base;
    acc.leave += n.leave;
    acc.exemption += n.exemption;
    acc.overtime += n.overtime;
    acc.expected += n.finalExpected;
    acc.detected += n.detected;
    acc.allocated += n.allocated;
    acc.missing += n.missing;
    if (dailyMainGroup(row, hasImport) !== "completed" && dailyMainGroup(row, hasImport) !== "noneed") acc.pending += 1;
    return acc;
  }, { base: 0, leave: 0, exemption: 0, overtime: 0, expected: 0, detected: 0, allocated: 0, missing: 0, pending: 0 });
  $("#dailyAuditSummary").innerHTML = [
    ["基础应填", formatHours(totals.base)],
    ["考勤例外", formatHours(totals.leave + totals.exemption)],
    ["加班增加", formatHours(totals.overtime)],
    ["最终应填", formatHours(totals.expected)],
    ["日报实填", formatHours(totals.detected)],
    ["项目分配", formatHours(totals.allocated)],
    ["待处理缺口", formatHours(totals.missing)],
    ["待处理人数", totals.pending],
  ].map(([label, value]) => `<span class="audit-chip"><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></span>`).join("");
}

function renderExpectedChain(row) {
  const n = dailyAuditNumbers(row);
  const exception = n.leave + n.exemption;
  const exceptionText = exception > 0 ? ` - ${formatHours(exception)}例外` : "";
  const overtimeText = n.overtime > 0 ? ` + ${formatHours(n.overtime)}加班` : "";
  return `<div class="audit-chain"><strong>${formatHours(n.finalExpected)}</strong><span>${formatHours(n.base)}基础${escapeHtml(exceptionText)}${escapeHtml(overtimeText)}</span></div>`;
}

function renderActualChain(row) {
  const n = dailyAuditNumbers(row);
  const standard = Number(row.standard_hours || 0);
  return `<div class="audit-chain"><strong>${formatHours(n.detected)}</strong><span>真实项目 ${formatHours(n.allocated)} / 标准 ${formatHours(standard)}</span></div>`;
}

function openDailyImport() {
  switchView("dailyImport");
}

async function openAttendanceListFromDaily() {
  await switchView("systemSettings");
  await loadAttendanceList();
  const panel = $("#attendanceListRows")?.closest(".attendance-list-panel");
  panel?.scrollIntoView({ behavior: "smooth", block: "start" });
  $("#attendanceListPerson")?.focus();
}

function openAttendanceRecordModal() {
  openSpecialModal({
    manual_entry: true,
    work_date: $("#currentDate")?.value || $("#dailyRangeEnd")?.value || todayText(),
    exception_type: "overtime",
    source_type: "manual",
  });
}

function dailyDetailContext(detail, row = {}) {
  const status = detail?.status || {};
  return {
    employee_id: status.employee_id || row.employee_id || "",
    person_name: status.person_name || row.person_name || "",
    work_date: status.work_date || row.work_date || $("#currentDate")?.value || "",
  };
}

function openMissingActionModal(row) {
  if (!row) return;
  state.missingActionRow = row;
  $("#missingActionEmployeeId").value = row.employee_id || "";
  $("#missingActionPersonName").value = row.person_name || "";
  $("#missingActionDate").value = row.work_date || $("#currentDate").value;
  $("#missingActionInfo").textContent = `${row.person_name} · ${row.work_date} · 应填 ${Number(row.final_expected_hours || 0).toFixed(2)}h`;
  openModal("missingActionModal");
}

async function handleDailyMainAction(row, action, options = {}) {
  if (!row) return;
  if (action === "import") return openDailyImport();
  if (action === "missing") return openMissingActionModal(row);
  if (action === "manual") return openManualModal(row);
  if (action === "detail") {
    if ($("#dailyWorkbenchBody") && state.view === "latest") return selectDailyWorkbenchRow(row);
    return openPersonDrawer(row.employee_id, row.work_date);
  }
  const detail = await api(`/api/daily-person-detail?date=${encodeURIComponent(row.work_date)}&employee_id=${encodeURIComponent(row.employee_id)}`);
  const context = dailyDetailContext(detail, row);
  if (action === "split") {
    const allocation = (detail.allocations || []).find((item) =>
      String(item.project_name || "").includes("、")
      || item.allocation_method === "average"
      || String(item.allocation_status || "") !== "confirmed"
    );
    const needsManualSplit = allocation && String(allocation.project_name || "").includes("、");
    if (needsManualSplit) return openSplitModal({ ...allocation, ...context });
    if (allocation) return confirmDefaultAllocation(row, context, options);
    return openPersonDrawer(row.employee_id, row.work_date);
  }
  if (action === "match") {
    const raw = (detail.raw_reports || []).find((item) => item.original_project_name);
    return raw ? openProjectMatchModal(raw.id, raw.original_project_name, context) : openPersonDrawer(row.employee_id, row.work_date);
  }
  if (action === "time") {
    const raw = (detail.raw_reports || [])[0];
    return raw ? openTimeFixModal({ ...raw, ...context }) : openPersonDrawer(row.employee_id, row.work_date);
  }
}

async function runDailyProcessingAction(button, action, handler, options = {}) {
  const shouldPinLatest = Boolean(options.keepDailyProcessing || (state.view === "latest" && action !== "import"));
  if (button?.dataset?.busy === "1") return;
  if (button) {
    button.dataset.busy = "1";
    button.disabled = true;
  }
  try {
    await handler({ keepDailyProcessing: shouldPinLatest });
  } finally {
    if (button) {
      button.disabled = false;
      delete button.dataset.busy;
    }
    if (shouldPinLatest && state.view !== "latest") {
      await switchView("latest");
    }
  }
}

function renderDailyWorkbenchEmpty(message = "点击左侧人员后在这里处理。") {
  if (!$("#dailyWorkbenchBody")) return;
  $("#dailyWorkbenchTitle").textContent = "选择人员";
  $("#dailyWorkbenchSubTitle").textContent = message;
  $("#dailyWorkbenchBody").innerHTML = `<div class="empty-text">${escapeHtml(message)}</div>`;
}

function renderDailyWorkbenchLoading(row) {
  if (!$("#dailyWorkbenchBody")) return;
  $("#dailyWorkbenchTitle").textContent = `${row.person_name || ""} · ${row.work_date || ""}`;
  $("#dailyWorkbenchSubTitle").textContent = "正在加载处理信息";
  $("#dailyWorkbenchBody").innerHTML = `<div class="empty-text">正在加载...</div>`;
}

async function selectDailyWorkbenchRow(row) {
  if (!row || !$("#dailyWorkbenchBody")) return;
  state.selectedDailyRowKey = `${row.employee_id || ""}|${row.work_date || ""}`;
  renderDailyWorkbenchLoading(row);
  const payload = await api(`/api/daily-person-detail?date=${encodeURIComponent(row.work_date)}&employee_id=${encodeURIComponent(row.employee_id)}`);
  renderDailyWorkbenchDetail(payload, row);
  document.querySelectorAll("[data-open-person]").forEach((tr) => {
    tr.classList.toggle("selected", tr.dataset.openPerson === String(row.employee_id) && tr.dataset.date === String(row.work_date));
  });
}

function renderDailyWorkbenchDetail(payload, sourceRow = {}) {
  if (!$("#dailyWorkbenchBody")) return;
  const status = payload.status || sourceRow || {};
  const hasImport = dailyRowHasImport(status, Boolean(status.has_import_batch));
  const rule = dailyRuleInfo(status, hasImport);
  const action = rule.action || dailyPrimaryAction(status, hasImport);
  const issue = rule.title || dailyIssueText(status, hasImport);
  $("#dailyWorkbenchTitle").textContent = `${status.person_name || sourceRow.person_name || "-"} · ${status.work_date || sourceRow.work_date || ""}`;
  $("#dailyWorkbenchSubTitle").textContent = `${status.department || status.group_name || status.position || "-"} · ${issue}`;
  const actionHtml = action.action !== "detail"
    ? `<button type="button" data-workbench-action="${escapeHtml(action.action)}">${escapeHtml(action.label)}</button>`
    : "";
  const allocationHtml = (payload.allocations || []).length
    ? payload.allocations.map((al) => `<div class="workbench-row">
        <strong>${escapeHtml(al.project_name || "-")}</strong>
        <b>${Number(al.allocated_hours || 0).toFixed(2)}h</b>
        <span>${escapeHtml(al.work_content || "-")}</span>
        <small>${escapeHtml(al.allocation_method || al.source_type || "-")}</small>
        <button class="small ghost" type="button" data-workbench-adjust="${al.id}">调整</button>
      </div>`).join("")
    : `<div class="empty-text">暂无项目工时</div>`;
  const standardAllocations = payload.standard_allocations || [];
  const actualAllocations = payload.allocations || [];
  const actualTotalForStandard = actualAllocations.reduce((sum, al) => sum + Number(al.allocated_hours || 0), 0);
  const finalExpectedForStandard = Number(status.final_expected_hours || 0);
  const hasPendingAllocation = actualAllocations.some((al) => String(al.allocation_status || "") !== "confirmed");
  const standardPreviewHtml = actualAllocations.length && finalExpectedForStandard > 0 && actualTotalForStandard > 0
    ? `<div class="empty-text">${hasPendingAllocation ? "项目分配待确认，确认后将按以下比例生成标准工时。" : "标准工时尚未生成，可重建派生数据后刷新。"}</div>` + actualAllocations.map((al) => {
        const actualHours = Number(al.allocated_hours || 0);
        const ratio = actualHours / actualTotalForStandard;
        const estimated = finalExpectedForStandard * ratio;
        return `<div class="workbench-row muted-row">
          <strong>${escapeHtml(al.project_name || "-")}</strong>
          <b>${estimated.toFixed(2)}h</b>
          <span>真实 ${actualHours.toFixed(2)}h</span>
          <small>预计占比 ${(ratio * 100).toFixed(1)}%</small>
        </div>`;
      }).join("")
    : `<div class="empty-text">暂无真实项目工时，不能生成标准工时分摊；请先补录真实工时或录入考勤例外。</div>`;
  const standardAllocationHtml = standardAllocations.length
    ? standardAllocations.map((al) => `<div class="workbench-row">
        <strong>${escapeHtml(al.project_name || "-")}</strong>
        <b>${Number(al.standard_hours || 0).toFixed(2)}h</b>
        <span>真实 ${Number(al.actual_hours || 0).toFixed(2)}h</span>
        <small>占比 ${Number((al.actual_ratio || 0) * 100).toFixed(1)}%</small>
      </div>`).join("")
    : standardPreviewHtml;
  const specialHtml = (payload.special_situations || []).length
    ? payload.special_situations.map((item) => `<div class="workbench-row">
        <strong>${escapeHtml(specialTypeLabel(item.exception_type))}</strong>
        <b>${Number(item.hours || 0).toFixed(2)}h</b>
        <span>${escapeHtml(item.reason || "-")}</span>
        <small>${escapeHtml(item.remark || "-")}</small>
        <button class="small ghost" type="button" data-workbench-edit-special="${item.id}">修改</button>
      </div>`).join("")
    : `<div class="empty-text">暂无考勤例外</div>`;
  const rawHtml = (payload.raw_reports || []).length
    ? payload.raw_reports.map((rr) => `<div class="raw-card">
        <strong>${escapeHtml(rr.original_project_name || "-")}</strong>
        <span>${escapeHtml(rr.original_time_range || "-")}</span>
        <p>${escapeHtml(rr.original_content || "")}</p>
      </div>`).join("")
    : `<div class="empty-text">暂无原始日报</div>`;
  const anomalyHtml = (payload.anomalies || []).length
    ? payload.anomalies.map((item) => `<div class="mini-row"><strong>${escapeHtml(item.issue || "-")}</strong><span>${escapeHtml(item.target || "")}</span></div>`).join("")
    : `<div class="empty-text">暂无待处理异常</div>`;
  const historyHtml = (payload.adjustment_history || []).length
    ? payload.adjustment_history.slice(0, 6).map((item) => `<div class="mini-row">
        <strong>${escapeHtml(item.adjustment_reason || "工时调整")}</strong>
        <span>${escapeHtml(item.created_at || "-")} · ${escapeHtml(item.operator || "system")}</span>
      </div>`).join("")
    : `<div class="empty-text">暂无处理记录</div>`;
  $("#dailyWorkbenchBody").innerHTML = `
    <div class="workbench-metrics">
      <span><small>应填</small><strong>${formatHours(status.final_expected_hours || 0)}</strong></span>
      <span><small>真实</small><strong>${formatHours(status.allocated_hours || 0)}</strong></span>
      <span><small>标准</small><strong>${formatHours(status.standard_hours || 0)}</strong></span>
      <span><small>缺口</small><strong>${formatHours(status.missing_hours || 0)}</strong></span>
      <span><small>状态</small><strong>${escapeHtml(issue)}</strong></span>
    </div>
    <div class="workbench-decision">
      <span>问题原因</span>
      <strong>${escapeHtml(rule.reason || "-")}</strong>
      <span>推荐处理</span>
      <strong>${escapeHtml(rule.recommend || "-")}</strong>
    </div>
    <div class="drawer-actions">${actionHtml}</div>
    <div class="workbench-section"><h4>真实项目工时</h4>${allocationHtml}</div>
    <div class="workbench-section"><h4>标准工时分摊</h4>${standardAllocationHtml}</div>
    <div class="workbench-section"><h4>考勤例外</h4>${specialHtml}</div>
    <div class="workbench-section"><h4>待处理问题</h4>${anomalyHtml}</div>
    <div class="workbench-section"><h4>处理记录</h4>${historyHtml}</div>
    <div class="workbench-section"><h4>原始日报</h4>${rawHtml}</div>
  `;
  $("#dailyWorkbenchBody").querySelectorAll("[data-workbench-action]").forEach((button) => {
    button.onclick = (event) => {
      event.preventDefault();
      event.stopPropagation();
      runDailyProcessingAction(
        button,
        button.dataset.workbenchAction,
        (options) => handleDailyMainAction(status, button.dataset.workbenchAction, { ...options, keepDailyProcessing: true }),
        { keepDailyProcessing: true },
      ).catch((error) => toast(error.message, true));
    };
  });
  $("#dailyWorkbenchBody").querySelector("[data-workbench-special]")?.addEventListener("click", () => openSpecialModal(status));
  $("#dailyWorkbenchBody").querySelectorAll("[data-workbench-adjust]").forEach((button) => {
    button.onclick = () => {
      const allocation = (payload.allocations || []).find((item) => String(item.id) === button.dataset.workbenchAdjust);
      openAllocationAdjustModal(allocation, status);
    };
  });
  $("#dailyWorkbenchBody").querySelectorAll("[data-workbench-edit-special]").forEach((button) => {
    button.onclick = () => {
      const item = (payload.special_situations || []).find((row) => String(row.id) === button.dataset.workbenchEditSpecial);
      openSpecialModal({ ...status, ...item });
    };
  });
}

function specialTypeLabel(type) {
  return statusLabels[type] || {
    full_day_leave: "请假",
    partial_leave: "部分请假",
    hourly_leave: "小时请假",
    compensatory_leave: "调休",
    exempt: "免填",
    overtime: "加班",
  }[type] || "考勤例外";
}

function renderDailyProcessingSimple(payload) {
  state.currentDailyRows = payload.rows || [];
  const hasImport = Boolean(payload.has_import);
  const rows = state.currentDailyRows;
  const rangeMode = Boolean(payload.range_mode) || Boolean(payload.start && payload.end && payload.start !== payload.end);
  const dateLabel = rangeMode ? `${payload.start || payload.date} 至 ${payload.end || payload.date}` : payload.date;
  if (state.view === "latest") $("#dateRange").textContent = `数据范围：${dateLabel}`;
  const expected = rows.filter((row) => Number(row.final_expected_hours || 0) > 0);
  const totalExpected = rows.reduce((sum, row) => sum + Number(row.final_expected_hours || 0), 0);
  const totalActual = rows.reduce((sum, row) => sum + Number(row.allocated_hours || 0), 0);
  const totalStandard = rows.reduce((sum, row) => sum + Number(row.standard_hours || 0), 0);
  const completion = totalExpected ? Math.round((totalActual * 1000) / totalExpected) / 10 : 0;
  const issueGroups = ["pending_import", "missing", "project", "time"];
  const issueCount = rows.filter((row) => issueGroups.includes(dailyMainGroup(row, hasImport))).length;
  const filterKey = state.dailyStatusFilter || (hasImport ? "all" : "pending_import");
  const visible = filterKey === "all"
    ? rows
    : filterKey === "pending"
      ? rows.filter((row) => issueGroups.includes(dailyMainGroup(row, hasImport)))
      : rows.filter((row) => dailyMainGroup(row, hasImport) === filterKey);
  [
    ["", "应填总工时", `${totalExpected.toFixed(1)}h`],
    ["", "实际总工时", `${totalActual.toFixed(1)}h`],
    ["", "标准总工时", `${totalStandard.toFixed(1)}h`],
    ["pending", "异常人数", issueCount],
  ].forEach(([key, label, value], index) => {
    const node = document.querySelectorAll(".kpi")[index];
    if (!node) return;
    node.dataset.statusFilter = key;
    node.querySelector("span").textContent = label;
    node.querySelector("strong").textContent = value;
    node.classList.toggle("active", state.dailyStatusFilter === key);
  });
  $("#dailyMeta").textContent = hasImport
    ? `${dateLabel} · 已导入日报 · 最新导入 ${payload.latest_import_time || "-"}`
    : `${dateLabel} · 日报尚未导入。应填人数 ${expected.length} 人。`;
  $("#dailyStatusFilters").innerHTML = [
    metricCard("all", "全部", rows.length),
    metricCard("pending_import", "未导入", dailyIssueGroupCount(rows, hasImport, "pending_import")),
    metricCard("missing", "未填日报", dailyIssueGroupCount(rows, hasImport, "missing")),
    metricCard("project", "项目待处理", dailyIssueGroupCount(rows, hasImport, "project")),
    metricCard("time", "时间异常", dailyIssueGroupCount(rows, hasImport, "time")),
    metricCard("noneed", "无需填报", dailyIssueGroupCount(rows, hasImport, "noneed")),
    metricCard("completed", "已完成", dailyIssueGroupCount(rows, hasImport, "completed")),
  ].join("");
  renderDailyAuditSummary(rows, hasImport);
  $("#dailyProcessingRows").innerHTML = visible.length ? visible.map((row) => {
        const rowImport = dailyRowHasImport(row, hasImport);
        const action = dailyPrimaryAction(row, rowImport);
        const projectText = row.report_status === "unmatched_project"
          ? "项目未匹配"
          : row.report_status === "pending_split"
            ? "项目分配待确认"
            : Number(row.project_count || 0) > 1 ? `${row.project_count}个项目` : Number(row.project_count || 0) === 1 ? "1个项目" : "-";
        const group = dailyMainGroup(row, hasImport);
        const issueText = dailyIssueText(row, rowImport);
        const detailText = issueText === dailyGroupLabel(group) ? "" : `<div class="muted">${escapeHtml(issueText)}</div>`;
        const rowKey = `${row.employee_id || ""}|${row.work_date || ""}`;
        return `<tr data-open-person="${row.employee_id}" data-date="${escapeHtml(row.work_date)}" class="${state.selectedDailyRowKey === rowKey ? "selected" : ""}">
          <td><strong>${escapeHtml(row.person_name)}</strong><div class="muted">${rangeMode ? `${escapeHtml(row.work_date)} · ` : ""}${escapeHtml(row.position || "")}</div></td>
          <td>${escapeHtml(row.department || row.group_name || "-")}</td>
          <td><span class="badge status-${escapeHtml(row.report_status)}">${escapeHtml(dailyGroupLabel(group))}</span>${detailText}</td>
          <td>${renderExpectedChain(row)}</td>
          <td>${renderActualChain(row)}</td>
          <td class="num ${Number(row.standard_missing_hours || 0) > 0 ? "danger-text" : ""}">${formatHours(row.standard_missing_hours || 0)}</td>
          <td>${escapeHtml(projectText)}</td>
          <td class="row-actions"><button class="${action.primary ? "" : "ghost"} small" type="button" data-daily-action="${escapeHtml(action.action)}" data-employee-id="${row.employee_id}" data-work-date="${escapeHtml(row.work_date)}">${escapeHtml(action.label)}</button></td>
        </tr>`;
      }).join("") : `<tr><td colspan="8" class="empty-cell">${hasImport ? "当前筛选下暂无人员。" : `该日期日报尚未导入。当前应填 ${expected.length} 人，请先导入日报。`}</td></tr>`;
  $("#dailyStatusFilters").querySelectorAll("[data-status-filter]").forEach((button) => {
    button.onclick = () => {
      state.dailyStatusFilter = button.dataset.statusFilter || "pending";
      renderDailyProcessingSimple(payload);
    };
  });
  $("#dailyProcessingRows").querySelectorAll("[data-open-person]").forEach((row) => {
    row.onclick = (event) => {
      if (!event.target.closest("button")) {
        const item = rows.find((entry) => String(entry.employee_id) === row.dataset.openPerson && String(entry.work_date) === row.dataset.date);
        selectDailyWorkbenchRow(item);
      }
    };
  });
  $("#dailyProcessingRows").querySelectorAll("[data-daily-action]").forEach((button) => {
    button.onclick = async (event) => {
      event.preventDefault();
      event.stopPropagation();
      const row = rows.find((item) => String(item.employee_id) === button.dataset.employeeId && String(item.work_date) === button.dataset.workDate);
      await runDailyProcessingAction(
        button,
        button.dataset.dailyAction,
        (options) => handleDailyMainAction(row, button.dataset.dailyAction, { ...options, keepDailyProcessing: true }),
        { keepDailyProcessing: true },
      );
    };
  });
  const selectedVisible = visible.find((row) => `${row.employee_id || ""}|${row.work_date || ""}` === state.selectedDailyRowKey);
  const selectedAny = rows.find((row) => `${row.employee_id || ""}|${row.work_date || ""}` === state.selectedDailyRowKey);
  const nextSelection = selectedVisible || selectedAny || visible[0];
  if (nextSelection) {
    selectDailyWorkbenchRow(nextSelection);
  } else {
    renderDailyWorkbenchEmpty(hasImport ? "当前筛选下暂无人员。" : "该日期日报尚未导入。");
  }
}

function renderDailyProcessing(payload) {
  renderDailyProcessingSimple(payload);
}

async function openPersonDrawer(employeeId, date) {
  const payload = await api(`/api/daily-person-detail?date=${encodeURIComponent(date)}&employee_id=${encodeURIComponent(employeeId)}`);
  state.drawerContext = payload;
  const status = payload.status || {};
  const hasImport = Boolean(status.has_import_batch);
  $("#personDrawer").classList.remove("hidden");
  $("#personDrawer").setAttribute("aria-hidden", "false");
  $("#drawerTitle").textContent = `${status.person_name || ""} · ${date}`;
  $("#drawerSubTitle").textContent = `${status.department || ""} ${status.position || ""}`;

  const action = dailyPrimaryAction(status, hasImport);
  const leaveHours = Number(status.leave_hours || 0) + Number(status.exemption_hours || 0);
  const overtimeHours = Number(status.overtime_hours || 0);
  const leaveText = leaveHours > 0 || overtimeHours > 0
    ? `扣减 ${leaveHours.toFixed(2)}h / 加班 ${overtimeHours.toFixed(2)}h`
    : "无特殊情况";
  $("#drawerStatus").innerHTML = `<div class="section-title">当日状态</div><div class="drawer-metrics">
    <span>应填 ${Number(status.final_expected_hours || 0).toFixed(2)}h</span>
    <span>真实 ${Number(status.allocated_hours || 0).toFixed(2)}h</span>
    <span>标准 ${Number(status.standard_hours || 0).toFixed(2)}h</span>
    <span>未分配标准 ${Number(status.standard_missing_hours || status.missing_hours || 0).toFixed(2)}h</span>
    <span>状态 ${escapeHtml(dailyIssueText(status, hasImport))}</span>
    <span>${escapeHtml(leaveText)}</span>
  </div><div class="drawer-actions">${action.action === "detail" ? "" : `<button id="drawerPrimaryActionBtn" class="${action.primary ? "" : "ghost"} small" type="button">${escapeHtml(action.label)}</button>`}</div>`;

  $("#drawerAllocations").innerHTML = payload.allocations.length ? payload.allocations.map((al) => `<div class="allocation-row readonly-allocation" data-allocation="${al.id}">
    <strong>${escapeHtml(al.project_name || "-")}</strong>
    <b>${escapeHtml(Number(al.allocated_hours || 0).toFixed(2))}h</b>
    <span>${escapeHtml(al.work_content || "-")}</span>
    <small>${escapeHtml(al.allocation_method || al.source_type || "-")}</small>
    <em>${Number(al.is_manual_adjusted || al.is_manual || 0) ? "人工调整" : "自动/导入"}</em>
    <button class="small" data-adjust-allocation="${al.id}" type="button">调整</button>
  </div>`).join("") : `<div class="empty-text">暂无项目工时</div>`;
  const drawerStandardHtml = (payload.standard_allocations || []).length
    ? payload.standard_allocations.map((al) => `<div class="allocation-row readonly-allocation">
      <strong>${escapeHtml(al.project_name || "-")}</strong>
      <b>${Number(al.standard_hours || 0).toFixed(2)}h</b>
      <span>真实 ${Number(al.actual_hours || 0).toFixed(2)}h</span>
      <small>占比 ${Number((al.actual_ratio || 0) * 100).toFixed(1)}%</small>
      <em>标准工时分摊</em>
    </div>`).join("")
    : `<div class="empty-text">暂无标准分摊</div>`;
  $("#drawerAllocations").innerHTML += `<div class="section-title">标准工时分摊</div>${drawerStandardHtml}`;

  $("#drawerSpecialSituations").innerHTML = (payload.special_situations || []).length
    ? payload.special_situations.map((item) => `<div class="special-row" data-special-id="${item.id}">
      <strong>${escapeHtml(specialTypeLabel(item.exception_type))}</strong>
      <b>${Number(item.hours || 0).toFixed(2)}h</b>
      <span>${escapeHtml(item.reason || "-")}</span>
      <small>${escapeHtml(item.remark || "-")}</small>
      <button class="small ghost" data-edit-special="${item.id}" type="button">修改</button>
      <button class="small danger-soft" data-cancel-special="${item.id}" type="button">取消</button>
    </div>`).join("")
    : `<div class="empty-text">暂无考勤例外</div>`;

  $("#drawerRawReports").innerHTML = payload.raw_reports.length ? payload.raw_reports.map((rr) => `<div class="raw-card">
    <strong>${escapeHtml(rr.original_project_name || "-")}</strong><span>${escapeHtml(rr.original_time_range || "-")}</span>
    <p>${escapeHtml(rr.original_content || "")}</p>
  </div>`).join("") : `<div class="empty-text">暂无原始日报</div>`;

  bindDrawerButtons(payload);
  $("#drawerPrimaryActionBtn")?.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    runDailyProcessingAction(
      event.currentTarget,
      action.action,
      (options) => handleDailyMainAction(status, action.action, { ...options, keepDailyProcessing: state.view === "latest" }),
      { keepDailyProcessing: state.view === "latest" },
    ).catch((error) => toast(error.message, true));
  });
}

function bindDrawerButtons(payload) {
  const status = payload.status || {};
  $("#drawerAddAllocationBtn").onclick = () => openManualModal(status);
  $("#drawerAddSpecialBtn").onclick = () => openSpecialModal(status);
  document.querySelectorAll("[data-edit-special]").forEach((button) => {
    button.onclick = () => {
      const item = (payload.special_situations || []).find((row) => String(row.id) === button.dataset.editSpecial);
      openSpecialModal({ ...status, ...item });
    };
  });
  document.querySelectorAll("[data-cancel-special]").forEach((button) => {
    button.onclick = async () => {
      const item = (payload.special_situations || []).find((row) => String(row.id) === button.dataset.cancelSpecial);
      if (!item) return;
      await api("/api/special-situation", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "cancel",
          person_name: status.person_name || item.person_name,
          report_date: status.work_date || item.work_date || item.report_date,
        }),
      });
      await refreshAfterAction(status.employee_id, status.work_date || item.work_date || item.report_date);
    };
  });
  document.querySelectorAll("[data-adjust-allocation]").forEach((button) => {
    button.onclick = () => {
      const allocation = (payload.allocations || []).find((item) => String(item.id) === button.dataset.adjustAllocation);
      openAllocationAdjustModal(allocation, status);
    };
  });
  document.querySelectorAll("[data-delete-allocation]").forEach((button) => {
    button.onclick = async () => {
      await api(`/api/allocation?id=${encodeURIComponent(button.dataset.deleteAllocation)}&reason=${encodeURIComponent("删除错误分配")}`, { method: "DELETE" });
      await refreshAfterAction(status.employee_id, status.work_date);
    };
  });
  document.querySelectorAll("[data-split-allocation]").forEach((button) => {
    button.onclick = () => openSplitModal(payload.allocations.find((item) => String(item.id) === button.dataset.splitAllocation));
  });
  document.querySelectorAll("[data-match-raw]").forEach((button) => {
    button.onclick = () => openProjectMatchModal(button.dataset.matchRaw, button.dataset.originalProject, status);
  });
  document.querySelectorAll("[data-time-raw]").forEach((button) => {
    const raw = payload.raw_reports.find((item) => String(item.id) === button.dataset.timeRaw);
    button.onclick = () => openTimeFixModal(raw ? { ...raw, ...status } : raw);
  });
}

function openSpecialModal(row) {
  if (!row) return;
  state.specialContext = row;
  const type = row.exception_type || row.type || "full_day_leave";
  const baseHours = Number(row.base_expected_hours || row.final_expected_hours || 8);
  $("#specialEmployeeId").value = row.employee_id || "";
  $("#specialPersonName").value = row.person_name || "";
  $("#specialPersonName").readOnly = !row.manual_entry;
  $("#specialDate").value = row.work_date || row.report_date || $("#currentDate").value;
  $("#specialType").value = type;
  $("#specialHours").dataset.baseHours = String(baseHours || 8);
  $("#specialHours").value = row.hours ?? (["partial_leave", "hourly_leave", "overtime", "cancel"].includes(type) ? "" : baseHours || 8);
  $("#specialReason").value = row.reason || "";
  $("#specialRemark").value = row.remark || "";
  $("#specialReason").placeholder = `请填写${specialTypeLabel(type)}原因`;
  openModal("specialModal");
}

function openManualModal(row = {}) {
  state.manualContext = {
    employee_id: row.employee_id || "",
    person_name: row.person_name || "",
    work_date: row.work_date || $("#currentDate").value || todayText(),
    raw_report_id: row.raw_report_id || "",
    allocation_id: row.allocation_id || "",
  };
  $("#modalManualPerson").value = row.person_name || "";
  $("#modalManualDate").value = state.manualContext.work_date;
  $("#modalManualProject").value = "";
  $("#modalManualHours").value = "";
  $("#modalManualContent").value = "";
  $("#modalManualReason").value = "";
  openModal("manualModal");
}

function openAllocationAdjustModal(allocation, status = {}) {
  if (!allocation) return;
  state.allocationContext = {
    allocation_id: allocation.id || "",
    employee_id: allocation.employee_id || status.employee_id || state.drawerContext?.status?.employee_id || "",
    person_name: allocation.person_name || status.person_name || state.drawerContext?.status?.person_name || "",
    work_date: allocation.work_date || allocation.report_date || status.work_date || state.drawerContext?.status?.work_date || "",
  };
  $("#adjustAllocationId").value = allocation.id || "";
  $("#adjustAllocationProject").value = allocation.project_name || "";
  $("#adjustAllocationHours").value = Number(allocation.allocated_hours || 0).toFixed(2);
  $("#adjustAllocationReason").value = "";
  openModal("allocationAdjustModal");
}

function openSplitModal(allocation) {
  if (!allocation) return;
  state.splitContext = {
    ...allocation,
    allocation_id: allocation.id || allocation.allocation_id || "",
    raw_report_id: allocation.raw_report_id || "",
    employee_id: allocation.employee_id || state.drawerContext?.status?.employee_id || "",
    person_name: allocation.person_name || state.drawerContext?.status?.person_name || "",
    work_date: allocation.work_date || allocation.report_date || state.drawerContext?.status?.work_date || "",
    keepDailyProcessing: state.view === "latest",
  };
  const parts = String(allocation.project_name || "").includes("、") ? allocation.project_name.split("、").filter(Boolean) : [allocation.project_name || "", ""];
  const hours = distributeEvenlyClient(Number(allocation.allocated_hours || 0), parts.length);
  $("#splitModalRows").innerHTML = parts.map((part, index) => `<div class="split-input"><input class="split-modal-project" list="projectOptions" value="${escapeHtml(part)}" /><input class="split-modal-hours" type="number" min="0" step="0.01" value="${hours[index] || ""}" /></div>`).join("");
  openModal("splitModal");
}

async function confirmDefaultAllocation(row, context = {}, options = {}) {
  const employeeId = row.employee_id || context.employee_id;
  const workDate = row.work_date || context.work_date;
  await api("/api/confirm-allocation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ employee_id: employeeId, work_date: workDate }),
  });
  toast("已确认系统默认分配");
  await refreshAfterAction(employeeId, workDate, { ...options, keepDailyProcessing: options.keepDailyProcessing || state.view === "latest" });
}

function openProjectMatchModal(rawId, originalProject, context = {}) {
  state.projectMatchContext = {
    raw_report_id: rawId || "",
    allocation_id: "",
    employee_id: context.employee_id || state.drawerContext?.status?.employee_id || "",
    person_name: context.person_name || state.drawerContext?.status?.person_name || "",
    work_date: context.work_date || state.drawerContext?.status?.work_date || "",
    keepDailyProcessing: state.view === "latest",
  };
  $("#matchRawReportId").value = rawId || "";
  $("#matchOriginalProject").value = originalProject || "";
  $("#matchStandardProject").value = originalProject || "";
  $("#matchHours").value = "";
  openModal("projectMatchModal");
}

function openTimeFixModal(raw) {
  if (!raw) return;
  const parsedTime = parseOriginalTimeRange(raw.original_time_range || raw.original_time || "", raw.work_date || raw.report_date || "");
  const canAutoConfirm = Boolean(parsedTime);
  state.timeFixContext = {
    raw_report_id: raw.id || "",
    allocation_id: "",
    employee_id: raw.employee_id || state.drawerContext?.status?.employee_id || "",
    person_name: raw.person_name || state.drawerContext?.status?.person_name || "",
    work_date: raw.work_date || raw.report_date || state.drawerContext?.status?.work_date || "",
    keepDailyProcessing: state.view === "latest",
  };
  $("#timeRawReportId").value = raw.id;
  $("#timeFixInfo").textContent = `${raw.original_time_range || "-"} · ${raw.original_project_name || "-"} · ${raw.original_content || ""}`;
  $("#timeAction").value = canAutoConfirm ? "confirm" : "manual";
  $("#timeProject").value = raw.original_project_name || "";
  $("#timeHours").value = canAutoConfirm ? formatHoursForInput(parsedTime.hours) : "";
  $("#timeReason").value = canAutoConfirm ? "确认超出标准时间，按实际时间录入" : "手动处理时间异常";
  const hint = $("#timeAutoHint");
  if (hint) {
    hint.textContent = canAutoConfirm
      ? `系统已按原始时间计算 ${formatHours(parsedTime.hours)}。真实工时允许超过8小时，标准工时仍按应填工时分摊。`
      : "该时间段无法自动计算，请手动填写项目和工时。";
  }
  openModal("timeFixModal");
}

function openModal(id) {
  $(`#${id}`).classList.remove("hidden");
}

function closeModal(id) {
  $(`#${id}`).classList.add("hidden");
}

function closeDailyProcessingOverlays() {
  $("#personDrawer")?.classList.add("hidden");
  $("#personDrawer")?.setAttribute("aria-hidden", "true");
  ["specialModal", "manualModal", "splitModal", "projectMatchModal", "timeFixModal", "missingActionModal", "allocationAdjustModal"].forEach((id) => {
    const node = $(`#${id}`);
    if (node) node.classList.add("hidden");
  });
}

async function refreshAfterAction(employeeId, date, options = {}) {
  if (date && $("#currentDate")) $("#currentDate").value = date;
  if (options.keepDailyProcessing) {
    if (employeeId && date) state.selectedDailyRowKey = `${employeeId}|${date}`;
    setActiveView("latest");
    await Promise.all([loadSummary(), loadProjectOptions()]);
    await loadLatest();
    return;
  }
  await Promise.all([loadSummary(), loadProjectOptions(), loadLatest()]);
  if ($("#attendanceListRows")) await loadAttendanceList();
  if ($("#attendanceExceptionRows")) await loadAttendanceExceptions();
  if (!$("#personDrawer")?.classList.contains("hidden") && state.drawerContext?.status?.employee_id && date) {
    await openPersonDrawer(employeeId || state.drawerContext.status.employee_id, date);
  }
  if (state.view === "projectTotal" || state.view === "personMatrix") {
    await loadCurrentView();
  }
}

async function confirmDay(employeeId, date) {
  const reason = prompt("如需按实际工时确认，请填写原因；正常确认可留空。") || "";
  const payload = { employee_id: employeeId, date, reason, confirm_actual: Boolean(reason), operator: "system" };
  await api("/api/confirm-day", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  toast("已确认");
  await refreshAfterAction(employeeId, date);
}

function renderProjectTotal(payload) {
  const rows = payload.rows || [];
  const summary = payload.summary || {};
  const target = $("#projectTotalCards");
  const metric = payload.metric || state.projectMetric || "standard";
  state.projectMetric = metric;
  const totalHoursAll = Number(summary.total_hours || rows.reduce((sum, row) => sum + Number(row.total_hours || 0), 0));
  const percentBase = metric === "diff"
    ? rows.reduce((sum, row) => sum + Math.abs(Number(row.total_hours || 0)), 0)
    : Math.abs(totalHoursAll);
  const projectCount = Number(summary.project_count || rows.length);
  const peopleCount = Number(summary.people_count || 0);
  const avgHours = Number(summary.avg_hours_per_person || 0);
  $("#projectBoardMetrics").innerHTML = [
    renderMetricSwitch(metric, "项目投入"),
    renderHomeMetric("项目数量", projectCount, "当前筛选范围"),
    renderHomeMetric(metricHourLabel(metric), hoursWithDays(totalHoursAll, metric === "diff"), metricNote(metric), "ok"),
    renderHomeMetric("投入人数", `${peopleCount}人`, "按人员去重"),
    renderHomeMetric("人均投入工时", `${avgHours.toFixed(1)}h`, `${metricHourLabel(metric)} / 投入人数`),
  ].join("");
  $("#projectBoardMetrics").querySelectorAll("[data-hour-metric]").forEach((button) => {
    button.classList.toggle("active", button.dataset.hourMetric === metric);
    button.onclick = async () => {
      state.projectMetric = button.dataset.hourMetric || "standard";
      await loadCurrentView();
    };
  });
  $("#projectRankBars").innerHTML = renderHorizontalBars(rows.map((row) => ({
    label: row.project_name,
    value: metricValueForRow(row, metric),
    sub: `真实 ${Number(row.actual_hours || 0).toFixed(1)}h · 标准 ${Number(row.standard_hours || 0).toFixed(1)}h · ${row.people_count || 0}人`,
  })), { limit: rows.length || 1, signed: metric === "diff" });
  if (metric === "diff") {
    $("#projectRankBars").innerHTML = renderComparisonBars(rows.map((row) => ({
      label: row.project_name,
      actual: Number(row.actual_hours || 0),
      standard: Number(row.standard_hours || 0),
      diff: Number(row.diff_hours || 0),
      sub: `${row.people_count || 0}人`,
    })), { limit: rows.length || 1, signed: true });
  }
  $("#projectShareDonut").innerHTML = renderDonutChart(rows.map((row) => ({
    label: row.project_name,
    value: Math.abs(metricValueForRow(row, metric)),
  })), `${Math.abs(totalHoursAll).toFixed(1)}h`, metricHourLabel(metric));
  target.innerHTML = rows.length ? rows.map((row) => {
    const totalHours = Number(row.total_hours || 0);
    const percent = percentBase ? Math.round((Math.abs(totalHours) * 1000) / percentBase) / 10 : 0;
    const avgPerPerson = row.people_count ? (totalHours / Number(row.people_count)).toFixed(1) : "0.0";
    return `<button class="project-total-card dashboard-card project-dashboard-card ${metricTone(metric, totalHours)}" data-project-card="${escapeHtml(row.project_name)}">
      <div class="dashboard-card-top">
        <div>
          <strong>${escapeHtml(row.project_name)}</strong>
          <span>${escapeHtml(metricLabel(metric))} · 最近 ${escapeHtml(row.last_date || "-")}</span>
        </div>
        <b>${escapeHtml(metric === "diff" ? signedHours(totalHours) : `${totalHours.toFixed(1)}h`)}<small>${escapeHtml(metricHourLabel(metric))} · ${escapeHtml(personDays(totalHours).toFixed(1))}人天</small></b>
      </div>
      <div class="dashboard-card-metrics">
        <span><small>投入人数</small><b>${escapeHtml(row.people_count || 0)}人</b></span>
        <span><small>人均投入</small><b>${escapeHtml(avgPerPerson)}h</b></span>
        <span><small>${metric === "diff" ? "差异占比" : "占比"}</small><b>${escapeHtml(percent.toFixed(1))}%</b></span>
      </div>
      <div class="dashboard-card-line ${metric === "diff" && totalHours < 0 ? "warn" : ""}"><span style="width:${Math.max(percent, totalHours ? 4 : 0)}%"></span></div>
      <div class="dashboard-card-foot">
        <span>${escapeHtml(row.active_days || 0)} 天投入</span>
        <span>查看详情</span>
      </div>
    </button>`;
  }).join("") : `<div class="empty-text">暂无项目数据</div>`;
  target.querySelectorAll("[data-project-card]").forEach((button) => button.onclick = () => loadProjectTotalDetail(button.dataset.projectCard));
}

function enhancePhase2Events() {
  endpoints.projectTotal = "/api/dashboard/project-summary";
  endpoints.personMatrix = "/api/person-project-matrix";
  $("#prevDayBtn")?.addEventListener("click", async () => { setSingleDailyDate(addDays($("#currentDate").value, -1)); await loadCurrentDateView(); });
  $("#nextDayBtn")?.addEventListener("click", async () => { setSingleDailyDate(addDays($("#currentDate").value, 1)); await loadCurrentDateView(); });
  $("#yesterdayBtn")?.addEventListener("click", async () => { setSingleDailyDate(addDays(todayText(), -1)); await loadCurrentDateView(); });
  $("#rangePreset")?.addEventListener("change", async () => {
    const range = applyRangePreset();
    if ((state.view === "latest" || state.view === "home") && range.end && $("#currentDate")) {
      await loadCurrentDateView();
      return;
    }
    await loadCurrentView();
  });
  $("#startDate")?.addEventListener("change", async () => { if ($("#rangePreset")) $("#rangePreset").value = "custom"; setDailyDateRange($("#startDate").value, $("#endDate")?.value || $("#startDate").value, "range"); if (state.view === "latest" || state.view === "home") await loadCurrentDateView(); });
  $("#endDate")?.addEventListener("change", async () => { if ($("#rangePreset")) $("#rangePreset").value = "custom"; setDailyDateRange($("#startDate")?.value || $("#endDate").value, $("#endDate").value, "range"); if (state.view === "latest" || state.view === "home") await loadCurrentDateView(); });
  $("#dailyRangeStart")?.addEventListener("change", async () => {
    if ($("#rangePreset")) $("#rangePreset").value = "custom";
    setDailyDateRange($("#dailyRangeStart").value, $("#dailyRangeEnd")?.value || $("#dailyRangeStart").value, "range");
    if (state.view === "latest" || state.view === "home") await loadCurrentDateView();
  });
  $("#dailyRangeEnd")?.addEventListener("change", async () => {
    if ($("#rangePreset")) $("#rangePreset").value = "custom";
    setDailyDateRange($("#dailyRangeStart")?.value || $("#dailyRangeEnd").value, $("#dailyRangeEnd").value, "range");
    if (state.view === "latest" || state.view === "home") await loadCurrentDateView();
  });
  $("#personFilter")?.addEventListener("input", updateExportHref);
  $("#projectFilter")?.addEventListener("input", updateExportHref);
  document.querySelectorAll("[data-close-modal]").forEach((button) => button.addEventListener("click", () => closeModal(button.dataset.closeModal)));
  $("#closeDrawerBtn")?.addEventListener("click", () => $("#personDrawer").classList.add("hidden"));
  $("#closeProjectTotalDetail")?.addEventListener("click", () => $("#projectTotalDetail").classList.add("hidden"));
  $("#closePersonMatrixDetail")?.addEventListener("click", () => $("#personMatrixDetail").classList.add("hidden"));
  $("#openImportFromDailyBtn")?.addEventListener("click", openDailyImport);
  $("#openAttendanceListBtn")?.addEventListener("click", () => openAttendanceListFromDaily().catch((error) => toast(error.message, true)));
  $("#homeImportBtn")?.addEventListener("click", openDailyImport);
  $("#homeProcessBtn")?.addEventListener("click", () => switchView("latest"));
  $("#dailyImportGoProcessBtn")?.addEventListener("click", async () => {
    await goToDailyProcessingRange(state.lastImportResult?.date_start, state.lastImportResult?.date_end);
  });
  $("#openManualModalBtn")?.addEventListener("click", () => openManualModal({ work_date: $("#currentDate").value }));
  $("#specialForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const action = $("#specialType").value === "cancel" ? "cancel" : "save";
    const hours = Number($("#specialHours").value || 0);
    if (action !== "cancel" && hours <= 0) {
      toast("请填写考勤例外小时数", true);
      return;
    }
    if (!$("#specialPersonName").value.trim() || !$("#specialDate").value) {
      toast("请填写人员和日期", true);
      return;
    }
    const source = state.specialContext || {};
    const specialPayload = {
      action,
      person_name: $("#specialPersonName").value,
      report_date: $("#specialDate").value,
      exception_type: $("#specialType").value,
      hours: $("#specialHours").value,
      reason: $("#specialReason").value,
      remark: $("#specialRemark").value,
      source_import_batch_id: source.source_import_batch_id || source.day_import_batch_id || source.import_batch_id || "",
      source_raw_report_id: source.source_raw_report_id || source.raw_report_id || "",
      source_type: source.source_type || ((source.source_import_batch_id || source.day_import_batch_id || source.import_batch_id || source.raw_report_id) ? "daily_action" : "manual"),
    };
    await api("/api/leave", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(specialPayload) });
    closeModal("specialModal");
    await refreshAfterAction($("#specialEmployeeId").value, $("#specialDate").value);
  });
  $("#specialType")?.addEventListener("change", () => {
    const type = $("#specialType").value;
    const baseHours = Number($("#specialHours").dataset.baseHours || 8);
    $("#specialHours").value = ["partial_leave", "hourly_leave", "overtime", "cancel"].includes(type) ? "" : baseHours;
    $("#specialReason").placeholder = `请填写${specialTypeLabel(type)}原因`;
  });
  document.querySelectorAll("[data-missing-action]").forEach((button) => {
    button.addEventListener("click", async () => {
      const action = button.dataset.missingAction;
      const sourceRow = state.missingActionRow || {};
      const row = {
        ...sourceRow,
        employee_id: $("#missingActionEmployeeId").value,
        person_name: $("#missingActionPersonName").value,
        work_date: $("#missingActionDate").value,
      };
      if (action === "keep") {
        closeModal("missingActionModal");
        return;
      }
      if (action === "manual") {
        closeModal("missingActionModal");
        openManualModal(row);
        return;
      }
      closeModal("missingActionModal");
      openSpecialModal({ ...row, exception_type: action });
    });
  });
  $("#manualModalForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await api("/api/manual-log", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ person_name: $("#modalManualPerson").value, report_date: $("#modalManualDate").value, project_name: $("#modalManualProject").value, hours: $("#modalManualHours").value, note: `${$("#modalManualReason").value} ${$("#modalManualContent").value}`.trim() }) });
    closeModal("manualModal");
    await refreshAfterAction(state.manualContext?.employee_id, $("#modalManualDate").value);
  });
  $("#allocationAdjustForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await api("/api/adjust-allocation", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        allocation_id: $("#adjustAllocationId").value,
        project_name: $("#adjustAllocationProject").value,
        hours: $("#adjustAllocationHours").value,
        reason: $("#adjustAllocationReason").value,
      }),
    });
    closeModal("allocationAdjustModal");
    await refreshAfterAction(state.allocationContext?.employee_id, state.allocationContext?.work_date);
  });
  $("#saveSplitModalBtn")?.addEventListener("click", async () => {
    const splits = [...document.querySelectorAll(".split-modal-project")].map((input, index) => ({ project_name: input.value, hours: Number(document.querySelectorAll(".split-modal-hours")[index].value || 0) }));
    await api("/api/split-log", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: state.splitContext.id, splits, reason: $("#splitReason").value }) });
    closeModal("splitModal");
    await refreshAfterAction(state.splitContext?.employee_id, state.splitContext?.work_date, {
      keepDailyProcessing: Boolean(state.splitContext?.keepDailyProcessing || state.view === "latest"),
    });
  });
  document.querySelectorAll("[data-split-mode]").forEach((button) => button.addEventListener("click", () => {
    if (button.dataset.splitMode === "average" && state.splitContext) {
      const hours = distributeEvenlyClient(Number(state.splitContext.allocated_hours || 0), document.querySelectorAll(".split-modal-hours").length);
      document.querySelectorAll(".split-modal-hours").forEach((input, index) => input.value = hours[index] || 0);
    }
  }));
  $("#projectMatchForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await api("/api/resolve-project", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ raw_report_id: $("#matchRawReportId").value, original_project_name: $("#matchOriginalProject").value, action: $("#matchAction").value, standard_project_name: $("#matchStandardProject").value, hours: $("#matchHours").value, batch_same: $("#matchBatchSame").checked }) });
    closeModal("projectMatchModal");
    await refreshAfterAction(state.projectMatchContext?.employee_id, state.projectMatchContext?.work_date, {
      keepDailyProcessing: Boolean(state.projectMatchContext?.keepDailyProcessing || state.view === "latest"),
    });
  });
  $("#timeFixForm")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const action = $("#timeAction").value;
    await api("/api/resolve-time", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ raw_report_id: $("#timeRawReportId").value, action, project_name: $("#timeProject").value, hours: action === "confirm" ? "" : $("#timeHours").value, reason: $("#timeReason").value }) });
    closeModal("timeFixModal");
    await refreshAfterAction(state.timeFixContext?.employee_id, state.timeFixContext?.work_date, {
      keepDailyProcessing: Boolean(state.timeFixContext?.keepDailyProcessing || state.view === "latest"),
    });
  });
  applyRangePreset();
}

async function boot() {
  await loadAuthSession();
  bindEvents();
  enhancePhase2Events();
  await Promise.all([loadSummary(), loadProjectOptions()]);
  applyRangePreset();
  updateExportHref();
  await loadCurrentView();
  applyReadOnlyMode();
  readonlyObserver.observe(document.body, { childList: true, subtree: true });
}

boot().catch((error) => toast(error.message, true));





