const $ = (id) => document.getElementById(id);
const state = { draftId: "", record: null, modelUsed: "", sourceText: "", importing: false, writesEnabled: false };

function messageOf(body, fallback) {
  if (!body) return fallback;
  const detail = body.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    const parts = [detail.message || fallback];
    if (Array.isArray(detail.errors)) parts.push(...detail.errors);
    if (Array.isArray(detail.steps)) parts.push(...detail.steps.map((s) => `${s.step}: ${s.error || (s.ok ? "完成" : "失败")}`));
    return parts.join("\n");
  }
  return body.message || fallback;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let body = null;
  try { body = await response.json(); } catch (_) { /* no JSON */ }
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") showLogin();
    throw new Error(messageOf(body, `请求失败 (${response.status})`));
  }
  return body;
}

function showError(id, error) {
  const box = $(id);
  box.textContent = error instanceof Error ? error.message : String(error);
  box.hidden = false;
}

function clearError(id) { $(id).hidden = true; $(id).textContent = ""; }
function busy(id, value, text) {
  const button = $(id);
  button.disabled = value;
  if (text) button.textContent = value ? text : button.dataset.label;
}

function setStep(number) {
  for (let i = 1; i <= 3; i += 1) $(`step-nav-${i}`).classList.toggle("active", i === number);
  $("input-step").hidden = number !== 1;
  $("preview-step").hidden = number !== 2;
  $("result-step").hidden = number !== 3;
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function showLogin() {
  state.draftId = "";
  state.record = null;
  $("app-view").hidden = true;
  $("login-view").hidden = false;
  $("login-password").value = "";
  setStep(1);
}

function updateProviderLabel() {
  const type = $("input-training-type").value;
  $("input-provider-label").firstChild.textContent = type === "internal" ? "内训讲师 *" : type === "external" ? "外训机构 *" : "讲师或机构 *";
}

async function login(event) {
  event.preventDefault();
  clearError("login-error");
  busy("login-button", true, "正在登录");
  try {
    const user = await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("login-username").value.trim(), password: $("login-password").value }),
    });
    const meta = await api("/api/meta");
    $("username").textContent = `${user.username} · 管理员`;
    state.writesEnabled = Boolean(meta.writes_enabled);
    $("environment-banner").textContent = state.writesEnabled ? "真实写入模式：确认导入后将写入 127.0.0.1:8848 信息库" : "只读预览模式：可解析与核对，不会写入数据库";
    $("environment-banner").classList.toggle("live", state.writesEnabled);
    $("model-badge").textContent = meta.models.map((m, i) => `${i === 0 ? "首选" : "备用"} ${m.name}`).join(" / ") + (state.writesEnabled ? "" : " · 只读预览");
    $("import-button").dataset.label = state.writesEnabled ? "确认导入数据库" : "只读预览，不可写入";
    $("import-button").textContent = $("import-button").dataset.label;
    const options = $("subject-options");
    options.replaceChildren();
    (meta.subjects || []).forEach((subject) => {
      const option = document.createElement("option");
      option.value = subject.std_name || subject.subject || "";
      options.appendChild(option);
    });
    $("login-view").hidden = true;
    $("app-view").hidden = false;
    setStep(1);
  } catch (error) { showError("login-error", error); }
  finally { busy("login-button", false); }
}

function manualRecord(form) {
  const data = new FormData(form);
  return {
    subject: data.get("subject") || "", training_date: data.get("training_date") || "",
    business_category: data.get("business_category") || "", training_type: data.get("training_type") || "",
    provider_or_lecturers: data.get("provider_or_lecturers") || "", location: data.get("location") || "",
    note: data.get("note") || "", attendees: [],
  };
}

async function parseMaterial(event) {
  event.preventDefault();
  clearError("parse-error");
  const form = $("parse-form");
  const data = new FormData(form);
  data.set("manual", JSON.stringify(manualRecord(form)));
  busy("parse-button", true, "本地 AI 正在解析");
  try {
    const result = await api("/api/parse", { method: "POST", body: data });
    state.draftId = result.draft_id;
    state.record = result.record;
    state.modelUsed = result.model_used;
    state.sourceText = result.source_text || "";
    renderPreview(result.validation);
    setStep(2);
  } catch (error) { showError("parse-error", error); }
  finally { busy("parse-button", false); }
}

function fillPreview() {
  const r = state.record;
  $("preview-subject").value = r.subject || "";
  $("preview-training-date").value = r.training_date || "";
  $("preview-business-category").value = r.business_category || "";
  $("preview-training-type").value = r.training_type || "";
  $("preview-provider").value = r.provider_or_lecturers || "";
  $("preview-location").value = r.location || "";
  $("preview-note").value = r.note || "";
  $("model-used").textContent = `本次由 ${state.modelUsed} 抽取；规则校验不等于内容准确率，请对照原资料核对。`;
  $("source-text").textContent = state.sourceText;
  renderAttendees();
}

