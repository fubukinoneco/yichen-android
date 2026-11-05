import { Plus, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import type {
  PlanningArchiveFilter,
  PlanningBudgetStatus,
  PlanningFinanceRecord,
  PlanningPurchasePlan,
} from "../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningReadonly, PlanningRuntimePort } from "./api.js";
import { addPlanningDays } from "./calendar/dates.js";
import { planningErrorMessage } from "./errors.js";
import { planningMoneyLabel } from "./finance-fields.js";
import type { PlanningFinanceEditorTarget } from "./planning-finance-editor.js";
import { usePlanningPagedRows } from "./use-paged-rows.js";
import { usePlanningQuery } from "./use-planning-query.js";

export type PlanningFinanceSection = "records" | "budgets" | "purchases";
export function PlanningFinancePanel({
  runtime,
  startDate,
  endDate,
  timeZone,
  initialSection = "records",
  onEdit,
}: Readonly<{
  runtime: PlanningRuntimePort;
  startDate: string;
  endDate: string;
  timeZone: string;
  initialSection?: PlanningFinanceSection;
  onEdit: (target: PlanningFinanceEditorTarget) => void;
}>) {
  const [start, setStart] = useState(startDate);
  const [end, setEnd] = useState(addPlanningDays(endDate, -1));
  const [section, setSection] = useState(initialSection);
  const [archive, setArchive] = useState<PlanningArchiveFilter>("active");
  const [currency, setCurrency] = useState("");
  useEffect(() => setSection(initialSection), [initialSection]);
  const range = {
    start_date: start,
    end_date: end === "" ? "" : addPlanningDays(end, 1),
    time_zone: timeZone,
  };
  const validRange = start !== "" && end !== "" && start <= end;
  const key = JSON.stringify({ range, archive, currency });
  const stats = usePlanningQuery(
    runtime,
    `finance:stats:${JSON.stringify(range)}`,
    () => runtime.financeStatistics({ range, category: null }),
    validRange,
  );
  const records = usePlanningPagedRows<PlanningReadonly<PlanningFinanceRecord>>(
    runtime,
    `records:${key}`,
    async (cursor) => {
      const result = await runtime.financeRecordsList({
        range,
        archive,
        direction: null,
        effective_currency: currency || null,
        category: null,
        page: { cursor, limit: 50 },
      });
      return {
        rows: result.records,
        next_cursor: result.next_cursor,
        change_cursor: result.change_cursor,
      };
    },
    (row) => row.record_id,
    validRange && section === "records",
  );
  const budgets = usePlanningPagedRows<PlanningReadonly<PlanningBudgetStatus>>(
    runtime,
    `budgets:${key}`,
    async (cursor) => {
      const result = await runtime.financeBudgetsList({
        range,
        archive,
        page: { cursor, limit: 50 },
      });
      return {
        rows: result.budgets,
        next_cursor: result.next_cursor,
        change_cursor: result.change_cursor,
      };
    },
    (row) => row.budget.budget_id,
    validRange && section === "budgets",
  );
  const purchases = usePlanningPagedRows<
    PlanningReadonly<PlanningPurchasePlan>
  >(
    runtime,
    `purchases:${key}`,
    async (cursor) => {
      const result = await runtime.financePurchasesList({
        range,
        archive,
        settled: null,
        page: { cursor, limit: 50 },
      });
      return {
        rows: result.purchases,
        next_cursor: result.next_cursor,
        change_cursor: result.change_cursor,
      };
    },
    (row) => row.purchase_id,
    validRange && section === "purchases",
  );
  const current =
    section === "records"
      ? records
      : section === "budgets"
        ? budgets
        : purchases;
  const createKind =
    section === "records"
      ? "record"
      : section === "budgets"
        ? "budget"
        : "purchase";
  const createLabel =
    section === "records"
      ? "记一笔"
      : section === "budgets"
        ? "新建预算"
        : "新建消费计划";
  return (
    <section className="planning-finance-panel" aria-label="收支与预算">
      <div className="planning-filter-bar">
        <label>
          开始
          <input
            type="date"
            aria-label="收支开始日期"
            value={start}
            onChange={(event) => setStart(event.currentTarget.value)}
          />
        </label>
        <label>
          结束
          <input
            type="date"
            aria-label="收支结束日期"
            value={end}
            min={start}
            onChange={(event) => setEnd(event.currentTarget.value)}
          />
        </label>
        <select
          aria-label="财务范围"
          value={archive}
          onChange={(event) =>
            setArchive(event.currentTarget.value as PlanningArchiveFilter)
          }
        >
          <option value="active">当前记录</option>
          <option value="archived">已归档</option>
          <option value="all">全部</option>
        </select>
        <button
          type="button"
          className="planning-icon-button"
          title="刷新"
          aria-label="刷新财务"
          disabled={current.pending || stats.pending}
          onClick={() => {
            current.refresh();
            stats.refresh();
          }}
        >
          <RefreshCw size={16} />
        </button>
      </div>
      {!validRange ? (
        <p className="planning-error planning-page-error" role="alert">
          结束日期不能早于开始日期
        </p>
      ) : null}
      <section className="planning-finance-totals" aria-label="收支汇总">
        {stats.data?.totals.map((total) => (
          <div className="planning-currency-summary" key={total.currency}>
            <strong>{total.currency}</strong>
            <span>
              收入 <b>{total.income}</b>
            </span>
            <span>
              支出 <b>{total.expense}</b>
            </span>
            <span>
              结余 <b>{total.net}</b>
            </span>
          </div>
        ))}
        {stats.data !== null && stats.data.totals.length === 0 ? (
          <p className="planning-muted">这段日期暂无收支</p>
        ) : null}
        {stats.error !== null ? (
          <p className="planning-error" role="alert">
            {planningErrorMessage(stats.error)}
          </p>
        ) : null}
      </section>
      <div className="planning-section-header planning-finance-section-heading">
        <fieldset className="planning-view-segment" aria-label="财务视图">
          {(
            [
              ["records", "明细"],
              ["budgets", "预算"],
              ["purchases", "消费计划"],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={section === value}
              onClick={() => setSection(value)}
            >
              {label}
            </button>
          ))}
        </fieldset>
        <button
          type="button"
          className="planning-button"
          onClick={() => onEdit({ kind: createKind, date: start })}
        >
          <Plus size={15} />
          {createLabel}
        </button>
      </div>
      {section === "records" ? (
        <div className="planning-filter-bar">
          <select
            aria-label="明细币种"
            value={currency}
            onChange={(event) => setCurrency(event.currentTarget.value)}
          >
            <option value="">全部币种</option>
            {stats.data?.totals.map((total) => (
              <option value={total.currency} key={total.currency}>
                {total.currency}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <div className="planning-finance-rows" aria-busy={current.pending}>
        <ul className="planning-record-list">
          {section === "records"
            ? records.data?.rows.map((record) => (
                <li key={record.record_id}>
                  <button
                    type="button"
                    className="planning-record"
                    onClick={() =>
                      onEdit({ kind: "record", entityId: record.record_id })
                    }
                  >
                    <span className="planning-record-main">
                      <strong>
                        {record.title ||
                          (record.direction === "expense" ? "支出" : "收入")}
                      </strong>
                      <span>
                        {record.date} · {record.category ?? "未分类"}
                        {record.purchase_id !== null ? " · 消费结算" : ""}
                      </span>
                    </span>
                    <span
                      className={`planning-money ${record.direction === "income" ? "is-income" : ""}`}
                    >
                      <strong>
                        {record.direction === "expense" ? "-" : "+"}
                        {planningMoneyLabel(
                          record.manual_conversion ?? record.money,
                        )}
                      </strong>
                      {record.manual_conversion !== null ? (
                        <small>{planningMoneyLabel(record.money)}</small>
                      ) : null}
                    </span>
                  </button>
                </li>
              ))
            : section === "budgets"
              ? budgets.data?.rows.map((status) => (
                  <li key={status.budget.budget_id}>
                    <button
                      type="button"
                      className={`planning-record${status.exceeded ? " is-budget-exceeded" : ""}`}
                      onClick={() =>
                        onEdit({
                          kind: "budget",
                          entityId: status.budget.budget_id,
                        })
                      }
                    >
                      <span className="planning-record-main">
                        <strong>{status.budget.title}</strong>
                        <span>
                          {status.budget.period_start_date} 至{" "}
                          {addPlanningDays(status.budget.period_end_date, -1)} ·{" "}
                          {status.budget.category ?? "全部分类"}
                        </span>
                      </span>
                      <span className="planning-money">
                        <strong>
                          {status.exceeded ? "超出预算" : "剩余"}{" "}
                          {status.budget.limit.currency} {status.remaining}
                        </strong>
                        <small>
                          已支出 {status.expense} / {status.budget.limit.amount}
                        </small>
                      </span>
                    </button>
                  </li>
                ))
              : purchases.data?.rows.map((purchase) => (
                  <li key={purchase.purchase_id}>
                    <button
                      type="button"
                      className="planning-record"
                      onClick={() =>
                        onEdit({
                          kind: "purchase",
                          entityId: purchase.purchase_id,
                        })
                      }
                    >
                      <span className="planning-record-main">
                        <strong>{purchase.title}</strong>
                        <span>
                          {purchase.planned_date ?? "未定日期"} ·{" "}
                          {purchase.settled_record_id === null
                            ? "待购买"
                            : "已记为支出"}
                        </span>
                      </span>
                      <span className="planning-money">
                        <strong>
                          {planningMoneyLabel(
                            purchase.manual_conversion ?? purchase.expected,
                          )}
                        </strong>
                        {purchase.manual_conversion !== null ? (
                          <small>{planningMoneyLabel(purchase.expected)}</small>
                        ) : null}
                      </span>
                    </button>
                  </li>
                ))}
        </ul>
        {current.data?.rows.length === 0 ? (
          <p className="planning-muted">暂无记录</p>
        ) : current.data === null && current.pending ? (
          <p className="planning-muted">正在读取</p>
        ) : null}
        {current.error !== null ? (
          <p className="planning-error" role="alert">
            {planningErrorMessage(current.error)}
          </p>
        ) : null}
        {current.data?.next_cursor != null ? (
          <button
            type="button"
            className="planning-button planning-load-more"
            disabled={current.pending}
            onClick={current.loadMore}
          >
            显示更多
          </button>
        ) : null}
      </div>
    </section>
  );
}
