import {invokeHost, onForegroundChange} from "/host/bridge.js";

const $ = id => document.getElementById(id);
const fields = [$("date"), $("title"), $("body")];
let current, originalText = null, initial = "", busy = false, decision;
let entryBinding, newEntry = false, needsEntryCheck = false, locked = false, recovery;
let book, revision = null, foreground = false, visibility = 0, pendingStatus = false, firstList = true;
const directory = {binding: null, state: "checking", folder: "", generation: 0, page: null};
const recoveryActions = [
  ["keep-current", "keep_current", "保留当前稿并删除恢复副本"],
  ["restore-backup", "restore_backup", "恢复旧稿并替换当前稿"],
  ["use-pending", "use_pending", "采用所见草稿（内容可能不完整）"],
  ["discard-pending", "discard_pending", "删除未完成草稿"],
];
const writeOperations = new Set(["journal.entries.save", "journal.entries.delete", "journal.entries.recover"]);
const superseded = "journal_refresh_superseded";
const isBound = owner => !!owner && owner === directory.binding;
const canRead = owner => foreground && !pendingStatus && isBound(owner);
const canWrite = owner => canRead(owner) && directory.state === "ready";
const disabledBeforeBusy = new Map();
function showLibrary() {
  current=null;entryBinding=null;originalText=null;revision=null;needsEntryCheck=false;clearRecovery();book?.clear();
  for(const id of ["reader","editor","importer"]) $(id).hidden=true;
  $("library").hidden=false;
}
async function library() {
  showLibrary();notify();await refreshStorage(true);
}
async function controller() {
  if(!book){const {makeJournalBook}=await import("./book.js");book=makeJournalBook({$,call,run,notify,ask,
    showEditor,open:openEntry,leave:library,localDate,context:()=>({id:current.id,revision,binding:entryBinding}),
    canRead,canWrite:(owner, target)=>canWrite(owner) && (!target ||
      current?.id === target.id && entryBinding === owner && revision === target.revision && !locked && !needsEntryCheck),
    isBusy:()=>busy,beganEditing:()=>{initial=snapshot();updateDraft();}});}
  return book;
}
function filterEntries(){
  const q=$("search").value.trim().toLocaleLowerCase();
  for(const row of $("entries").children)row.hidden=!!q&&!row.dataset.search?.includes(q);
}
$("search").addEventListener("input",filterEntries);
$("import").onclick=()=>run(async()=>{
  const owner = directory.binding;
  if (canRead(owner)) await (await controller()).pick(false, owner);
});
$("add-page").onclick=()=>run(async()=>{await (await controller()).addPage();});

