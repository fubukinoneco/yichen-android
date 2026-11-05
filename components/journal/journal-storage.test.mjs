import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";
import test from "node:test";

const source = (await readFile(new URL("src/main.js", import.meta.url), "utf8")).replace(/^import[^\n]+\n/, "");
const settle = async () => { for (let step = 0; step < 8; step++) await new Promise(setImmediate); };

function fixture(handler) {
  class Element {
    value = ""; textContent = ""; hidden = false; disabled = false; dataset = {}; children = []; listeners = {};
    classList = {toggle() {}};
    addEventListener(name, callback) { this.listeners[name] = callback; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    reportValidity() { return true; }
    focus() {}
  }
  const elements = new Map();
  const get = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
  get("editor").hidden = true;
  let foreground;
  const calls = [];
  vm.runInNewContext(source, {
    document:{getElementById:get, querySelectorAll:() => [...elements.values()], createElement:() => new Element()},
    window:{yichenComponent:{}, scrollTo() {}},
    crypto:{randomUUID:() => "01234567-89ab-cdef-0123-456789abcdef"},
    invokeHost(operation, request) { calls.push({operation, request}); return handler(operation, request); },
    onForegroundChange(callback) { foreground = callback; },
    indexedDB:{open() { assert.fail("The native edition must not read or migrate a page cache"); }},
    console, Date,
  });
  return {get, calls, active:() => foreground(true), submit:() => get("entry-form").listeners.submit({preventDefault() {}})};
}
const entry = {id:"0123456789abcdef0123456789abcdef", date:"2026-10-22", title:"Fixture", body:"Draft body"};
function common(operation) {
  if (operation === "journal.storage.status") return {state:"ready", binding_id:"fixture-binding", folder:"AI", relative_path:"beichendata/日志"};
  if (operation === "journal.entries.list") return {entries:[], total:0, next_offset:null, other_file_count:0, other_files:[]};
  throw new Error(`Unexpected ${operation}`);
}

test("one save in flight; verified save with cleanup failure is not resubmitted", async () => {
  let finish;
  const page = fixture(operation => operation === "journal.entries.save" ? new Promise(resolve => { finish = resolve; }) : Promise.resolve(common(operation)));
  page.active(); await settle();
  page.get("create").onclick();
  page.get("title").value = entry.title; page.get("body").value = entry.body;
  page.submit(); page.submit(); await settle();
  assert.equal(page.calls.filter(call => call.operation === "journal.entries.save").length, 1);
  assert.equal(page.get("save").disabled, true);
  finish({state:"saved_cleanup_required", entry, original_text:"verified raw"}); await settle();
  assert.match(page.get("feedback").textContent, /已保存.*恢复副本/);
  page.submit(); await settle();
  assert.equal(page.calls.filter(call => call.operation === "journal.entries.save").length, 1);
  assert.equal(page.get("body").value, entry.body);
  assert.equal(page.get("inspect").hidden, false);
});

test("unknown save preserves draft; a partial candidate requires an explicit recovery confirmation", async () => {
  const page = fixture((operation, request) => {
    if (operation === "journal.entries.save") return Promise.reject(Object.assign(new Error("mobile.journal.write_unconfirmed"), {outcome_unknown:true}));
    if (operation === "journal.entries.open") return Promise.resolve({id:entry.id, recovery_kind:"backup", current:{text:"", entry:null, recoverable_partial:true}, recovery:{text:"old raw", entry}});
    if (operation === "journal.entries.recover") {
      assert.equal(request.action, "restore_backup"); assert.equal(request.current_text, "");
      return Promise.resolve({state:"saved", entry, original_text:"old raw"});
    }
    return Promise.resolve(common(operation));
  });
  page.active(); await settle(); page.get("create").onclick();
  page.get("body").value = "unsaved failure draft";
  page.submit(); await settle();
  assert.equal(page.get("body").value, "unsaved failure draft");
  page.submit(); await settle();
  assert.equal(page.calls.filter(call => call.operation === "journal.entries.save").length, 1);
  page.get("inspect").onclick(); await settle();
  assert.equal(page.get("body").value, "unsaved failure draft");
  assert.equal(page.get("restore-backup").hidden, false);
  const recovering = page.get("restore-backup").onclick(); await settle();
  assert.equal(page.calls.filter(call => call.operation === "journal.entries.recover").length, 0);
  assert.equal(page.get("decision").open, true);
  page.get("confirm-decision").onclick(); await recovering; await settle();
  assert.equal(page.calls.filter(call => call.operation === "journal.entries.recover").length, 1);
  assert.equal(page.get("body").value, entry.body);
});

test("Back cancellation retains an unsaved draft and makes no storage mutation", async () => {
  const page = fixture(operation => Promise.resolve(common(operation)));
  page.active(); await settle(); page.get("create").onclick(); page.get("body").value = "keep me";
  const back = page.get("back").onclick(); await settle(); page.get("cancel-decision").onclick(); await back;
  assert.equal(page.get("editor").hidden, false); assert.equal(page.get("body").value, "keep me");
  assert.equal(page.calls.some(call => /\.(save|delete|recover)$/.test(call.operation)), false);
});
