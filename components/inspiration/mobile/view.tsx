import {
  ArrowDown,
  ArrowUp,
  Cat,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  ImagePlus,
  MoreVertical,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import {
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { compileTemplateCombination } from "../upstream/components/system/yichen.inspiration_generator/frontend/combination-parser.js";
import { InspirationGeneratorController } from "../upstream/components/system/yichen.inspiration_generator/frontend/controller.js";
import {
  type ComponentHostPorts,
  type InspirationGeneratorProps,
  type PromptImageAttachment,
  releasePromptImagePreviews,
} from "../upstream/components/system/yichen.inspiration_generator/frontend/host-ports.js";
import {
  type ComponentSnapshot,
  cloneRichDocument,
  cloneTemplate,
  emptyRichDocument,
  type GeneratedRow,
  type GenerationField,
  type InspirationViewStage,
  localIdFactory,
  type RichDocument,
  type RoundState,
  type RowEntry,
  recordValue,
  type TemplateDefinition,
} from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import {
  BUILT_IN_TEMPLATES,
  createEmptyTemplate,
  DEFAULT_INSPIRATION_TEMPLATE,
  validateTemplate,
} from "../upstream/components/system/yichen.inspiration_generator/frontend/template-model.js";
import type { InspirationPresentationPort } from "./presentation.js";

// Android owns this presentation branch; controller, validation and persistence stay upstream.

type SelectedPromptImage = PromptImageAttachment;
const RESULT_PAGE_SIZE = 50;
const ROUND_STATUS_PAGE_SIZE = 50;
const TEMPLATE_LIBRARY_CACHE_LIMIT_BYTES = 2 * 1024 * 1024;

function templateLibraryFitsCache(templates: TemplateDefinition[]): boolean {
  return (
    new TextEncoder().encode(JSON.stringify(templates)).byteLength <=
    TEMPLATE_LIBRARY_CACHE_LIMIT_BYTES
  );
}

function useController(
  host: ComponentHostPorts,
  template: TemplateDefinition,
  providedController?: InspirationGeneratorController,
) {
  const controllerRef = useRef<InspirationGeneratorController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current =
      providedController ??
      new InspirationGeneratorController({
        template,
        workbench: host.workbench,
        createRequestId: host.createRequestId,
        wait: host.wait,
      });
  }
  const controller = controllerRef.current;
  const [snapshot, setSnapshot] = useState<ComponentSnapshot>(() =>
    controller.getSnapshot(),
  );
  useEffect(() => controller.subscribe(setSnapshot), [controller]);
  return { controller, snapshot };
}

function FileImageButton({
  host,
  onAdd,
  label = "插入图片",
}: {
  host: ComponentHostPorts;
  onAdd: (images: SelectedPromptImage[]) => void;
  label?: string;
}) {
  const [selecting, setSelecting] = useState(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const selectImages = async () => {
    if (selecting) return;
    setSelecting(true);
    try {
      const images = await host.selectPromptImages();
      if (!mountedRef.current) {
        releasePromptImagePreviews(images);
        return;
      }
      if (images.length) onAdd(images);
    } catch (error) {
      if (mountedRef.current) {
        host.notify(
          error instanceof Error ? error.message : "图片选择失败。",
          "error",
        );
      }
    } finally {
      if (mountedRef.current) setSelecting(false);
    }
  };
  return (
    <button
      aria-busy={selecting}
      aria-label={label}
      className="ig-icon-button"
      disabled={selecting}
      type="button"
      title={label}
      onClick={() => void selectImages()}
    >
      <ImagePlus aria-hidden="true" size={15} />
    </button>
  );
}

function RichDocumentEditor({
  host,
  value,
  onChange,
  label,
  promptImagePreviews,
  rememberPromptImagePreviews,
  reattachRequiredAssetIds,
  compact = false,
}: {
  host: ComponentHostPorts;
  value: RichDocument;
  onChange: (value: RichDocument) => void;
  label: string;
  promptImagePreviews: ReadonlyMap<string, PromptImageAttachment>;
  rememberPromptImagePreviews: (
    images: readonly PromptImageAttachment[],
  ) => void;
  reattachRequiredAssetIds: ReadonlySet<string>;
  compact?: boolean;
}) {
  const editorId = useId();
  const ImagePreview = host.ImagePreview;
  const text = value.parts
    .filter((part) => part.kind === "text")
    .map((part) => part.text ?? "")
    .join("");
  const images = value.parts.filter((part) => part.kind === "image");
  const updateText = (nextText: string) => {
    onChange({
      parts: [
        { kind: "text", text: nextText },
        ...images.map((part) => ({ ...part })),
      ],
    });
  };
  const addImages = (selected: SelectedPromptImage[]) => {
    rememberPromptImagePreviews(selected);
    onChange({
      parts: [
        { kind: "text", text },
        ...images.map((part) => ({ ...part })),
        ...selected.map((image) => ({
          kind: "image" as const,
          asset_ref: image.binding.asset_id,
          binding: image.binding,
          alt: image.binding.handle.display_name,
        })),
      ],
    });
  };
  const replaceImage = (
    imageIndex: number,
    selected: SelectedPromptImage[],
  ) => {
    const replacement = selected.at(0);
    if (!replacement) return;
    rememberPromptImagePreviews(selected);
    onChange({
      parts: [
        { kind: "text", text },
        ...images.flatMap((part, index) => {
          if (index !== imageIndex) return [{ ...part }];
          return [
            {
              kind: "image" as const,
              asset_ref: replacement.binding.asset_id,
              binding: replacement.binding,
              alt: replacement.binding.handle.display_name,
            },
            ...selected.slice(1).map((image) => ({
              kind: "image" as const,
              asset_ref: image.binding.asset_id,
              binding: image.binding,
              alt: image.binding.handle.display_name,
            })),
          ];
        }),
      ],
    });
  };
  return (
    <div className={`ig-rich-editor${compact ? " is-compact" : ""}`}>
      <label className="ig-editor-label" htmlFor={editorId}>
        {label}
      </label>
      <textarea
        id={editorId}
        value={text}
        onChange={(event) => updateText(event.target.value)}
        placeholder="输入文字说明"
      />
      <div className="ig-media-strip">
        {images.map((part, index) => {
          const preview =
            "binding" in part
              ? promptImagePreviews.get(part.asset_ref)
              : undefined;
          const reattachRequired =
            "binding" in part && reattachRequiredAssetIds.has(part.asset_ref);
          const expired =
            "binding" in part &&
            part.binding.handle.expires_at_unix_ms <= Date.now();
          return (
            <span
              className="ig-media-chip"
              key={`${part.alt ?? "image"}-${index}`}
              data-state={
                "dataUrl" in part
                  ? "legacy"
                  : reattachRequired
                    ? "reattach"
                    : expired
                      ? "expired"
                      : "ready"
              }
            >
              {preview?.previewBytes !== null &&
              preview?.previewBytes !== undefined ? (
                <ImagePreview
                  alt=""
                  bytes={preview.previewBytes}
                  mimeType={
                    "binding" in part
                      ? part.binding.handle.mime_type
                      : "image/unknown"
                  }
                />
              ) : (
                <ImagePlus aria-hidden="true" size={14} />
              )}
              {part.alt || `图片 ${index + 1}`}
              {"dataUrl" in part ? (
                <small>旧图片需重新附加后才能提交</small>
              ) : reattachRequired ? (
                <small>图片授权已失效，请重新附加</small>
              ) : expired ? (
                <small>图片已过期，请重新附加</small>
              ) : null}
              <FileImageButton
                host={host}
                label="重新附加图片"
                onAdd={(selected) => replaceImage(index, selected)}
              />
              <button
                aria-label={`移除${part.alt || `图片 ${index + 1}`}`}
                type="button"
                title="移除图片"
                onClick={() =>
                  onChange({
                    parts: [
                      { kind: "text", text },
                      ...images
                        .filter((_, imageIndex) => imageIndex !== index)
                        .map((item) => ({ ...item })),
                    ],
                  })
                }
              >
                <X aria-hidden="true" size={12} />
              </button>
            </span>
          );
        })}
        <FileImageButton host={host} onAdd={addImages} />
        <span className="ig-media-hint">可附加一张或多张参考图片</span>
      </div>
    </div>
  );
}

function SectionHeading({
  icon,
  title,
  hint,
}: {
  icon: ReactNode;
  title: string;
  hint?: string;
}) {
  return (
    <div className="ig-section-heading">
      <span className="ig-section-icon" aria-hidden="true">
        {icon}
      </span>
      <div>
        <h2>{title}</h2>
        {hint ? <p>{hint}</p> : null}
      </div>
    </div>
  );
}

function SetupView({
  host,
  panelId,
  labelledBy,
  draft,
  setDraft,
  extraPrompt,
  setExtraPrompt,
  rounds,
  setRounds,
  onGenerate,
  onGenerateBatch,
  onSaveTemplate,
  busy,
  errors,
  promptImagePreviews,
  rememberPromptImagePreviews,
  reattachRequiredAssetIds,
}: {
  host: ComponentHostPorts;
  panelId: string;
  labelledBy: string;
  draft: TemplateDefinition;
  setDraft: (next: TemplateDefinition) => void;
  extraPrompt: RichDocument;
  setExtraPrompt: (next: RichDocument) => void;
  rounds: number;
  setRounds: (next: number) => void;
  onGenerate: () => void;
  onGenerateBatch: () => void;
  onSaveTemplate: () => void;
  busy: boolean;
  errors: string[];
  promptImagePreviews: ReadonlyMap<string, PromptImageAttachment>;
  rememberPromptImagePreviews: (
    images: readonly PromptImageAttachment[],
  ) => void;
  reattachRequiredAssetIds: ReadonlySet<string>;
}) {
  const roundHelpId = useId();
  const placeholderSelectId = useId();
  const updateDraft = (mutate: (next: TemplateDefinition) => void) => {
    const next = cloneTemplate(draft);
    mutate(next);
    setDraft(next);
  };
  const updateRow = (index: number, mutate: (entry: RowEntry) => void) => {
    updateDraft((next) => {
      const entry = next.row_axis.entries.at(index);
      if (entry) mutate(entry);
    });
  };
  const updateField = (
    index: number,
    mutate: (field: GenerationField) => void,
  ) => {
    updateDraft((next) => {
      const field = next.fields.at(index);
      if (field) mutate(field);
    });
  };
  const addRow = () =>
    updateDraft((next) => {
      next.row_axis.entries.push({
        row_entry_id: localIdFactory.next("row"),
        label: "新行条目",
        description: "",
        order: next.row_axis.entries.length,
      });
    });
  const addField = () =>
    updateDraft((next) => {
      next.fields.push({
        field_id: localIdFactory.next("field"),
        label: "新字段",
        explanation: emptyRichDocument(),
        required: true,
        max_length: 240,
        order: next.fields.length,
      });
    });
  const moveRow = (index: number, direction: -1 | 1) =>
    updateDraft((next) => {
      const target = index + direction;
      if (target < 0 || target >= next.row_axis.entries.length) return;
      const current = next.row_axis.entries.at(index);
      const destination = next.row_axis.entries.at(target);
      if (!current || !destination) return;
      next.row_axis.entries.splice(index, 1, destination);
      next.row_axis.entries.splice(target, 1, current);
      next.row_axis.entries.forEach((entry, order) => {
        entry.order = order;
      });
    });
  const moveField = (index: number, direction: -1 | 1) =>
    updateDraft((next) => {
      const target = index + direction;
      if (target < 0 || target >= next.fields.length) return;
      const current = next.fields.at(index);
      const destination = next.fields.at(target);
      if (!current || !destination) return;
      next.fields.splice(index, 1, destination);
      next.fields.splice(target, 1, current);
      next.fields.forEach((field, order) => {
        field.order = order;
      });
    });
  const insertPlaceholder = (value: string) => {
    if (!value) return;
    const placeholder =
      value === `axis:${draft.row_axis.axis_id}`
        ? `{${draft.row_axis.label}}`
        : `{${draft.fields.find((field) => `field:${field.field_id}` === value)?.label ?? ""}}`;
    if (placeholder === "{}") return;
    updateDraft((next) => {
      next.combination_pattern = `${next.combination_pattern}${placeholder}`;
    });
  };
  const combination = compileTemplateCombination(draft);
  const roundsValid = Number.isSafeInteger(rounds) && rounds > 0;
  const documentNeedsAttention = (document: RichDocument) => document.parts.some(part =>
    part.kind === "image" && ("dataUrl" in part || reattachRequiredAssetIds.has(part.asset_ref) ||
      part.binding.handle.expires_at_unix_ms <= Date.now()));
  const fieldsNeedAttention = draft.fields.some(field => documentNeedsAttention(field.explanation));
  return (
    <main
      aria-busy={busy}
      aria-labelledby={labelledBy}
      className="ig-main ig-setup-view"
      id={panelId}
      role="tabpanel"
    >
      <fieldset className="ig-settings-fieldset" disabled={busy}>
        <div className="ig-setup-grid">
          <section className="ig-panel ig-template-panel">
            <details className="ig-template-name">
              <summary>模板名称 · {draft.name || "未命名"}</summary>
              <label className="ig-label">
              模板名称
              <input
                value={draft.name}
                onChange={(event) =>
                  updateDraft((next) => {
                    next.name = event.target.value;
                  })
                }
              />
              </label>
            </details>
            <label className="ig-label">
              任务说明
              <textarea
                value={draft.task_instruction}
                onChange={(event) =>
                  updateDraft((next) => {
                    next.task_instruction = event.target.value;
                  })
                }
                placeholder="说明这份模板需要生成什么内容。"
              />
            </label>
            <RichDocumentEditor
              host={host}
              label="额外提示词（可选）"
              value={extraPrompt}
              onChange={setExtraPrompt}
              promptImagePreviews={promptImagePreviews}
              rememberPromptImagePreviews={rememberPromptImagePreviews}
              reattachRequiredAssetIds={reattachRequiredAssetIds}
            />
            <div className="ig-round-controls">
              <label htmlFor={roundHelpId}>连续轮数</label>
              <input
                id={roundHelpId}
                aria-invalid={!roundsValid}
                aria-label="连续轮数"
                min={1}
                step={1}
                type="number"
                value={rounds}
                onChange={(event) => setRounds(Number(event.target.value))}
              />
            </div>
            <div className="ig-action-row">
              <button
                className="ig-primary-button"
                type="button"
                disabled={!combination.ok}
                onClick={onGenerate}
              >
                <Sparkles aria-hidden="true" size={16} />
                生成 1 轮
              </button>
              <button
                className="ig-secondary-button"
                type="button"
                disabled={!combination.ok || !roundsValid}
                onClick={onGenerateBatch}
              >
                <Sparkles aria-hidden="true" size={16} />
                生成 {roundsValid ? rounds : "x"} 轮
              </button>
            </div>
            {errors.length ? (
              <div className="ig-error-box" role="alert">
                {errors.map((error, index) => (
                  <div key={`${index}-${error}`}>{error}</div>
                ))}
              </div>
            ) : null}
          </section>

          <details className="ig-axis-panel ig-settings-section" open={errors.length > 0 || undefined}>
            <summary>行轴 · {draft.row_axis.label} · {draft.row_axis.entries.length} 项</summary>
            <label className="ig-label">
              行轴名称
              <input
                value={draft.row_axis.label}
                onChange={(event) =>
                  updateDraft((next) => {
                    next.row_axis.label = event.target.value;
                  })
                }
              />
            </label>
            <div className="ig-list-header">
              <span>行条目</span>
              <button
                className="ig-small-button"
                type="button"
                onClick={addRow}
              >
                <Plus aria-hidden="true" size={14} />
                追加行
              </button>
            </div>
            <div className="ig-edit-list">
              {draft.row_axis.entries.map((entry, index) => (
                <div className="ig-row-editor" key={entry.row_entry_id}>
                  <div className="ig-order-buttons">
                    <button
                      aria-label={`上移行条目 ${entry.label}`}
                      type="button"
                      title="上移"
                      disabled={index === 0}
                      onClick={() => moveRow(index, -1)}
                    >
                      <ArrowUp aria-hidden="true" size={13} />
                    </button>
                    <button
                      aria-label={`下移行条目 ${entry.label}`}
                      type="button"
                      title="下移"
                      disabled={index === draft.row_axis.entries.length - 1}
                      onClick={() => moveRow(index, 1)}
                    >
                      <ArrowDown aria-hidden="true" size={13} />
                    </button>
                  </div>
                  <div className="ig-grow">
                    <input
                      aria-label={`行条目 ${index + 1}`}
                      value={entry.label}
                      onChange={(event) =>
                        updateRow(index, (row) => {
                          row.label = event.target.value;
                        })
                      }
                    />
                    <input
                      aria-label={`${entry.label}的解释`}
                      className="ig-sub-input"
                      value={entry.description}
                      onChange={(event) =>
                        updateRow(index, (row) => {
                          row.description = event.target.value;
                        })
                      }
                      placeholder="简短解释（纯文字）"
                    />
                  </div>
                  <button
                    className="ig-icon-button danger"
                    aria-label={`删除行条目 ${entry.label}`}
                    type="button"
                    title="删除行"
                    onClick={() =>
                      updateDraft((next) => {
                        next.row_axis.entries.splice(index, 1);
                        next.row_axis.entries.forEach((row, order) => {
                          row.order = order;
                        });
                      })
                    }
                  >
                    <Trash2 aria-hidden="true" size={15} />
                  </button>
                </div>
              ))}
              {!draft.row_axis.entries.length ? (
                <div className="ig-empty-hint">还没有行条目。</div>
              ) : null}
            </div>
          </details>
        </div>

        <details className="ig-fields-panel ig-settings-section" open={fieldsNeedAttention || errors.length > 0 || undefined}>
          <summary>生成字段 · {draft.fields.length} 项{fieldsNeedAttention ? " · 图片需重新附加" : ""}</summary>
          <div className="ig-list-header">
            <span>{draft.fields.length} 个字段</span>
            <button
              className="ig-small-button"
              type="button"
              onClick={addField}
            >
              <Plus aria-hidden="true" size={14} />
              追加字段
            </button>
          </div>
          <div className="ig-field-grid">
            {draft.fields.map((field, index) => (
              <details className="ig-field-editor" key={field.field_id}
                open={documentNeedsAttention(field.explanation) || errors.length > 0 || undefined}>
                <summary><span>{String(index + 1).padStart(2, "0")} · {field.label || "未命名字段"}</span>
                  <small>{field.required ? "必填" : "可选"} · {field.max_length} 字</small></summary>
                <div className="ig-field-toolbar">
                  <span className="ig-field-number">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <button
                    aria-label={`上移字段 ${field.label}`}
                    type="button"
                    title="上移"
                    disabled={index === 0}
                    onClick={() => moveField(index, -1)}
                  >
                    <ArrowUp aria-hidden="true" size={13} />
                  </button>
                  <button
                    aria-label={`下移字段 ${field.label}`}
                    type="button"
                    title="下移"
                    disabled={index === draft.fields.length - 1}
                    onClick={() => moveField(index, 1)}
                  >
                    <ArrowDown aria-hidden="true" size={13} />
                  </button>
                  <button
                    aria-label={`删除字段 ${field.label}`}
                    className="danger"
                    type="button"
                    title="删除字段"
                    onClick={() =>
                      updateDraft((next) => {
                        next.fields.splice(index, 1);
                        next.fields.forEach((item, order) => {
                          item.order = order;
                        });
                      })
                    }
                  >
                    <Trash2 aria-hidden="true" size={14} />
                  </button>
                </div>
                <label className="ig-label">
                  字段名称
                  <input
                    value={field.label}
                    onChange={(event) =>
                      updateField(index, (item) => {
                        item.label = event.target.value;
                      })
                    }
                  />
                </label>
                <div className="ig-field-options">
                  <label>
                    <input
                      type="checkbox"
                      checked={field.required}
                      onChange={(event) =>
                        updateField(index, (item) => {
                          item.required = event.target.checked;
                        })
                      }
                    />
                    必填
                  </label>
                  <label>
                    长度
                    <input
                      aria-label={`${field.label}的长度上限`}
                      type="number"
                      min={1}
                      max={8000}
                      value={field.max_length}
                      onChange={(event) =>
                        updateField(index, (item) => {
                          item.max_length = Number(event.target.value);
                        })
                      }
                    />
                  </label>
                </div>
                <RichDocumentEditor
                  host={host}
                  compact
                  label="字段解释"
                  value={field.explanation}
                  promptImagePreviews={promptImagePreviews}
                  rememberPromptImagePreviews={rememberPromptImagePreviews}
                  reattachRequiredAssetIds={reattachRequiredAssetIds}
                  onChange={(value) =>
                    updateField(index, (item) => {
                      item.explanation = cloneRichDocument(value);
                    })
                  }
                />
              </details>
            ))}
          </div>
        </details>

        <details className="ig-combination-panel ig-settings-section" open={!combination.ok || undefined}>
          <summary>组合方案{combination.ok ? "" : " · 规则待修正"}</summary>
          <textarea
            aria-invalid={!combination.ok}
            aria-label="组合方案"
            className="ig-combination-input"
            value={draft.combination_pattern}
            onChange={(event) =>
              updateDraft((next) => {
                next.combination_pattern = event.target.value;
              })
            }
            placeholder="例如：{角色名}｜{文化原型}\n身份：{身份与职业}"
          />
          <div className="ig-placeholder-row">
            <label htmlFor={placeholderSelectId}>插入占位符</label>
            <select
              id={placeholderSelectId}
              defaultValue=""
              onChange={(event) => {
                insertPlaceholder(event.currentTarget.value);
                event.currentTarget.value = "";
              }}
            >
              <option value="">请选择</option>
              <option
                value={`axis:${draft.row_axis.axis_id}`}
              >{`{${draft.row_axis.label}}`}</option>
              {draft.fields.map((field) => (
                <option
                  key={field.field_id}
                  value={`field:${field.field_id}`}
                >{`{${field.label}}`}</option>
              ))}
            </select>
          </div>
          {combination.ok ? (
            <div className="ig-valid-note" role="status">
              <Check aria-hidden="true" size={14} />
              组合规则有效
            </div>
          ) : (
            <div className="ig-error-box" role="alert">
              {combination.errors.map((error) => (
                <div key={`${error.code}-${error.offset}`}>{error.message}</div>
              ))}
            </div>
          )}
        </details>
      </fieldset>
    </main>
  );
}

function StatusPill({ status }: { status: string }) {
  const labels = new Map<string, string>([
    ["setup", "设置中"],
    ["planned", "排队中"],
    ["generating", "生成中"],
    ["running", "生成中"],
    ["stopping", "正在停止"],
    ["accepted", "已通过"],
    ["rejected", "已否决"],
    ["validation_failed", "校验失败"],
    ["failed", "工作台失败"],
    ["stopped", "已停止"],
    ["valid", "有效"],
    ["pending", "等待中"],
    ["results", "结果就绪"],
    ["combine", "组合中"],
    ["completed", "已完成"],
    ["completed_with_failures", "已结束，有失败"],
  ]);
  return (
    <span className={`ig-status-pill status-${status}`}>
      {status === "valid" || status === "accepted" || status === "completed"
        ? <Check size={14} aria-hidden="true" />
        : status === "failed" || status === "validation_failed"
          ? <X size={14} aria-hidden="true" />
          : status === "generating" || status === "running" || status === "stopping"
            ? <RefreshCw size={14} aria-hidden="true" /> : <Square size={12} aria-hidden="true" />}
      {labels.get(status) ?? "未知状态"}
    </span>
  );
}

interface DisplayResultRow {
  key: string;
  round: RoundState;
  row: GeneratedRow;
  historyLabel?: string;
  canRegenerate: boolean;
}

function collectDisplayRows(rounds: RoundState[]): DisplayResultRow[] {
  const displayRows: DisplayResultRow[] = [];
  for (const round of rounds) {
    round.rejected_rows.forEach((row, index) => {
      displayRows.push({
        key: `round-history:${round.round_id}:${index}:${row.row_entry_id}:${row.candidate_revision}`,
        round,
        row: { ...row, status: "rejected" },
        historyLabel: "整轮历史",
        canRegenerate: false,
      });
    });
    for (const row of round.rows) {
      row.rejected_history?.forEach((historyItem, index) => {
        if (
          row.status === "rejected" &&
          historyItem.candidate_revision === row.candidate_revision
        )
          return;
        displayRows.push({
          key: `row-history:${round.round_id}:${row.row_entry_id}:${index}:${historyItem.candidate_revision}`,
          round,
          row: {
            round_id: round.round_id,
            round_index: round.round_index,
            row_entry_id: row.row_entry_id,
            candidate_revision: historyItem.candidate_revision,
            values: { ...historyItem.values },
            combined_text: historyItem.combined_text,
            status: "rejected",
            rejection_reason: historyItem.reason,
          },
          historyLabel: "单条历史",
          canRegenerate: false,
        });
      });
      const representedByRoundHistory =
        row.status === "rejected" &&
        round.rejected_rows.some(
          (rejectedCandidate) =>
            rejectedCandidate.row_entry_id === row.row_entry_id &&
            rejectedCandidate.candidate_revision === row.candidate_revision,
        );
      if (!representedByRoundHistory) {
        displayRows.push({
          key: `current:${round.round_id}:${row.row_entry_id}:${row.candidate_revision}`,
          round,
          row,
          canRegenerate: true,
        });
      }
    }
  }
  return displayRows;
}

function ResultsView({
  controller,
  snapshot,
  host,
  launching,
  panelId,
  labelledBy,
  onCombine,
}: {
  controller: InspirationGeneratorController;
  snapshot: ComponentSnapshot;
  host: ComponentHostPorts;
  launching: boolean;
  panelId: string;
  labelledBy: string;
  onCombine: () => void;
}) {
  const [page, setPage] = useState(0);
  const [roundPage, setRoundPage] = useState(0);
  const [stopInFlight, setStopInFlight] = useState(false);
  const stopInFlightRef = useRef(false);
  const session = snapshot.session;
  const runAction = async (action: () => Promise<unknown>) => {
    try {
      await action();
    } catch (error) {
      host.notify(
        error instanceof Error ? error.message : "操作未能完成。",
        "error",
      );
    }
  };
  const stopGeneration = async () => {
    if (stopInFlightRef.current) return;
    stopInFlightRef.current = true;
    setStopInFlight(true);
    try {
      await runAction(() => controller.stop());
    } finally {
      stopInFlightRef.current = false;
      setStopInFlight(false);
    }
  };
  if (!session) {
    return (
      <main
        aria-labelledby={labelledBy}
        className="ig-main"
        id={panelId}
        role="tabpanel"
      >
        <div className="ig-empty-state" role="status">
          <Cat aria-hidden="true" size={28} />
          <h2>{launching ? "正在连接 LLM 工作台" : "还没有生成记录"}</h2>
          <p>
            {launching
              ? "任务建立后，完整通过的轮次会出现在这里。"
              : "回到模板设置开始生成。"}
          </p>
        </div>
      </main>
    );
  }
  const canCombine = [
    "completed",
    "completed_with_failures",
    "stopped",
    "results",
    "combine",
  ].includes(session.phase);
  const rowById = new Map(
    session.template.row_axis.entries.map((entry) => [
      entry.row_entry_id,
      entry,
    ]),
  );
  const acceptedCount = session.rounds.filter(
    (round) => round.status === "accepted",
  ).length;
  const validCount = session.rounds
    .flatMap((round) => round.rows)
    .filter((row) => row.status === "valid").length;
  const resultError =
    session.last_error ??
    session.rounds.find((round) => round.last_error)?.last_error;
  const displayRows = collectDisplayRows(session.rounds);
  const pageCount = Math.max(
    1,
    Math.ceil(displayRows.length / RESULT_PAGE_SIZE),
  );
  const currentPage = Math.min(page, pageCount - 1);
  const visibleRows = displayRows.slice(
    currentPage * RESULT_PAGE_SIZE,
    (currentPage + 1) * RESULT_PAGE_SIZE,
  );
  const roundPageCount = Math.max(
    1,
    Math.ceil(session.rounds.length / ROUND_STATUS_PAGE_SIZE),
  );
  const currentRoundPage = Math.min(roundPage, roundPageCount - 1);
  const visibleRounds = session.rounds.slice(
    currentRoundPage * ROUND_STATUS_PAGE_SIZE,
    (currentRoundPage + 1) * ROUND_STATUS_PAGE_SIZE,
  );
  const actionsBusy =
    launching ||
    snapshot.active_execution_ref !== null ||
    controller.isBusy() ||
    session.phase === "generating" ||
    session.phase === "stopping";
  return (
    <main
      aria-busy={launching || snapshot.active_execution_ref !== null}
      aria-labelledby={labelledBy}
      className="ig-main ig-results-view"
      id={panelId}
      role="tabpanel"
    >
      <section className="ig-results-summary ig-panel">
        <div>
          <SectionHeading
            icon={<Cat size={17} />}
            title="中间结果"
          />
          <div className="ig-counts" aria-live="polite">
            <span>
              轮次{" "}
              <b>
                {acceptedCount}/{session.target_rounds}
              </b>
            </span>
            <span>
              有效条目 <b>{validCount}</b>
            </span>
            <span>
              状态 <StatusPill status={session.phase} />
            </span>
          </div>
        </div>
        <div className="ig-results-actions">
          {session.phase === "generating" || session.phase === "stopping" ? (
            <button
              className="ig-stop-button"
              disabled={stopInFlight}
              type="button"
              onClick={() => void stopGeneration()}
            >
              <Square aria-hidden="true" size={15} />
              {stopInFlight
                ? "正在停止"
                : session.phase === "stopping"
                  ? "重新尝试停止"
                  : "停止生成"}
            </button>
          ) : null}
          <button
            className="ig-primary-button"
            type="button"
            disabled={!canCombine}
            onClick={onCombine}
          >
            <Sparkles aria-hidden="true" size={15} />
            进入组合
          </button>
        </div>
      </section>
      {resultError ? (
        <div className="ig-error-box" role="alert">
          {resultError}
        </div>
      ) : null}
      <section className="ig-result-directory" aria-label="结果条目与历史">
        {visibleRows.map(({ key, round, row, historyLabel, canRegenerate }) => {
          const entry = rowById.get(row.row_entry_id);
          return <details className="ig-result-entry" key={key} data-result-key={key}
            open={key === visibleRows.find(item => item.canRegenerate)?.key || undefined}>
            <summary>
              <span className="ig-result-identity"><small>第 {round.round_index} 轮 · 版本 {row.candidate_revision}</small>
                <b>{entry?.label || row.row_entry_id}</b></span>
              <span className="ig-result-state"><StatusPill status={row.status} />
                {historyLabel ? <small>{historyLabel}</small> : null}</span>
            </summary>
            {entry?.description ? <p className="ig-entry-description">{entry.description}</p> : null}
            {row.rejection_reason ? <p className="ig-entry-description">{row.rejection_reason}</p> : null}
            <table className="ig-field-values">
              <caption className="ig-sr-only">第 {round.round_index} 轮 {entry?.label} 的完整字段</caption>
              <colgroup><col className="ig-field-label-column" /><col /></colgroup>
              <thead><tr><th scope="col">字段</th><th scope="col">内容</th></tr></thead>
              <tbody>{session.template.fields.map(field => <tr key={field.field_id}>
                <th scope="row">{field.label}</th><td>{recordValue(row.values, field.field_id) ?? ""}</td>
              </tr>)}</tbody>
            </table>
            {canRegenerate ? <button className="ig-small-button danger" type="button" disabled={actionsBusy}
              onClick={() => void runAction(() => controller.rejectAndRegenerateRow(round.round_id, row.row_entry_id))}>
              <RefreshCw aria-hidden="true" size={15} />否决并重生
            </button> : <p className="ig-history-label">历史记录</p>}
          </details>;
        })}
        {!displayRows.length ? <p className="ig-table-empty" role="status">工作台还没有提交完整一轮结果。</p> : null}
        {displayRows.length > RESULT_PAGE_SIZE ? (
          <nav className="ig-pagination" aria-label="中间结果分页">
            <button
              aria-label="上一页"
              className="ig-icon-button"
              disabled={currentPage === 0}
              type="button"
              onClick={() => setPage(Math.max(0, currentPage - 1))}
            >
              <ChevronLeft aria-hidden="true" size={15} />
            </button>
            <span>
              第 {currentPage + 1}/{pageCount} 页
            </span>
            <button
              aria-label="下一页"
              className="ig-icon-button"
              disabled={currentPage >= pageCount - 1}
              type="button"
              onClick={() => setPage(Math.min(pageCount - 1, currentPage + 1))}
            >
              <ChevronRight aria-hidden="true" size={15} />
            </button>
          </nav>
        ) : null}
      </section>
      <section className="ig-round-list" aria-label="轮次状态">
        {visibleRounds.map((round) => (
          <div className="ig-round-card ig-panel" key={round.round_id}>
            <div>
              <b>第 {round.round_index} 轮</b>
              <StatusPill status={round.status} />
              <span className="ig-attempt-count">
                工作台任务 {round.attempts.length}
              </span>
              {round.last_error ? <small>{round.last_error}</small> : null}
            </div>
            <button
              className="ig-small-button danger"
              type="button"
              disabled={actionsBusy || round.status === "running"}
              onClick={() =>
                void runAction(() =>
                  controller.rejectAndRegenerateRound(round.round_id),
                )
              }
            >
              <RefreshCw aria-hidden="true" size={13} />
              否决本轮并重生
            </button>
          </div>
        ))}
        {session.rounds.length > ROUND_STATUS_PAGE_SIZE ? (
          <nav className="ig-pagination" aria-label="轮次状态分页">
            <button
              aria-label="上一页轮次"
              className="ig-icon-button"
              disabled={currentRoundPage === 0}
              type="button"
              onClick={() => setRoundPage(Math.max(0, currentRoundPage - 1))}
            >
              <ChevronLeft aria-hidden="true" size={15} />
            </button>
            <span>
              第 {currentRoundPage + 1}/{roundPageCount} 页，共{" "}
              {session.rounds.length} 轮
            </span>
            <button
              aria-label="下一页轮次"
              className="ig-icon-button"
              disabled={currentRoundPage >= roundPageCount - 1}
              type="button"
              onClick={() =>
                setRoundPage(Math.min(roundPageCount - 1, currentRoundPage + 1))
              }
            >
              <ChevronRight aria-hidden="true" size={15} />
            </button>
          </nav>
        ) : null}
      </section>
      {session.phase === "stopped" ? (
        <div className="ig-info-box" role="status">
          <Cat aria-hidden="true" size={16} />
          已停止，已通过的完整轮次仍然保留。
        </div>
      ) : null}
    </main>
  );
}

function CombineView({
  snapshot,
  panelId,
  labelledBy,
  tools,
}: {
  snapshot: ComponentSnapshot;
  panelId: string;
  labelledBy: string;
  tools?: ReactNode;
}) {
  const session = snapshot.session;
  const [page, setPage] = useState(0);
  if (!session) return null;
  const rowById = new Map(
    session.template.row_axis.entries.map((entry) => [
      entry.row_entry_id,
      entry,
    ]),
  );
  const rows = session.rounds.flatMap((round) =>
    round.rows
      .filter((row) => row.status === "valid")
      .map((row) => ({ round, row, entry: rowById.get(row.row_entry_id) })),
  );
  const pageCount = Math.max(1, Math.ceil(rows.length / RESULT_PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const visibleRows = rows.slice(
    currentPage * RESULT_PAGE_SIZE,
    (currentPage + 1) * RESULT_PAGE_SIZE,
  );
  return (
    <main
      aria-labelledby={labelledBy}
      className="ig-main ig-combine-view"
      id={panelId}
      role="tabpanel"
    >
      <section className="ig-panel ig-combine-header">
        <SectionHeading
          icon={<Sparkles size={17} />}
          title="组合结果"
        />
        <p>{rows.length} 条有效结果</p>
        {tools}
      </section>
      <section className="ig-combined-list" aria-label="有效组合结果">
        {visibleRows.map(({ round, row, entry }) => {
          const key = `${round.round_id}:${row.row_entry_id}:${row.candidate_revision}`;
          return (
            <article className="ig-combined-item" key={key}>
              <div className="ig-combined-meta">
                <span>第 {round.round_index} 轮</span>
                <b>{entry?.label}</b>
              </div>
              <div className="ig-combined-text" tabIndex={0}
                aria-label={`第 ${round.round_index} 轮 ${entry?.label ?? ""} 的组合结果`}>{row.combined_text}</div>
            </article>
          );
        })}
        {!rows.length ? (
          <div className="ig-empty-state">
            <Cat aria-hidden="true" size={28} />
            <h2>目前没有可复制的有效结果</h2>
            <p>被否决或校验失败的条目不会进入最终组合。</p>
          </div>
        ) : null}
        {rows.length > RESULT_PAGE_SIZE ? (
          <nav className="ig-pagination" aria-label="组合结果分页">
            <button
              aria-label="上一页"
              className="ig-icon-button"
              disabled={currentPage === 0}
              type="button"
              onClick={() => setPage(Math.max(0, currentPage - 1))}
            >
              <ChevronLeft aria-hidden="true" size={15} />
            </button>
            <span>
              第 {currentPage + 1}/{pageCount} 页，共 {rows.length} 条
            </span>
            <button
              aria-label="下一页"
              className="ig-icon-button"
              disabled={currentPage >= pageCount - 1}
              type="button"
              onClick={() => setPage(Math.min(pageCount - 1, currentPage + 1))}
            >
              <ChevronRight aria-hidden="true" size={15} />
            </button>
          </nav>
        ) : null}
      </section>
    </main>
  );
}

export function InspirationGeneratorView({
  host,
  initialTemplate = DEFAULT_INSPIRATION_TEMPLATE,
  controller: providedController,
  statePort,
  presentationPort,
  exportTools,
}: InspirationGeneratorProps & {
  presentationPort?: InspirationPresentationPort;
  exportTools?: (snapshot: ComponentSnapshot, stage: InspirationViewStage) => ReactNode;
}) {
  const viewId = `ig-${useId().replace(/:/gu, "")}`;
  const { controller, snapshot } = useController(
    host,
    initialTemplate,
    providedController,
  );
  const [restoredView] = useState(() => statePort?.getViewState());
  const [draft, setDraft] = useState<TemplateDefinition>(() =>
    cloneTemplate(restoredView?.draft ?? initialTemplate),
  );
  const [extraPrompt, setExtraPrompt] = useState<RichDocument>(() =>
    cloneRichDocument(restoredView?.extra_prompt ?? emptyRichDocument()),
  );
  const [rounds, setRounds] = useState(restoredView?.rounds_input ?? 5);
  const [stage, setStage] = useState<InspirationViewStage>(
    () => restoredView?.stage ?? "setup",
  );
  const [errors, setErrors] = useState<string[]>([]);
  const [hostNavigationAvailable, setHostNavigationAvailable] = useState(false);
  const [launching, setLaunching] = useState(false);
  const launchingRef = useRef(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [templateLibrary, setTemplateLibrary] = useState<TemplateDefinition[]>(
    () => {
      if (restoredView?.template_library.length)
        return restoredView.template_library.map(cloneTemplate);
      const defaults = BUILT_IN_TEMPLATES.map((template) =>
        cloneTemplate(template),
      );
      return defaults.some(
        (template) => template.template_id === initialTemplate.template_id,
      )
        ? defaults
        : [...defaults, cloneTemplate(initialTemplate)];
    },
  );
  const [selectedTemplateId, setSelectedTemplateId] = useState(
    restoredView?.selected_template_id ?? initialTemplate.template_id,
  );
  const [promptImagePreviews, setPromptImagePreviews] = useState<
    ReadonlyMap<string, PromptImageAttachment>
  >(() => new Map());
  const promptImagePreviewsRef =
    useRef<ReadonlyMap<string, PromptImageAttachment>>(promptImagePreviews);
  const rememberPromptImagePreviews = (
    images: readonly PromptImageAttachment[],
  ) => {
    if (images.length === 0) return;
    const next = new Map(promptImagePreviewsRef.current);
    const replaced: PromptImageAttachment[] = [];
    for (const image of images) {
      const previous = next.get(image.binding.asset_id);
      if (previous !== undefined) replaced.push(previous);
      next.set(image.binding.asset_id, image);
    }
    releasePromptImagePreviews(replaced);
    promptImagePreviewsRef.current = next;
    setPromptImagePreviews(next);
  };
  useEffect(() => {
    promptImagePreviewsRef.current = promptImagePreviews;
  }, [promptImagePreviews]);
  useEffect(() => {
    const activeAssetIds = new Set<string>();
    const collect = (richDocument: RichDocument) => {
      for (const part of richDocument.parts) {
        if (part.kind === "image" && "binding" in part) {
          activeAssetIds.add(part.asset_ref);
        }
      }
    };
    collect(extraPrompt);
    for (const field of draft.fields) collect(field.explanation);
    for (const template of templateLibrary) {
      for (const field of template.fields) collect(field.explanation);
    }
    const stale = [...promptImagePreviewsRef.current.entries()].filter(
      ([assetId]) => !activeAssetIds.has(assetId),
    );
    if (stale.length === 0) return;
    releasePromptImagePreviews(stale.map(([, image]) => image));
    const next = new Map(promptImagePreviewsRef.current);
    for (const [assetId] of stale) next.delete(assetId);
    promptImagePreviewsRef.current = next;
    setPromptImagePreviews(next);
  }, [draft, extraPrompt, templateLibrary]);
  useEffect(
    () => () => {
      releasePromptImagePreviews([...promptImagePreviewsRef.current.values()]);
      promptImagePreviewsRef.current = new Map();
    },
    [],
  );
  useLayoutEffect(() => {
    statePort?.updateViewState({
      draft,
      extra_prompt: extraPrompt,
      rounds_input: rounds,
      stage,
      template_library: templateLibrary,
      selected_template_id: selectedTemplateId,
    });
  }, [
    draft,
    extraPrompt,
    rounds,
    selectedTemplateId,
    stage,
    statePort,
    templateLibrary,
  ]);
  const busy =
    launching ||
    controller.isBusy() ||
    Boolean(snapshot.active_execution_ref) ||
    snapshot.session?.phase === "generating" ||
    snapshot.session?.phase === "stopping";
  const reattachRequiredAssetIds = new Set(
    snapshot.reattach_required_asset_ids,
  );
  const sessionTerminal = Boolean(
    snapshot.session &&
      [
        "completed",
        "completed_with_failures",
        "stopped",
        "results",
        "combine",
      ].includes(snapshot.session.phase),
  );
  const selectedTemplate = templateLibrary.find(
    (template) => template.template_id === selectedTemplateId,
  );
  const applyTemplate = (template: TemplateDefinition) => {
    if (busy) return;
    const nextLibrary = templateLibrary.some(
      (item) => item.template_id === template.template_id,
    )
      ? templateLibrary
      : [...templateLibrary, cloneTemplate(template)];
    if (!templateLibraryFitsCache(nextLibrary)) {
      setErrors([
        "当前实例的模板缓存已达到安全容量，请先删除不再需要的自定义模板。",
      ]);
      return;
    }
    setDraft(cloneTemplate(template));
    setSelectedTemplateId(template.template_id);
    setTemplateLibrary(nextLibrary);
    setDeleteConfirmOpen(false);
    setErrors([]);
  };
  const copyDraftTemplate = () => {
    if (busy) return;
    const copy = cloneTemplate(draft);
    copy.template_id = localIdFactory.next("template");
    copy.template_revision = 1;
    copy.name = `${draft.name || "未命名模板"} 副本`;
    copy.built_in = false;
    if (!templateLibraryFitsCache([...templateLibrary, copy])) {
      setErrors([
        "当前实例的模板缓存已达到安全容量，请先删除不再需要的自定义模板。",
      ]);
      return;
    }
    setTemplateLibrary((current) => [...current, copy]);
    setDraft(copy);
    setSelectedTemplateId(copy.template_id);
    setDeleteConfirmOpen(false);
    host.notify("已建立模板副本。", "success");
  };
  const deleteSelectedTemplate = () => {
    if (busy || selectedTemplate?.built_in) return;
    const nextLibrary = templateLibrary.filter(
      (template) => template.template_id !== selectedTemplateId,
    );
    const fallback =
      nextLibrary[0] ?? cloneTemplate(DEFAULT_INSPIRATION_TEMPLATE);
    setTemplateLibrary(nextLibrary.length ? nextLibrary : [fallback]);
    setDraft(cloneTemplate(fallback));
    setSelectedTemplateId(fallback.template_id);
    setDeleteConfirmOpen(false);
    setErrors([]);
    host.notify("模板已从当前组件实例删除。", "success");
  };
  const saveDraftTemplate = () => {
    const validation = validateTemplate(draft);
    const combination = compileTemplateCombination(draft);
    if (!combination.ok)
      validation.push(...combination.errors.map((error) => error.message));
    if (validation.length) {
      setErrors(validation);
      return;
    }
    const next = cloneTemplate(draft);
    if (next.built_in) {
      next.template_id = localIdFactory.next("template");
      next.template_revision = 1;
      next.built_in = false;
    } else {
      next.template_revision += 1;
    }
    const exists = templateLibrary.some(
      (template) => template.template_id === next.template_id,
    );
    const nextLibrary = exists
      ? templateLibrary.map((template) =>
          template.template_id === next.template_id ? next : template,
        )
      : [...templateLibrary, next];
    if (!templateLibraryFitsCache(nextLibrary)) {
      setErrors([
        "当前实例的模板缓存已达到安全容量，请先删除不再需要的自定义模板。",
      ]);
      return;
    }
    setTemplateLibrary(nextLibrary);
    setDraft(next);
    setSelectedTemplateId(next.template_id);
    setErrors([]);
    host.notify("模板已保存在当前组件实例中。", "success");
  };
  const runGenerate = async (count: number) => {
    if (launchingRef.current || controller.isBusy()) return;
    const validation = validateTemplate(draft);
    const combination = compileTemplateCombination(draft);
    if (!combination.ok)
      validation.push(...combination.errors.map((error) => error.message));
    if (!Number.isSafeInteger(count) || count < 1)
      validation.push("轮数必须是正整数。");
    if (validation.length) {
      setErrors(validation);
      setStage("setup");
      return;
    }
    launchingRef.current = true;
    setLaunching(true);
    setErrors([]);
    try {
      controller.setTemplate(draft);
      controller.setExtraPrompt(extraPrompt);
      setStage("results");
      void controller.generate(count).catch((error: unknown) => {
        host.notify(
          error instanceof Error ? error.message : "生成未能开始。",
          "error",
        );
      });
    } catch (error) {
      host.notify(
        error instanceof Error ? error.message : "生成未能开始。",
        "error",
      );
      if (!controller.getSnapshot().session) setStage("setup");
    } finally {
      launchingRef.current = false;
      setLaunching(false);
    }
  };
  const openCombine = () => {
    if (!sessionTerminal || busy) return false;
    try {
      controller.combine();
      setStage("combine");
      return true;
    } catch (error) {
      host.notify(
        error instanceof Error ? error.message : "暂时不能组合。",
        "warning",
      );
      return false;
    }
  };
  const selectStage = (next: InspirationViewStage) => {
    if (next === "combine") return openCombine();
    if (next !== "setup" && next !== "results") return false;
    setStage(next);
    return true;
  };
  useLayoutEffect(() => {
    presentationPort?.update({ selectedStage: stage, stages: [
      { id: "setup", label: "模板设置", enabled: true },
      { id: "results", label: "中间结果", enabled: true },
      { id: "combine", label: "组合", enabled: sessionTerminal && !busy },
    ] }, selectStage, setHostNavigationAvailable);
  });
  useEffect(() => () => presentationPort?.detach(), [presentationPort]);
  const tabIds = {
    setup: `${viewId}-tab-setup`,
    results: `${viewId}-tab-results`,
    combine: `${viewId}-tab-combine`,
  };
  const panelIds = {
    setup: `${viewId}-panel-setup`,
    results: `${viewId}-panel-results`,
    combine: `${viewId}-panel-combine`,
  };
  const resultCount =
    snapshot.session?.rounds.reduce(
      (count, round) => count + round.rows.length,
      0,
    ) ?? 0;
  return (
    <div className="ig-shell">
      {stage === "setup" ? <header className="ig-header">
        <div className="ig-header-tools">
          <label className="ig-template-select">
            <span>当前模板</span>
            <select
              disabled={busy}
              value={selectedTemplateId}
              onChange={(event) => {
                const template = templateLibrary.find(
                  (item) => item.template_id === event.target.value,
                );
                if (template) applyTemplate(template);
              }}
            >
              {templateLibrary.map((template) => (
                <option key={template.template_id} value={template.template_id}>
                  {template.name}
                  {template.built_in ? " · 内置" : " · 当前实例"}
                </option>
              ))}
            </select>
          </label>
          <details className="ig-template-menu" onKeyDown={event => {
            if (event.key === "Escape") event.currentTarget.open = false;
          }} onClick={event => {
            if ((event.target as HTMLElement).closest("button")) event.currentTarget.open = false;
          }}>
            <summary aria-label="模板工具" title="模板工具"><MoreVertical aria-hidden="true" size={20} /></summary>
            <div className="ig-template-actions">
            <button aria-label="保存模板" className="ig-secondary-button" type="button" disabled={busy}
              onClick={saveDraftTemplate}><Save aria-hidden="true" size={15} />保存模板</button>
            <button
              aria-label="新建模板"
              className="ig-secondary-button"
              type="button"
              disabled={busy}
              onClick={() => applyTemplate(createEmptyTemplate())}
            >
              <Plus aria-hidden="true" size={15} />
              新建
            </button>
            <button
              aria-label="复制当前模板"
              className="ig-secondary-button"
              type="button"
              disabled={busy}
              onClick={copyDraftTemplate}
            >
              <Copy aria-hidden="true" size={15} />
              复制
            </button>
            <button
              aria-label="删除当前模板"
              className="ig-secondary-button danger"
              type="button"
              disabled={busy || Boolean(selectedTemplate?.built_in)}
              title={
                selectedTemplate?.built_in ? "内置模板不能删除" : "删除模板"
              }
              onClick={() => setDeleteConfirmOpen(true)}
            >
              <Trash2 aria-hidden="true" size={15} />
              删除
            </button>
            </div>
          </details>
          {deleteConfirmOpen ? (
            <div className="ig-delete-confirm" role="alert">
              <span>确认删除当前模板？</span>
              <button
                className="ig-small-button"
                type="button"
                onClick={() => setDeleteConfirmOpen(false)}
              >
                取消
              </button>
              <button
                className="ig-small-button danger"
                type="button"
                onClick={deleteSelectedTemplate}
              >
                确认删除
              </button>
            </div>
          ) : null}
        </div>
      </header> : null}
      <div className="ig-tabs" aria-label="组件页面" role="tablist" hidden={hostNavigationAvailable}>
        <button
          aria-controls={panelIds.setup}
          aria-selected={stage === "setup"}
          className={stage === "setup" ? "is-active" : ""}
          id={tabIds.setup}
          role="tab"
          type="button"
          onClick={() => setStage("setup")}
        >
          <Sparkles aria-hidden="true" size={15} />
          模板设置
        </button>
        <button
          aria-controls={panelIds.results}
          aria-selected={stage === "results"}
          className={stage === "results" ? "is-active" : ""}
          id={tabIds.results}
          role="tab"
          type="button"
          onClick={() => setStage("results")}
        >
          <Cat aria-hidden="true" size={15} />
          中间结果{snapshot.session ? <span>{resultCount}</span> : null}
        </button>
        <button
          aria-controls={panelIds.combine}
          aria-selected={stage === "combine"}
          className={stage === "combine" ? "is-active" : ""}
          disabled={!sessionTerminal || busy}
          id={tabIds.combine}
          role="tab"
          type="button"
          onClick={openCombine}
        >
          <Check aria-hidden="true" size={15} />
          组合
        </button>
      </div>
      {stage === "setup" ? (
        <SetupView
          host={host}
          panelId={panelIds.setup}
          labelledBy={tabIds.setup}
          draft={draft}
          setDraft={setDraft}
          extraPrompt={extraPrompt}
          setExtraPrompt={setExtraPrompt}
          rounds={rounds}
          setRounds={setRounds}
          onGenerate={() => void runGenerate(1)}
          onGenerateBatch={() => void runGenerate(rounds)}
          onSaveTemplate={saveDraftTemplate}
          busy={busy}
          errors={errors}
          promptImagePreviews={promptImagePreviews}
          rememberPromptImagePreviews={rememberPromptImagePreviews}
          reattachRequiredAssetIds={reattachRequiredAssetIds}
        />
      ) : null}
      {stage === "results" ? (
        <ResultsView
          controller={controller}
          snapshot={snapshot}
          host={host}
          launching={launching}
          panelId={panelIds.results}
          labelledBy={tabIds.results}
          onCombine={openCombine}
        />
      ) : null}
      {stage === "combine" ? (
        <CombineView
          snapshot={snapshot}
          panelId={panelIds.combine}
          labelledBy={tabIds.combine}
          tools={exportTools?.(snapshot, stage)}
        />
      ) : null}
    </div>
  );
}