function notify(message = "", kind = "success") {
  $("feedback").textContent = message; $("feedback").dataset.kind = kind; $("feedback").hidden = !message;
}
function localDate() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}
function snapshot() { return JSON.stringify([fields[0].value,fields[1].value,book?.editing?book.dirtyKey():fields[2].value]); }
function recoveryAvailable() {
  return recovery && recovery.generation === directory.generation && recovery.entry === current &&
    recovery.binding === entryBinding && !needsEntryCheck;
}
function updateControls() {
  const readable = canRead(directory.binding);
  const editable = current && canWrite(entryBinding) && !locked && !needsEntryCheck;
  $("save").disabled = busy || !editable;
  $("remove").disabled = busy || !editable;
  $("create").disabled = busy || !readable;
  $("import").disabled = busy || !readable;
  $("more").disabled = busy || !readable || directory.page?.nextOffset == null;
  $("inspect").disabled = busy || !canRead(entryBinding);
  for (const [id] of recoveryActions) $(id).disabled = busy || !recoveryAvailable() || !canWrite(entryBinding);
  for (const id of ["current-read", "recovery-read"])
    $(id).disabled = busy || !recoveryAvailable() || !canRead(entryBinding);
  const oldDraft = (current && !isBound(entryBinding)) || (book?.importBinding && !isBound(book.importBinding));
  $("folder-state").textContent = [
    directory.folder || "正在检查 AI 文件夹…",
    directory.state === "write_authorization_required" ? "只读；请为同一文件夹补充写入授权。" : "",
    oldDraft ? "当前内容属于原文件夹，未迁移。" : "",
  ].filter(Boolean).join(" · ");
  book?.controls();
}
function setBusy(value) {
  busy = value;
  if (value) {
    for (const element of document.querySelectorAll("button,input,textarea,select")) {
      if (element === $("confirm-decision") || element === $("cancel-decision")) continue;
      disabledBeforeBusy.set(element, element.disabled);
      element.disabled = true;
    }
  } else {
    for (const [element, disabled] of disabledBeforeBusy) element.disabled = disabled;
    disabledBeforeBusy.clear();
    updateControls();
  }
}
function message(error) {
  const code = (error.code || error.message || "").replace("mobile.journal.", "");
  const labels = {
    authorization_required:"请到易辰框架授权 AI 文件夹。不会改用内部缓存保存正文。",
    system_permission_denied:"AI 文件夹授权已失效。请为原文件夹重新授权，已有内容与当前草稿均保留。",
    system_write_permission_denied:"原 AI 文件夹仅有读取权限，请在系统选择器为同一文件夹补充写入授权。",
    selection_required:"请选择原来授权给 AI 的文件夹。不会自动取多个目录中的第一项。",
    safe_update_unsupported:"此文件夹不支持安全更新所需的操作。原稿或恢复副本保留，不会直接覆盖。",
    directory_name_conflict:"beichendata 或 日志 存在同名文件或重复目录，请先在文件管理器中处理。已有内容未改动。",
    name_conflict:"此篇存在同名文件或重复名称，未覆盖任何文件。请先在文件管理器中处理。",
    entry_changed:"文件已被其他应用修改。当前编辑内容仍在页面中，请检查文件后重新打开。",
    recovery_required:"此篇有未处理的恢复副本，请先检查保存与恢复状态。",
    recovery_conflict:"发现多份或有冲突的恢复文件，请在文件管理器中处理；不会自动删改。",
    format_unrecognized:"文件格式无法确认，不会改动。请在文件管理器中检查，当前编辑内容仍在页面中。",
    scope_changed:"身份状态已变化，未继续旧请求。当前页面内容不会写入另一身份。",
    binding_changed:"AI 文件夹已变化，当前编辑内容仍在页面中。请恢复原文件夹的授权。",
    entry_not_found:"此篇主文件暂不存在。请刷新目录检查恢复副本，不要重复保存。",
    directory_too_large:"目录文件数量超过本次读取上限，未把它当成空目录。",
    source_changed:"原件已变化，请重新关联此页后再读取。其他页保留不变。",
    source_kind_mismatch:"选择的原件类型不同，原页没有被替换。",
    source_selection_expired:"此次原件选择已失效。原文件未改动，请返回重新选择原件。",
    source_unavailable:"本次未能读取原件。请检查文件提供方后重试。",
    page_unavailable:"未能读取该页，保留了当前编辑页。请重试。",
    render_limits_exceeded:"该原件超出本机渲染资源上限。原件未改动。",
    samsung_renderer_unavailable:"未找到可用的三星笔记转换程序，未创建空白日志。",
    busy:"当前有其他操作进行中，请稍后再试。",
  };
  return labels[code] || (error.outcome_unknown
    ? "操作结果未确认。原稿或恢复副本可能仍在目录中；请检查状态，不要重复提交。当前编辑内容保留。"
    : `未能完成操作，当前编辑内容保留。请检查原文件夹与授权（${code || "不可用"}）。`);
}
function scopeStamp() { return [visibility, directory.generation]; }
function sameScope(stamp) {
  return foreground && !pendingStatus && visibility === stamp[0] && directory.generation === stamp[1];
}
function scopeError(error) {
  const code = (error.code || error.message || "").replace("mobile.journal.", "");
  if (code === "system_write_permission_denied") {
    if (directory.binding) setDirectory({...directory, state: "write_authorization_required"});
  } else if (["binding_changed", "authorization_required", "selection_required", "system_permission_denied",
    "scope_changed", "component.scope_changed", "component.page.scope_changed"].includes(code)) {
    setDirectory({state: code, folder: message(error)});
  }
}
async function call(operation, request = {}, owner = null) {
  if (!/^journal\.(entries|sources)\./.test(operation)) return invokeHost(operation, request);
  if (!canRead(owner)) throw Error("mobile.journal.binding_changed");
  const writing = writeOperations.has(operation), stamp = scopeStamp();
  if (writing && !canWrite(owner)) throw Error("mobile.journal.system_write_permission_denied");
  let result;
  try { result = await invokeHost(operation, {...request, binding_id: owner}); }
  catch (error) {
    if (writing && error.outcome_unknown && current && entryBinding === owner) {
      locked = true;
      hideRecovery();
      $("inspect").hidden = false;
    }
    if (sameScope(stamp)) scopeError(error);
    else if (!writing) throw Error(superseded);
    throw error;
  }
  // The document picker legitimately crosses foreground transitions; its token is still bound to owner.
  if (!writing && operation !== "journal.sources.pick" && operation !== "journal.entries.organize" && !sameScope(stamp))
    throw Error(superseded);
  return result;
}
function ask(title, text, action, dangerous = false) {
  if (decision) return Promise.resolve(false);
  $("decision-title").textContent = title; $("decision-text").textContent = text;
  $("confirm-decision").textContent = action; $("confirm-decision").classList.toggle("danger", dangerous);
  $("decision").showModal(); return new Promise(resolve => { decision = resolve; });
}
function closeDecision(result) {
  $("decision").close(); const resolve = decision; decision = null; resolve?.(result);
}
$("cancel-decision").onclick = () => closeDecision(false);
$("confirm-decision").onclick = () => closeDecision(true);
$("decision").addEventListener("cancel", event => { event.preventDefault(); closeDecision(false); });

