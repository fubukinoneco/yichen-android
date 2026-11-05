import { Archive, Check, RefreshCw, RotateCcw, Save, X } from "lucide-react";
import {
  type FormEvent,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import type { PlanningFinanceEntity } from "../../../../../.tmp/yichen-contracts/index.js";
import {
  createPlanningMutationId,
  type PlanningReadonly,
  type PlanningRuntimePort,
} from "./api.js";
import {
  addPlanningDays,
  createPlanningDateFormatter,
} from "./calendar/dates.js";
import { planningErrorMessage } from "./errors.js";
import {
  PlanningConversionFields,
  PlanningCurrencyField,
  planningFinancePrecondition,
  planningManualConversion,
} from "./finance-fields.js";
import type { PlanningResourceReceipt } from "./resource-operations.js";
import { usePlanningList } from "./use-planning-list.js";
import { usePlanningQuery } from "./use-planning-query.js";
import {
  PlanningResourceMutationFeedback,
  usePlanningResourceMutation,
} from "./use-resource-mutation.js";

export type PlanningFinanceEditorTarget = Readonly<{
  kind: "record" | "budget" | "purchase";
  entityId?: string;
  date?: string;
  amount?: string;
  currency?: string;
  direction?: "expense" | "income";
  title?: string;
  category?: string;
}>;
type FinanceDraft = Readonly<{
  title: string;
  notes: string;
  amount: string;
  currency: string;
  date: string;
  endDate: string;
  direction: "expense" | "income";
  category: string;
  conversion: boolean;
  convertedCurrency: string;
  convertedAmount: string;
  taskMode: "none" | "existing" | "create_dedicated";
  taskId: string;
}>;
const LABELS = {
  record: "收支",
  budget: "预算",
  purchase: "消费计划",
} as const;
function createFinanceDraft(date: string): FinanceDraft {
  return {
    title: "",
    notes: "",
    amount: "",
    currency: "",
    date,
    endDate: date,
    direction: "expense",
    category: "",
    conversion: false,
    convertedCurrency: "",
    convertedAmount: "",
    taskMode: "none",
    taskId: "",
  };
}
function draftFromEntity(
  entity: PlanningReadonly<PlanningFinanceEntity>,
  date: string,
): FinanceDraft {
  const draft = createFinanceDraft(date);
  if (entity.kind === "budget") {
    const value = entity.value.budget;
    return {
      ...draft,
      title: value.title,
      amount: value.limit.amount,
      currency: value.limit.currency,
      date: value.period_start_date,
      endDate: addPlanningDays(value.period_end_date, -1),
      category: value.category ?? "",
    };
  }
  if (entity.kind === "record") {
    const value = entity.value;
    return {
      ...draft,
      title: value.title,
      notes: value.notes,
      amount: value.money.amount,
      currency: value.money.currency,
      date: value.date,
      direction: value.direction,
      category: value.category ?? "",
      conversion: value.manual_conversion !== null,
      convertedCurrency: value.manual_conversion?.currency ?? "",
      convertedAmount: value.manual_conversion?.amount ?? "",
    };
  }
  const value = entity.value;
  return {
    ...draft,
    title: value.title,
    notes: value.notes,
    amount: value.expected.amount,
    currency: value.expected.currency,
    date: value.planned_date ?? "",
    category: value.category ?? "",
    conversion: value.manual_conversion !== null,
    convertedCurrency: value.manual_conversion?.currency ?? "",
    convertedAmount: value.manual_conversion?.amount ?? "",
    taskMode:
      value.task_link.kind === "none"
        ? "none"
        : value.task_link.kind === "existing"
          ? "existing"
          : "create_dedicated",
    taskId: value.task_link.kind === "none" ? "" : value.task_link.task_id,
  };
}
export function PlanningFinanceEditor({
  runtime,
  target,
  date,
  timeZone,
  onClose,
  onSaved,
  onSelectTask,
  navigationRequested = false,
  onNavigationConfirmed,
  onNavigationCancelled,
}: Readonly<{
  runtime: PlanningRuntimePort;
  target: PlanningFinanceEditorTarget;
  date: string;
  timeZone: string;
  onClose: () => void;
  onSaved: (receipt: PlanningResourceReceipt) => void;
  onSelectTask?: (id: string) => void;
  navigationRequested?: boolean;
  onNavigationConfirmed?: () => void;
  onNavigationCancelled?: () => void;
}>) {
  const [draft, setDraft] = useState(() => ({
    ...createFinanceDraft(target.date ?? date),
    amount: target.amount ?? "",
    currency: target.currency ?? "",
    direction: target.direction ?? "expense",
    title: target.title ?? "",
    category: target.category ?? "",
  }));
  const [baseline, setBaseline] = useState<FinanceDraft | null>(null);
  const [original, setOriginal] =
    useState<PlanningReadonly<PlanningFinanceEntity> | null>(null);
  const [inputError, setInputError] = useState<unknown>(null);
  const [confirm, setConfirm] = useState<
    "discard" | "archive" | "settle" | "navigate" | "reload" | null
  >(null);
  const [settlement, setSettlement] = useState<FinanceDraft | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(
    target.entityId !== undefined || target.kind !== "record",
  );
  const dialog = useRef<HTMLDialogElement>(null);
  const amountInput = useRef<HTMLInputElement>(null);
  const focusInitialAmount = useRef(target.entityId === undefined);
  const initialized = useRef(false);
  const mutation = usePlanningResourceMutation(runtime);
  const entity = usePlanningQuery(
    runtime,
    `finance:${target.kind}:${target.entityId ?? "new"}`,
    () =>
      runtime.financeGet({
        kind: target.kind,
        entity_id: target.entityId ?? "",
      }),
    target.entityId !== undefined,
  );
  const settings = usePlanningQuery(
    runtime,
    "finance:settings",
    () => runtime.financeSettingsGet({}),
    target.entityId === undefined,
  );
  const tasks = usePlanningList(
    runtime,
    "finance:task-links",
    (cursor) =>
      runtime.itemsList({
        page: { cursor, limit: 30 },
        filters: {
          kinds: ["task"],
          task_statuses: [],
          archive: "active",
          parent_task_id: null,
          roots_only: false,
          undated_only: false,
        },
      }),
    target.kind === "purchase" &&
      target.entityId === undefined &&
      draft.taskMode === "existing",
  );
  useLayoutEffect(() => {
    const node = dialog.current;
    node?.showModal();
    return () => node?.close();
  }, []);
  useEffect(() => {
    if (
      !focusInitialAmount.current ||
      baseline === null ||
      !dialog.current?.open
    )
      return;
    // Initial settings must enable the field before the one-time modal focus.
    focusInitialAmount.current = false;
    amountInput.current?.focus();
  }, [baseline]);
  useEffect(() => {
    if (initialized.current) return;
    if (
      target.entityId !== undefined &&
      entity.data !== null &&
      !entity.pending &&
      entity.error === null
    ) {
      initialized.current = true;
      const loaded = draftFromEntity(entity.data.entity, date);
      setOriginal(entity.data.entity);
      setDraft(loaded);
      setBaseline(loaded);
    } else if (target.entityId === undefined && settings.data !== null) {
      initialized.current = true;
      const loaded = {
        ...createFinanceDraft(target.date ?? date),
        amount: target.amount ?? "",
        currency: target.currency ?? settings.data.settings.default_currency,
        direction: target.direction ?? "expense",
        title: target.title ?? "",
        category: target.category ?? "",
      };
      setDraft(loaded);
      setBaseline(loaded);
    }
  }, [
    date,
    entity.data,
    entity.error,
    entity.pending,
    settings.data,
    target.amount,
    target.currency,
    target.date,
    target.entityId,
    target.direction,
    target.title,
    target.category,
  ]);
  const dirty =
    baseline !== null && JSON.stringify(baseline) !== JSON.stringify(draft);
  useEffect(() => {
    if (!navigationRequested || mutation.busy) return;
    if (dirty || mutation.uncertain || settlement !== null)
      setConfirm("navigate");
    else onNavigationConfirmed?.();
  }, [
    dirty,
    mutation.busy,
    mutation.uncertain,
    navigationRequested,
    onNavigationConfirmed,
    settlement,
  ]);
  const archived =
    original !== null &&
    (original.kind === "budget"
      ? original.value.budget.archived_at_unix_ms
      : original.value.archived_at_unix_ms) !== null;
  const settled =
    original?.kind === "purchase" && original.value.settled_record_id !== null;
  const frozen = mutation.frozen || baseline === null;
  const change = <Key extends keyof FinanceDraft>(
    key: Key,
    value: FinanceDraft[Key],
  ) => {
    setDraft((current) => ({ ...current, [key]: value }));
    setInputError(null);
    mutation.clearError();
  };
  const close = () => {
    if (mutation.busy) return;
    if (dirty || mutation.uncertain || settlement !== null)
      setConfirm("discard");
    else onClose();
  };
  const reload = () => {
    if (mutation.frozen) return;
    initialized.current = false;
    setBaseline(null);
    setSettlement(null);
    setInputError(null);
    mutation.clearError();
    entity.refresh();
    setConfirm(null);
  };
  const perform = async (action: "save" | "archive" | "restore" | "settle") => {
    if (frozen) return;
    try {
      const mutationId = createPlanningMutationId();
      const actualDraft = action === "settle" ? (settlement ?? draft) : draft;
      const manual =
        target.kind === "budget"
          ? null
          : planningManualConversion(
              actualDraft.conversion,
              actualDraft.convertedCurrency,
              actualDraft.convertedAmount,
            );
      const originalValue =
        original?.kind === "budget" ? original.value.budget : original?.value;
      const precondition =
        originalValue === undefined
          ? null
          : planningFinancePrecondition(
              target.kind,
              target.entityId ?? "",
              originalValue.revision,
            );
      const common = {
        mutation_id: mutationId,
        title: draft.title.trim(),
        category: draft.category.trim() || null,
      };
      const lookup = () =>
        runtime.financeOperationGet({ mutation_id: mutationId });
      if (
        (action === "archive" || action === "restore") &&
        precondition !== null
      ) {
        const request = {
          mutation_id: mutationId,
          kind: target.kind,
          precondition,
        };
        await mutation.execute(
          {
            mutationId,
            operation: action,
            label: action === "archive" ? "归档财务记录" : "恢复财务记录",
            send: () =>
              action === "archive"
                ? runtime.financeArchive(request)
                : runtime.financeRestore(request),
            lookup,
          },
          onSaved,
        );
      } else if (
        action === "settle" &&
        target.kind === "purchase" &&
        precondition !== null
      ) {
        const request = {
          mutation_id: mutationId,
          precondition,
          actual: {
            currency: actualDraft.currency,
            amount: actualDraft.amount,
          },
          manual_conversion: manual,
          date: actualDraft.date || null,
          time_zone: timeZone,
          notes: actualDraft.notes,
        };
        await mutation.execute(
          {
            mutationId,
            operation: "purchase_settle",
            label: "消费计划记为支出",
            send: () => runtime.financePurchaseSettle(request),
            lookup,
          },
          onSaved,
        );
      } else if (target.kind === "record") {
        if (precondition === null) {
          const request = {
            ...common,
            amount: draft.amount,
            currency: draft.currency,
            date: draft.date || null,
            time_zone: timeZone,
            direction: draft.direction,
            notes: draft.notes,
            manual_conversion: manual,
          };
          await mutation.execute(
            {
              mutationId,
              operation: "record_create",
              label: "记一笔",
              send: () => runtime.financeRecordCreate(request),
              lookup,
            },
            onSaved,
          );
        } else {
          const request = {
            ...common,
            precondition,
            money: { currency: draft.currency, amount: draft.amount },
            date: draft.date,
            direction: draft.direction,
            notes: draft.notes,
            manual_conversion: manual,
          };
          await mutation.execute(
            {
              mutationId,
              operation: "record_update",
              label: "修改收支记录",
              send: () => runtime.financeRecordUpdate(request),
              lookup,
            },
            onSaved,
          );
        }
      } else if (target.kind === "budget") {
        const request = {
          ...common,
          period_start_date: draft.date,
          period_end_date: addPlanningDays(draft.endDate, 1),
          limit: { currency: draft.currency, amount: draft.amount },
        };
        if (precondition === null)
          await mutation.execute(
            {
              mutationId,
              operation: "budget_create",
              label: "新建预算",
              send: () => runtime.financeBudgetCreate(request),
              lookup,
            },
            onSaved,
          );
        else
          await mutation.execute(
            {
              mutationId,
              operation: "budget_update",
              label: "修改预算",
              send: () =>
                runtime.financeBudgetUpdate({ ...request, precondition }),
              lookup,
            },
            onSaved,
          );
      } else {
        const request = {
          ...common,
          notes: draft.notes,
          expected: { currency: draft.currency, amount: draft.amount },
          manual_conversion: manual,
          planned_date: draft.date || null,
        };
        if (precondition === null) {
          const task =
            draft.taskMode === "existing"
              ? { kind: "existing" as const, task_id: draft.taskId }
              : { kind: draft.taskMode };
          await mutation.execute(
            {
              mutationId,
              operation: "purchase_create",
              label: "新建消费计划",
              send: () => runtime.financePurchaseCreate({ ...request, task }),
              lookup,
            },
            onSaved,
          );
        } else
          await mutation.execute(
            {
              mutationId,
              operation: "purchase_update",
              label: "修改消费计划",
              send: () =>
                runtime.financePurchaseUpdate({ ...request, precondition }),
              lookup,
            },
            onSaved,
          );
      }
    } catch (error) {
      setInputError(error);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void perform("save");
  };
  return (
    <dialog
      ref={dialog}
      className="planning-editor planning-finance-editor"
      aria-label={
        target.entityId === undefined
          ? `新建${LABELS[target.kind]}`
          : `${LABELS[target.kind]}详情`
      }
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <header className="planning-editor-header">
        <h2>
          {target.entityId === undefined
            ? `新建${LABELS[target.kind]}`
            : `${LABELS[target.kind]}详情`}
        </h2>
        <button
          type="button"
          className="planning-icon-button"
          title="关闭"
          aria-label="关闭财务详情"
          disabled={mutation.busy}
          onClick={close}
        >
          <X size={18} />
        </button>
      </header>
      <form className="planning-editor-form" onSubmit={submit}>
        <div className="planning-editor-body">
          {archived ? <p className="planning-notice">已归档</p> : null}
          {settled ? <p className="planning-notice">已记为支出</p> : null}
          <fieldset
            className="planning-fields"
            disabled={frozen || archived || settled || confirm === "settle"}
          >
            <div className="planning-field-grid">
              <label className="planning-field">
                {target.kind === "budget"
                  ? "预算金额"
                  : target.kind === "purchase"
                    ? "预计金额"
                    : "金额"}
                <input
                  ref={amountInput}
                  aria-label="金额"
                  inputMode="decimal"
                  required
                  pattern="[0-9]+(\.[0-9]{1,4})?"
                  value={draft.amount}
                  onChange={(event) =>
                    change("amount", event.currentTarget.value)
                  }
                />
              </label>
              <PlanningCurrencyField
                value={draft.currency}
                onChange={(value) => change("currency", value)}
              />
            </div>
            {target.kind === "record" ? (
              <>
                <fieldset
                  className="planning-view-segment"
                  aria-label="收支方向"
                >
                  {(
                    [
                      ["expense", "支出"],
                      ["income", "收入"],
                    ] as const
                  ).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      aria-pressed={draft.direction === value}
                      onClick={() => change("direction", value)}
                    >
                      {label}
                    </button>
                  ))}
                </fieldset>
                <div className="planning-field-grid">
                  <label className="planning-field">
                    标题
                    <input
                      maxLength={1024}
                      value={draft.title}
                      onChange={(event) =>
                        change("title", event.currentTarget.value)
                      }
                    />
                  </label>
                  <label className="planning-field">
                    分类
                    <input
                      maxLength={128}
                      value={draft.category}
                      onChange={(event) =>
                        change("category", event.currentTarget.value)
                      }
                    />
                  </label>
                </div>
              </>
            ) : (
              <label className="planning-field">
                名称
                <input
                  required
                  maxLength={1024}
                  value={draft.title}
                  onChange={(event) =>
                    change("title", event.currentTarget.value)
                  }
                />
              </label>
            )}
            {target.kind === "budget" ? (
              <div className="planning-field-grid">
                <label className="planning-field">
                  开始日期
                  <input
                    type="date"
                    required
                    value={draft.date}
                    onChange={(event) =>
                      change("date", event.currentTarget.value)
                    }
                  />
                </label>
                <label className="planning-field">
                  结束日期
                  <input
                    type="date"
                    required
                    min={draft.date}
                    value={draft.endDate}
                    onChange={(event) =>
                      change("endDate", event.currentTarget.value)
                    }
                  />
                </label>
              </div>
            ) : null}
            <details
              className="planning-advanced"
              open={advancedOpen}
              onToggle={(event) => setAdvancedOpen(event.currentTarget.open)}
            >
              <summary>更多</summary>
              {target.kind !== "budget" ? (
                <label className="planning-field">
                  {target.kind === "purchase" ? "计划日期" : "日期"}
                  <input
                    type="date"
                    value={draft.date}
                    required={target.kind === "record"}
                    onChange={(event) =>
                      change("date", event.currentTarget.value)
                    }
                  />
                </label>
              ) : null}
              {target.kind !== "record" ? (
                <label className="planning-field">
                  分类
                  <input
                    maxLength={128}
                    value={draft.category}
                    onChange={(event) =>
                      change("category", event.currentTarget.value)
                    }
                  />
                </label>
              ) : null}
              {target.kind !== "budget" ? (
                <>
                  <label className="planning-field">
                    备注
                    <textarea
                      rows={3}
                      maxLength={16384}
                      value={draft.notes}
                      onChange={(event) =>
                        change("notes", event.currentTarget.value)
                      }
                    />
                  </label>
                  <PlanningConversionFields
                    enabled={draft.conversion}
                    currency={draft.convertedCurrency}
                    amount={draft.convertedAmount}
                    onEnabled={(value) => change("conversion", value)}
                    onCurrency={(value) => change("convertedCurrency", value)}
                    onAmount={(value) => change("convertedAmount", value)}
                  />
                </>
              ) : null}
              {target.kind === "purchase" && target.entityId === undefined ? (
                <>
                  <label className="planning-field">
                    任务关联
                    <select
                      value={draft.taskMode}
                      onChange={(event) =>
                        change(
                          "taskMode",
                          event.currentTarget.value as FinanceDraft["taskMode"],
                        )
                      }
                    >
                      <option value="none">不关联</option>
                      <option value="create_dedicated">创建专属购买任务</option>
                      <option value="existing">关联已有任务</option>
                    </select>
                  </label>
                  {draft.taskMode === "existing" ? (
                    <label className="planning-field">
                      任务
                      <select
                        required
                        value={draft.taskId}
                        onChange={(event) =>
                          change("taskId", event.currentTarget.value)
                        }
                      >
                        <option value="">请选择</option>
                        {tasks.data?.items.map((task) => (
                          <option value={task.item_id} key={task.item_id}>
                            {task.title}
                          </option>
                        ))}
                      </select>
                      {tasks.data?.next_cursor != null ? (
                        <button
                          type="button"
                          className="planning-text-button"
                          disabled={tasks.pending}
                          onClick={tasks.loadMore}
                        >
                          更多任务
                        </button>
                      ) : null}
                      {tasks.error !== null ? (
                        <span className="planning-error">
                          {planningErrorMessage(tasks.error)}
                        </span>
                      ) : null}
                    </label>
                  ) : null}
                </>
              ) : null}
            </details>
          </fieldset>
          {original?.kind === "purchase" &&
          original.value.task_link.kind !== "none" &&
          onSelectTask !== undefined ? (
            <button
              type="button"
              className="planning-text-button"
              disabled={dirty || mutation.frozen}
              onClick={() => {
                if (original.value.task_link.kind !== "none")
                  onSelectTask(original.value.task_link.task_id);
              }}
            >
              {original.value.task_link.kind === "dedicated"
                ? "专属购买任务"
                : "关联任务"}
            </button>
          ) : null}
          {entity.error !== null || settings.error !== null ? (
            <p className="planning-error" role="alert">
              {planningErrorMessage(entity.error ?? settings.error)}{" "}
              <button
                type="button"
                className="planning-text-button"
                onClick={
                  target.entityId === undefined
                    ? settings.refresh
                    : entity.refresh
                }
              >
                重试
              </button>
            </p>
          ) : null}
          {baseline === null &&
          entity.error === null &&
          settings.error === null ? (
            <p className="planning-muted">正在读取</p>
          ) : null}
          {inputError !== null ? (
            <p className="planning-error" role="alert">
              {planningErrorMessage(inputError)}
            </p>
          ) : null}
          <PlanningResourceMutationFeedback state={mutation} />
          {original !== null ? (
            <button
              type="button"
              className="planning-text-button"
              disabled={mutation.frozen || entity.pending}
              onClick={() =>
                dirty || settlement !== null ? setConfirm("reload") : reload()
              }
            >
              <RefreshCw size={14} />
              重新读取
            </button>
          ) : null}
          {confirm !== null ? (
            <div className="planning-confirm" role="alert">
              <p>
                {confirm === "discard" || confirm === "navigate"
                  ? mutation.uncertain
                    ? "操作结果尚未确认，仍然关闭？"
                    : "放弃未保存的输入？"
                  : confirm === "reload"
                    ? "重新读取会放弃未保存的输入，已提交操作不会撤销。"
                    : confirm === "archive"
                      ? original?.kind === "record" &&
                        original.value.purchase_id !== null
                        ? "归档支出并撤销本次消费结算？"
                        : "归档这条记录？"
                      : "记为实际支出"}
              </p>
              {confirm === "settle" && settlement !== null ? (
                <fieldset
                  className="planning-fields"
                  disabled={mutation.frozen}
                >
                  <div className="planning-field-grid">
                    <label className="planning-field">
                      实际金额
                      <input
                        inputMode="decimal"
                        value={settlement.amount}
                        onChange={(event) =>
                          setSettlement({
                            ...settlement,
                            amount: event.currentTarget.value,
                          })
                        }
                      />
                    </label>
                    <PlanningCurrencyField
                      label="实际币种"
                      value={settlement.currency}
                      onChange={(value) =>
                        setSettlement({ ...settlement, currency: value })
                      }
                    />
                    <label className="planning-field">
                      支出日期
                      <input
                        type="date"
                        value={settlement.date}
                        onChange={(event) =>
                          setSettlement({
                            ...settlement,
                            date: event.currentTarget.value,
                          })
                        }
                      />
                    </label>
                  </div>
                  <PlanningConversionFields
                    enabled={settlement.conversion}
                    currency={settlement.convertedCurrency}
                    amount={settlement.convertedAmount}
                    onEnabled={(value) =>
                      setSettlement({ ...settlement, conversion: value })
                    }
                    onCurrency={(value) =>
                      setSettlement({ ...settlement, convertedCurrency: value })
                    }
                    onAmount={(value) =>
                      setSettlement({ ...settlement, convertedAmount: value })
                    }
                  />
                </fieldset>
              ) : null}
              <div className="planning-actions">
                <button
                  type="button"
                  className="planning-button"
                  disabled={mutation.busy}
                  onClick={() => {
                    if (confirm === "navigate") {
                      onNavigationCancelled?.();
                      setConfirm(settlement !== null ? "settle" : null);
                    } else {
                      if (confirm === "settle") setSettlement(null);
                      setConfirm(null);
                    }
                  }}
                >
                  取消
                </button>
                <button
                  type="button"
                  className="planning-button"
                  disabled={
                    mutation.busy ||
                    (mutation.uncertain &&
                      confirm !== "discard" &&
                      confirm !== "navigate")
                  }
                  onClick={() => {
                    if (confirm === "discard") onClose();
                    else if (confirm === "navigate") onNavigationConfirmed?.();
                    else if (confirm === "reload") reload();
                    else void perform(confirm);
                  }}
                >
                  确认
                </button>
              </div>
            </div>
          ) : null}
        </div>
        <footer className="planning-editor-actions">
          {archived ? (
            <button
              type="button"
              className="planning-button"
              disabled={frozen}
              onClick={() => void perform("restore")}
            >
              <RotateCcw size={15} />
              恢复
            </button>
          ) : (
            <>
              <button
                type="submit"
                className="planning-button planning-button--primary"
                disabled={
                  frozen ||
                  settled ||
                  confirm !== null ||
                  draft.amount.trim() === ""
                }
              >
                <Save size={15} />
                {mutation.busy ? "正在保存" : "保存"}
              </button>
              {original?.kind === "purchase" && !settled ? (
                <button
                  type="button"
                  className="planning-button"
                  disabled={frozen || dirty}
                  onClick={() => {
                    setSettlement({
                      ...draft,
                      date: createPlanningDateFormatter(timeZone)(Date.now())
                        .date,
                    });
                    setConfirm("settle");
                  }}
                >
                  <Check size={15} />
                  记为支出
                </button>
              ) : null}
              {original !== null ? (
                <button
                  type="button"
                  className="planning-icon-button"
                  title="归档"
                  aria-label="归档财务记录"
                  disabled={frozen || dirty}
                  onClick={() => setConfirm("archive")}
                >
                  <Archive size={15} />
                </button>
              ) : null}
            </>
          )}
        </footer>
      </form>
    </dialog>
  );
}
