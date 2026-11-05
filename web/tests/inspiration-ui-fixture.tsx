import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { ArrowLeft } from "lucide-react";
import { InspirationGeneratorController } from "../../components/inspiration/upstream/components/system/yichen.inspiration_generator/frontend/controller.js";
import { InspirationGeneratorView } from "../../components/inspiration/mobile/view.js";
import { createMobileHostPorts, type Invoke } from "../../components/inspiration/mobile/host-adapter.js";
import { createInspirationPresentationPort } from "../../components/inspiration/mobile/presentation.js";
import { MobileTextSave } from "../../components/inspiration/mobile/text-save.js";
import { cloneTemplate, emptyRichDocument, type GenerationSession, type InspirationInstanceStatePort, type InspirationViewStage, type InspirationViewState } from "../../components/inspiration/upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import { DEFAULT_INSPIRATION_TEMPLATE } from "../../components/inspiration/upstream/components/system/yichen.inspiration_generator/frontend/template-model.js";
import "../src/shell.css";
import "../../components/inspiration/upstream/components/system/yichen.inspiration_generator/frontend/inspiration-generator.css";
import "../../components/inspiration/mobile/mobile.css";

// Test-only data in the real controller. getSnapshot and subscribe read the same session.
// The native bar below is a layout replica, not evidence of Android host execution.
const params = new URLSearchParams(location.search);
const stage = (params.get("stage") ?? "setup") as InspirationViewStage;
const state = params.get("state") ?? "complete";
const template = cloneTemplate(DEFAULT_INSPIRATION_TEMPLATE);
const calls: Array<{ operation: string; payload: Record<string, unknown> }> = [];
const messages: string[] = [];
let cancelSave = true;
let exported = 0;
let revision = 1;
const invoke: Invoke = async (operation, payload) => {
  calls.push({ operation, payload });
  if (operation === "file_export.save_text") return { saved: !cancelSave, display_name: "测试灵感.txt" };
  if (operation === "file_picker.select_images") return { attachments: [] };
  if (operation === "clipboard.write_text" || operation === "presentation.busy") return {};
  if (operation === "notification.publish") { messages.push(String(payload.message)); return {}; }
  throw new Error("fixture.workbench_unavailable");
};
const host = createMobileHostPorts(invoke);
const controller = new InspirationGeneratorController({ template, workbench: host.workbench,
  createRequestId: () => crypto.randomUUID(), wait: async () => {} });
if (state === "attachment") {
  template.fields[0]!.explanation.parts.push({ kind: "image", dataUrl: "data:image/png;base64,", alt: "失效参考图", legacy_inline: true });
}
if (params.get("long") === "true") {
  template.row_axis.entries[0]!.label = "一段需要完整保留且可以正常换行的中文主题名称";
  const oldLabel = template.fields[0]!.label;
  template.fields[0]!.label = "人物身份与隐秘的长期目标";
  template.combination_pattern = template.combination_pattern.replaceAll(`{${oldLabel}}`, `{${template.fields[0]!.label}}`);
}
if (stage !== "setup" && state !== "empty") {
  const rounds = Number(params.get("rounds") ?? 1);
  const session: GenerationSession = { schema_version: "1", generation_session_id: "fixture-generation",
    template: cloneTemplate(template), extra_prompt: emptyRichDocument(), target_rounds: rounds,
    phase: state === "running" ? "generating" : state === "error" ? "completed_with_failures" : stage === "combine" ? "combine" : "completed",
    stop_requested: false, cache_limit_reached: false,
    rounds: Array.from({ length: rounds }, (_, roundIndex) => ({
      round_id: `fixture-round-${roundIndex}`, round_index: roundIndex + 1,
      status: state === "running" ? "running" : state === "error" ? "validation_failed" : "accepted",
      attempts: [], attempt_history: [], rejected_rows: [],
      rows: state === "running" ? [] : template.row_axis.entries.map((entry, rowIndex) => ({
        round_id: `fixture-round-${roundIndex}`, round_index: roundIndex + 1,
        row_entry_id: entry.row_entry_id, candidate_revision: 2,
        values: Object.fromEntries(template.fields.map((field, index) => [field.field_id,
          `${field.label}：第${roundIndex + 1}轮第${rowIndex + 1}项，完整的中文灵感内容。\n保留人物经历、动机与细节，不使用截断的摘要。${index === 0 ? "长内容测试".repeat(12) : ""}`])),
        combined_text: `第${roundIndex + 1}轮第${rowIndex + 1}项｜${entry.label}\n${"完整组合结果，保留正文与全部创作细节。\n".repeat(8)}末尾标记-${roundIndex}-${rowIndex}`,
        status: "valid",
        ...(state === "history" && rowIndex === 0 ? { rejected_history: [{ candidate_revision: 1,
          values: Object.fromEntries(template.fields.map(field => [field.field_id, "上一版被否决的完整内容"])),
          combined_text: "上一版组合结果", reason: "用户否决此条" }] } : {}),
      })),
      candidate_revisions: Object.fromEntries(template.row_axis.entries.map(entry => [entry.row_entry_id, 2])),
      ...(state === "error" ? { last_error: "本轮结果字段校验失败，已有结果仍然保留。" } : {}),
    })), created_at: "2026-10-16T00:00:00.000Z", updated_at: "2026-10-16T00:00:00.000Z" };
  if (state === "error") {
    session.rounds = [];
    session.last_error = "本轮结果字段校验失败，已清空结果，可重新生成。";
  }
  Reflect.set(controller, "session", session);
}
let viewState: InspirationViewState = { draft: cloneTemplate(template), extra_prompt: emptyRichDocument(), rounds_input: 5,
  stage, template_library: [cloneTemplate(template)], selected_template_id: template.template_id };
const statePort: InspirationInstanceStatePort = { getViewState: () => viewState,
  updateViewState(next) { viewState = next; revision++; }, getContentRevision: () => revision,
  markExported() { exported++; } };
const presentation = createInspirationPresentationPort();
Object.assign(window, { inspirationFixture: { controller, presentation, calls, messages,
  getViewState: () => viewState, getExported: () => exported, setCancelSave: (value: boolean) => { cancelSave = value; } } });

function Fixture() {
  const [header, setHeader] = useState(presentation.getPresentation());
  const native = params.get("host") === "native";
  useEffect(() => presentation.onPresentationChange(value => {
    setHeader(value);
    presentation.setHostNavigationAvailable(native);
  }), [native]);
  return <><header className="fixture-native-header"><button aria-label="返回" title="返回"><ArrowLeft aria-hidden="true" size={20} /></button>
    {native ? <nav aria-label="原生顶栏示意">{header.stages.map(item => <button key={item.id}
      disabled={!item.enabled} aria-pressed={header.selectedStage === item.id}
      onClick={() => presentation.setStage(item.id)}>{item.label}</button>)}</nav> : <h1>灵感</h1>}</header>
    <main className="ig-mobile-root" data-display-percent={params.get("display") ?? "100"}>
      <InspirationGeneratorView host={host} controller={controller} statePort={statePort} presentationPort={presentation}
        exportTools={(snapshot, currentStage) => <MobileTextSave invoke={invoke} snapshot={snapshot} stage={currentStage} statePort={statePort} />} />
    </main></>;
}
createRoot(document.getElementById("fixture")!).render(<Fixture />);