function renderEntry(entry, page) {
  const row = document.createElement("button"); row.className = "entry";
  row.dataset.search=[entry.title,entry.date].join(" ").toLocaleLowerCase();
  const date = document.createElement("span"); date.className = "entry-date";
  const day = document.createElement("span"); day.className = "entry-day";
  day.textContent = entry.date ? entry.date.slice(5).replace("-", "/") : "待确认";
  const year = document.createElement("span"); year.className = "entry-year";
  year.textContent = entry.date?.slice(0, 4) || ""; date.append(day, year);
  const content = document.createElement("span"); content.className = "entry-content";
  const title = document.createElement("span"); title.className = "entry-title"; title.textContent = entry.title || "无标题日志";
  const state = document.createElement("span"); state.className = "entry-preview";
  state.textContent = entry.unavailable ? "文件无法确认，需检查" : entry.recovery ? "上次保存未完成或未确认" :
    ({text:"文本",photo:"照片",samsung:"三星笔记",huawei:"华为笔记"}[entry.kind]||"文本")+" · "+(entry.page_count||1)+" 页";
  content.append(title, state); row.append(date, content);
  row.onclick = () => run(async () => {
    if (directory.page === page && canRead(page.binding)) await openEntry(entry.id, {owner: page.binding});
  });
  return row;
}
function clearEntries(text) {
  directory.page = null;
  $("entries").replaceChildren();
  $("count").textContent = $("other-files").textContent = "";
  $("other-files").hidden = $("more").hidden = true;
  $("empty").textContent = text;
  $("empty").hidden = false;
}
async function loadEntries(reset = true) {
  const owner = directory.binding, view = reset ? {binding: owner} : directory.page;
  if (!canRead(owner) || !reset && view?.nextOffset == null) return;
  if (reset) clearEntries("正在读取日志目录…");
  let page;
  try { page = await call("journal.entries.list", {offset: reset ? 0 : view.nextOffset}, owner); }
  catch (error) {
    if (reset && isBound(owner)) clearEntries(error.message === superseded ? "请刷新读取日志目录。" : "日志目录读取失败，请刷新重试。");
    throw error;
  }
  for (const entry of page.entries) $("entries").append(renderEntry(entry, view));
  filterEntries();
  directory.page = view; view.nextOffset = page.next_offset;
  $("count").textContent = `${page.total} 篇`;
  $("empty").hidden = page.total !== 0;
  $("empty").textContent = page.other_file_count ? "未发现可确认的日志；目录另有其他文件。" : "还没有日志";
  $("other-files").hidden = !page.other_file_count;
  $("other-files").textContent = `另有 ${page.other_file_count} 个其他文件或目录，未改动：${page.other_files.join("、")}`;
  $("more").hidden = view.nextOffset == null;
}
function setDirectory({binding = null, state, folder}) {
  const changed = directory.binding !== binding;
  const regainedWrite = state === "ready" && directory.state === "write_authorization_required";
  if (changed || !binding) {
    directory.generation++;
    clearEntries(binding ? "请刷新读取日志目录。" : "日志目录暂不可读。");
  }
  if (current && (changed || regainedWrite)) needsEntryCheck = true;
  Object.assign(directory, {binding, state, folder});
}
async function checkStorage() {
  const stamp = scopeStamp();
  let status;
  try { status = await call("journal.storage.status"); }
  catch (error) {
    if (!sameScope(stamp)) throw Error(superseded);
    setDirectory({state: "unavailable", folder: message(error)});
    throw error;
  }
  if (!sameScope(stamp)) throw Error(superseded);
  const binding = ["ready", "write_authorization_required"].includes(status.state) ? status.binding_id || null : null;
  setDirectory({binding, state: status.state, folder: binding ? `${status.folder} / ${status.relative_path}` :
    status.state === "selection_required" ? "请确认原 AI 文件夹" : "请到易辰框架授权 AI 文件夹"});
}
async function refreshStorage(full = false) {
  await checkStorage();
  if (canRead(directory.binding) && (full || firstList)) {
    firstList = false;
    try { await loadEntries(); }
    catch (error) {
      if (error.message === superseded) throw error;
      notify(message(error), "error");
    }
  }
  if (!current || !canRead(entryBinding)) return;
  if (full && book?.readingEntry) await openEntry(current.id, {owner: entryBinding, keepPage: true});
  else if (needsEntryCheck || full && !$("editor").hidden && (!newEntry || locked)) {
    if (newEntry && !locked) needsEntryCheck = false;
    else await openEntry(current.id, {owner: entryBinding, preserveDraft: true});
  }
}
function hideRecovery() {
  recovery = null;
  $("current-read").hidden=$("recovery-read").hidden=true;
  $("recovery").hidden = true;
}
function clearRecovery() {
  locked = false; hideRecovery(); $("inspect").hidden = true;
}
function adopt(entry, raw, rev, owner) {
  current = {...entry}; originalText = raw ?? null; revision = rev ?? null;
  entryBinding = owner; newEntry = needsEntryCheck = false;
  fields[0].value = entry.date; fields[1].value = entry.title; fields[2].value = entry.body??"";
  initial = snapshot(); clearRecovery(); $("remove").hidden = false;
  $("saved-at").textContent = "已保存到日志文件"; updateDraft();
}
function showEditor() {
  $("library").hidden = $("reader").hidden = $("importer").hidden = true; $("editor").hidden = false;
  window.scrollTo(0, 0); fields[1].focus({preventScroll:true});
}
function displayRecovery(value, owner) {
  const preview = recovery = {value, binding: owner, generation: directory.generation, entry: current};
  locked = true; $("recovery").hidden = false; $("inspect").hidden = false;
  const main = value.current, copy = value.recovery;
  $("current-preview").value = main?.entry?.body ?? main?.text ?? (main ? "此文件无法读取" : "主文件不存在");
  $("recovery-preview").value = copy?.entry?.body ?? copy?.text ?? "恢复副本无法读取";
  const verified = !!copy?.entry && (!main || !!main.entry || main.recoverable_partial);
  for(const [name,item] of [["current",main],["recovery",copy]]){
    const btn=$(name+"-read");btn.hidden=!item?.entry?.pages?.length;
    if(!btn.hidden)btn.onclick=()=>run(async()=>{
      if (recovery === preview && recoveryAvailable() && canRead(owner))
        await (await controller()).read(item.entry, item.revision, owner, 0, name);
    });
    if(item?.entry?.format_version===2)$(name+"-preview").value=item.entry.title+" · "+item.entry.page_count+" 页";
  }
  $("recovery-note").textContent = verified ? "请核对所见内容，草稿可能不完整。确认后才替换或删除；处理完成前不会再次保存此篇。"
    : "有文件无法确认完整格式，不会自动覆盖或删除。请在文件管理器中处理，页面中的编辑内容保留。";
  $("keep-current").hidden = !copy?.entry || !main?.entry;
  $("restore-backup").hidden = !verified || value.recovery_kind !== "backup";
  $("use-pending").hidden = !verified || value.recovery_kind !== "pending" || !!main;
  $("discard-pending").hidden = !(copy?.entry || copy?.recoverable_partial) || value.recovery_kind !== "pending" || !!main;
}
async function openEntry(id, {owner, preserveDraft=false, keepPage=false} = {}) {
  if (preserveDraft && entryBinding !== owner) throw Error("mobile.journal.binding_changed");
  const opened = await call("journal.entries.open", {id}, owner), main = opened.current;
  needsEntryCheck = false;
  hideRecovery();
  if (!preserveDraft) {
    const entry = main?.entry || opened.recovery?.entry;
    if (entry) adopt(entry, main?.text, main?.revision, owner);
    else {
      current = {id}; entryBinding = owner; newEntry = false; originalText = null; revision = null;
      fields[0].value = localDate(); fields[1].value = ""; fields[2].value = ""; initial = snapshot();
    }
    if(!opened.recovery_kind&&main?.entry){
      const reader = await controller();
      if(keepPage) await reader.refresh(main.entry,main.revision,owner);
      else await reader.read(main.entry,main.revision,owner);
      return;
    }
    showEditor();
  }
  if (opened.recovery_kind) displayRecovery(opened, owner);
  else if (main?.entry) {
    // Compare the stored base, not the unsaved fields or the v2 page manifest.
    const unchanged = revision !== null ? main.revision === revision :
      originalText !== null && main.text === originalText;
    if (unchanged) clearRecovery();
    else if (revision === null && originalText === null && !book?.editing && typeof main.entry.body === "string" &&
      JSON.stringify([main.entry.date,main.entry.title,main.entry.body]) === snapshot()) {
      adopt(main.entry,main.text,main.revision,owner);
    } else {
      locked = true; notify(message({code:"entry_changed"}), "error");
    }
  } else { locked = true; notify("文件无法确认完整格式，不会修改或删除。请在文件管理器中检查。", "error"); }
  updateDraft();
}
function updateDraft() {
  $("length").textContent = `${fields[2].value.length} / 20000`;
  $("edit-state").textContent = current && !isBound(entryBinding) ? "保留原目录草稿" :
    locked || needsEntryCheck ? "需检查文件" : snapshot() !== initial ? "未保存" :
    revision !== null || originalText !== null ? "已保存" : "新日志";
}
for (const field of fields) field.addEventListener("input", updateDraft);
async function run(action) {
  if (busy) return;
  setBusy(true);
  try { await action(); }
  catch (error) {
    if (error.message !== superseded) {
      notify(message(error), "error");
      if (current) $("inspect").hidden = false;
    }
  }
  finally { updateDraft(); setBusy(false); checkForeground(); }
}
$("create").onclick = () => {
  const owner = directory.binding;
  if (busy || !canRead(owner)) return;
  book?.clear(); revision=null;
  $("move-left").disabled=$("move-right").disabled=$("drop-page").disabled=true;
  $("current-read").hidden=$("recovery-read").hidden=true;
  current = {id:crypto.randomUUID().replaceAll("-", "")}; entryBinding = owner; originalText = null;
  newEntry = true; needsEntryCheck = false;
  fields[0].value = localDate(); fields[1].value = ""; fields[2].value = "";
  initial = snapshot(); locked = false; recovery = null; notify();
  $("remove").hidden = true; $("inspect").hidden = true; $("recovery").hidden = true; $("saved-at").textContent = "";
  showEditor(); updateDraft(); setBusy(false);
};
async function back() {
  if (decision) { closeDecision(false); return true; }
  if (busy) return true;
  if(book?.takesBack){await run(()=>book.back());return true;}
  if (!$("editor").hidden) {
    if (snapshot() !== initial && !await ask("放弃未保存的修改？", "返回后，这次页面修改不会保留；目录文件与恢复副本不会被删除。", "放弃修改", true)) return true;
    if(book?.editing && revision && !locked && !needsEntryCheck && canRead(entryBinding)){
      const saved=current.id, owner=entryBinding; await run(()=>openEntry(saved, {owner}));
    }
    else await run(library);
    return true;
  }
  return false;
}
$("back").onclick = back;
const presentation = window.yichenComponent;
window.yichenComponent = Object.freeze({...presentation, handleBack() {
  if (decision) { closeDecision(false); return true; }
  if (busy) return true;
  if ($("editor").hidden&&!book?.takesBack) return false;
  void back(); return true;
}});
$("entry-form").addEventListener("submit", event => {
  event.preventDefault();
  if (busy || !current || locked || needsEntryCheck || !canWrite(entryBinding) || !$("entry-form").reportValidity()) return;
  if ((!book||book.isText)&&!fields[2].value.trim()) { notify("请先填写当前页正文。", "error"); fields[2].focus(); return; }
  void run(async () => {
    const owner = entryBinding, typed=book?.draftShape();
    const result = await call("journal.entries.save", {id:current.id, date:fields[0].value, title:fields[1].value.trim(),
      ...(typed||{body:fields[2].value,original_text:originalText})}, owner);
    book?.clear();adopt(result.entry, result.original_text,result.revision,owner);
    if (result.state === "saved_cleanup_required") { locked = true; $("inspect").hidden = false; notify("已保存，恢复副本待处理。请检查状态，不要重复保存。", "error"); }
    else {
      notify("已保存到日志文件。");
      if (result.revision && result.entry.pages && canRead(owner)) await (await controller()).read(result.entry,result.revision,owner);
    }
    await refreshAfterWrite(owner, result.state === "saved_cleanup_required"
      ? "日志已保存，恢复副本待处理，列表刷新失败。请检查状态，不要重复保存。"
      : "日志已保存，但列表刷新失败。请刷新文件夹，不要重复保存。");
  });
});
async function refreshAfterWrite(owner, failed) {
  if (!canRead(owner)) return;
  try { await loadEntries(); }
  catch (error) { if (error.message !== superseded) notify(failed, "error"); }
}
async function confirmWrite(operation, payload, valid, title, text, action) {
  const owner = entryBinding, entry = current, stamp = scopeStamp(), baseRevision = revision, baseText = originalText;
  const currentIntent = () => sameScope(stamp) && current === entry && entryBinding === owner &&
    revision === baseRevision && originalText === baseText && canWrite(owner) && valid();
  if (!entry || !currentIntent() || !await ask(title, text, action, true)) return;
  if (currentIntent()) {
    await checkStorage();
    if (currentIntent()) return call(operation, payload, owner);
  }
  notify("目录或授权状态已变化，未执行本次操作。请检查状态后再操作。", "error");
}
$("remove").onclick = () => run(async () => {
  const owner = entryBinding;
  const result = await confirmWrite("journal.entries.delete",
    {id:current?.id, ...(revision ? {revision} : {original_text: originalText})},
    () => !locked && !needsEntryCheck && !$("remove").hidden,
    "删除这篇日志？", "确认后将实际删除目录中的这篇文件，无法恢复。", "删除日志");
  if (!result) return;
  showLibrary(); notify("日志文件已删除。");
  await refreshAfterWrite(owner, "日志已删除，但列表刷新失败。请刷新文件夹确认。");
});
$("inspect").onclick = () => run(async () => {
  if (current && canRead(entryBinding)) await openEntry(current.id, {owner: entryBinding, preserveDraft: true});
});
for (const [id, action, label] of recoveryActions) {
  $(id).onclick = () => run(async () => {
    const preview = recovery, owner = entryBinding;
    if (!preview || $(id).hidden) return;
    const {recovery: copy, current: main} = preview.value;
    const refs = copy.revision ? {current_revision: main?.revision ?? null, recovery_revision: copy.revision} :
      {current_text: main?.text ?? null, recovery_text: copy.text};
    const result = await confirmWrite("journal.entries.recover", {id: current.id, action, ...refs},
      () => recovery === preview && recoveryAvailable(),
      "处理恢复副本？", `${label}。页面尚未保存的编辑不会自动合并。`, "确认处理");
    if (!result) return;
    if (result.state === "discarded") showLibrary();
    else adopt(result.entry, result.original_text, result.revision, owner);
    notify("恢复副本已处理。");
    await refreshAfterWrite(owner, "恢复副本已处理，但列表刷新失败。请刷新文件夹确认。");
  });
}
$("more").onclick = () => run(() => loadEntries(false));
$("refresh").onclick = () => run(async () => { notify(); await refreshStorage(true); });
$("choose-folder").onclick = () => run(async () => {
  await call("journal.storage.choose");
  notify("已请求选择或补权。当前稿件保留；完成后可刷新检查授权。");
});
function checkForeground() {
  if (!foreground || busy || !pendingStatus) return;
  pendingStatus = false;
  void run(() => refreshStorage());
}
onForegroundChange(active => {
  if (foreground === active) return;
  foreground = active;
  visibility++;
  pendingStatus = active;
  updateControls();
  checkForeground();
});
updateControls();
