import { useRef, useState } from "react";
import { Copy, Save } from "lucide-react";
import type { ComponentSnapshot, InspirationInstanceStatePort, InspirationViewStage } from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import type { Invoke } from "./host-adapter.js";
import { combinedTextForExport, copyCombinedText, saveCombinedText } from "./text-export.js";

export function MobileTextSave({ invoke, snapshot, stage, statePort }: {
  invoke: Invoke;
  snapshot: ComponentSnapshot;
  stage: InspirationViewStage;
  statePort: InspirationInstanceStatePort;
}) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [notice, setNotice] = useState("");
  const available = Boolean(combinedTextForExport(snapshot, stage));
  async function copy() {
    try {
      if (await copyCombinedText(invoke, snapshot, stage)) setNotice("已复制组合结果");
    } catch { setNotice("复制失败，组合结果仍保留。"); }
  }
  async function save() {
    if (savingRef.current || !available) return;
    const revision = statePort.getContentRevision();
    savingRef.current = true;
    setSaving(true);
    setNotice("");
    try {
      const result = await saveCombinedText(invoke, snapshot, stage,
        name || snapshot.session?.template.name || "灵感组合");
      if (result.saved) {
        statePort.markExported(revision);
        setNotice(`已保存${result.display_name ? `：${result.display_name}` : ""}`);
      }
    } catch { setNotice("保存失败，组合结果仍保留。"); }
    finally { savingRef.current = false; setSaving(false); }
  }
  return <section className="ig-mobile-save" aria-label="保存 TXT">
    <label>文件名<input aria-label="TXT 文件名" value={name}
      placeholder={snapshot.session?.template.name} maxLength={120}
      onChange={event => setName(event.target.value)} disabled={saving} /></label>
    <button type="button" title="保存 TXT" disabled={!available || saving} onClick={() => { void save(); }}>
      <Save size={18} aria-hidden="true" />{saving ? "正在保存" : "保存 TXT"}
    </button>
    <button type="button" title="复制组合结果" aria-label="复制组合结果" disabled={!available || saving} onClick={() => { void copy(); }}>
      <Copy size={18} aria-hidden="true" />
    </button>
    {notice ? <p role="status">{notice}</p> : null}
  </section>;
}