function renderValidation(validation) {
  const box = $("validation-box");
  box.replaceChildren();
  const add = (kind, text) => {
    const item = document.createElement("div");
    item.className = `validation-item ${kind}`;
    item.textContent = text;
    box.appendChild(item);
  };
  if (validation.errors.length) add("error", `阻止导入的问题：\n${validation.errors.join("\n")}`);
  if (validation.warnings.length) add("warning", `需要留意：\n${validation.warnings.join("\n")}`);
  if (!validation.errors.length) add("success", "必填项与规则校验已通过。仍须人工核对姓名、公司、岗位和日期后再确认。");
  $("import-button").disabled = Boolean(validation.errors.length) || state.importing || !state.writesEnabled;
  $("import-button").title = state.writesEnabled ? "" : "当前为只读预览模式";
}

function inputCell(value, row, field, placeholder) {
  const td = document.createElement("td");
  const input = document.createElement("input");
  input.value = value || "";
  input.placeholder = placeholder;
  input.dataset.row = row;
  input.dataset.field = field;
  td.appendChild(input);
  return td;
}

function renderAttendees() {
  const body = $("attendee-rows");
  body.replaceChildren();
  state.record.attendees.forEach((person, index) => {
    const tr = document.createElement("tr");
    const number = document.createElement("td"); number.textContent = index + 1; tr.appendChild(number);
    tr.appendChild(inputCell(person.name, index, "name", "姓名"));
    tr.appendChild(inputCell(person.employee_no, index, "employee_no", "建议填写"));
    tr.appendChild(inputCell(person.company, index, "company", "公司"));
    tr.appendChild(inputCell(person.position, index, "position", "岗位"));
    const action = document.createElement("td");
    const button = document.createElement("button");
    button.type = "button"; button.className = "button ghost danger"; button.textContent = "删除";
    button.addEventListener("click", () => { collectRecord(); state.record.attendees.splice(index, 1); renderAttendees(); });
    action.appendChild(button); tr.appendChild(action); body.appendChild(tr);
  });
  $("attendee-count").textContent = `共 ${state.record.attendees.length} 人；一人一场培训一行。`;
}

function collectRecord() {
  state.record = {
    subject: $("preview-subject").value.trim(), training_date: $("preview-training-date").value,
    business_category: $("preview-business-category").value, training_type: $("preview-training-type").value,
    provider_or_lecturers: $("preview-provider").value.trim(), location: $("preview-location").value.trim(),
    note: $("preview-note").value.trim(),
    attendees: state.record.attendees.map((p) => ({ ...p })),
  };
  $("attendee-rows").querySelectorAll("input").forEach((input) => {
    state.record.attendees[Number(input.dataset.row)][input.dataset.field] = input.value.trim();
  });
}

function renderPreview(validation) { fillPreview(); renderValidation(validation); clearError("import-error"); }

async function revalidate() {
  collectRecord(); clearError("import-error"); busy("validate-button", true, "正在校验");
  try {
    const result = await api(`/api/drafts/${state.draftId}`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ record: state.record }),
    });
    state.record = result.record; renderPreview(result.validation);
  } catch (error) { showError("import-error", error); }
  finally { busy("validate-button", false); }
}

async function confirmImport() {
  collectRecord(); clearError("import-error");
  if (!$("confirm-check").checked) { showError("import-error", "请先勾选“已逐项核对培训信息与全部参训人员”。"); return; }
  if (!window.confirm(`即将正式写入信息库：\n科目：${state.record.subject}\n日期：${state.record.training_date}\n人数：${state.record.attendees.length}\n\n确认继续吗？`)) return;
  state.importing = true; busy("import-button", true, "正在预检并导入"); $("validate-button").disabled = true;
  try {
    const result = await api("/api/import", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft_id: state.draftId, record: state.record, confirmation: "确认导入" }),
    });
    renderResult(result); setStep(3);
  } catch (error) { showError("import-error", error); }
  finally { state.importing = false; busy("import-button", false); $("validate-button").disabled = false; }
}

function renderResult(result) {
  $("result-title").textContent = result.partial ? "名单已写入，部分步骤需处理" : "培训信息导入完成";
  $("result-summary").textContent = `${result.subject} · ${result.attendee_count} 人 · 使用 ${result.model_used}`;
  const box = $("result-steps"); box.replaceChildren();
  (result.steps || []).forEach((step) => {
    const item = document.createElement("div"); item.className = `result-step${step.ok ? "" : " fail"}`;
    item.textContent = `${step.ok ? "完成" : "需处理"} · ${step.step}${step.error ? `：${step.error}` : ""}`;
    box.appendChild(item);
  });
}

$("login-form").addEventListener("submit", login);
$("parse-form").addEventListener("submit", parseMaterial);
$("logout-button").addEventListener("click", async () => { try { await api("/api/logout", { method: "POST" }); } finally { showLogin(); } });
$("input-training-type").addEventListener("change", updateProviderLabel);
$("back-input").addEventListener("click", () => setStep(1));
$("add-attendee").addEventListener("click", () => { collectRecord(); state.record.attendees.push({ name: "", employee_no: "", company: "", position: "" }); renderAttendees(); });
$("validate-button").addEventListener("click", revalidate);
$("import-button").addEventListener("click", confirmImport);
$("new-import").addEventListener("click", () => { $("parse-form").reset(); $("confirm-check").checked = false; state.draftId = ""; state.record = null; setStep(1); });
["login-button", "parse-button", "validate-button", "import-button"].forEach((id) => { $(id).dataset.label = $(id).textContent; });
