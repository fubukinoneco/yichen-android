import type { ComponentSnapshot, InspirationViewStage } from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import type { Invoke } from "./host-adapter.js";

export function combinedTextForExport(snapshot: ComponentSnapshot, stage: InspirationViewStage): string {
  if (stage !== "combine" || snapshot.session?.phase !== "combine") return "";
  // Use the unchanged original parser's output, including off-page valid rows.
  return snapshot.session.rounds.flatMap((round) => round.rows
    .filter((row) => row.status === "valid" && row.combined_text.trim().length > 0)
    .map((row) => row.combined_text)).join("\n\n");
}

export function textFileName(value: string): string {
  const name = value.replace(/[\u0000-\u001f\u007f/\\:*?"<>|]/gu, " ").trim().slice(0, 120);
  return `${name.replace(/\.txt$/iu, "") || "灵感组合"}.txt`;
}

export async function saveCombinedText(invoke: Invoke, snapshot: ComponentSnapshot,
  stage: InspirationViewStage, suggestedName: string) {
  const text = combinedTextForExport(snapshot, stage);
  if (!text) return { saved: false };
  const result = await invoke("file_export.save_text", { suggested_name: textFileName(suggestedName), text });
  if (typeof result.saved !== "boolean" || (result.display_name !== undefined && typeof result.display_name !== "string"))
    throw new Error("inspiration.invalid_text_export_result");
  return result as { saved: boolean; display_name?: string };
}

export async function copyCombinedText(invoke: Invoke, snapshot: ComponentSnapshot, stage: InspirationViewStage) {
  const text = combinedTextForExport(snapshot, stage);
  if (!text) return false;
  await invoke("clipboard.write_text", { text });
  return true;
}
