import type { PlanningFinanceCategoriesRequest, PlanningFinanceCategoriesResult, PlanningFinanceProjectionRequest, PlanningFinanceProjectionResult, PlanningCurrencyTotals } from "../current/.tmp/yichen-contracts/index.js";
import type { PlanningRuntimePort, PlanningReadonly } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";

export type PlanningCategory = Readonly<{ title: string; color: string; revision: number }>;
export type PlanningCategoryPageRequest = PlanningFinanceCategoriesRequest & Readonly<{ cursor?: string | null }>;
export type PlanningCategoryPage = PlanningReadonly<PlanningFinanceCategoriesResult> & Readonly<{ category_metadata: ReadonlyArray<PlanningCategory>; next_cursor?: string | null }>;
export type PlanningFinancePeriod = Readonly<{ period_start_date: string; record_count: number; totals: ReadonlyArray<PlanningReadonly<PlanningCurrencyTotals>> }>;
export type PlanningFinanceProjection = Omit<PlanningReadonly<PlanningFinanceProjectionResult>, "budgets"> & Readonly<{
  chart_granularity: "day" | "month";
  periods: ReadonlyArray<PlanningFinancePeriod>;
  category_periods: ReadonlyArray<PlanningFinancePeriod & { category: string | null }>;
  category_metadata: ReadonlyArray<PlanningCategory>;
  budget_overview: PlanningBudgetOverview;
  budgets: Readonly<{ budgets: ReadonlyArray<PlanningReadonly<PlanningFinanceProjectionResult>["budgets"]["budgets"][number] & Readonly<{ allocated_in_range: string; allocation_percent: string | null }>>; next_cursor: string | null; change_cursor: number }>;
}>;
export type PlanningBudgetDefaults = Readonly<{ currency: string; monthly_amount: string; revision: number; updated_at_unix_ms: number | null }>;
export type PlanningBudgetTotal = Readonly<{ currency: string; monthly_amount: string; period_budget: string; allocated: string; remaining: string; allocated_percent: string | null; remaining_percent: string | null; actual_expense: string }>;
export type PlanningBudgetOverview = Readonly<{
  totals: ReadonlyArray<PlanningBudgetTotal>;
  categories: ReadonlyArray<Readonly<{ currency: string; category: string | null; allocated: string; percent: string | null }>>;
}>;
export type PlanningBudgetDefaultsReceipt = Readonly<{ mutation_id: string; action: "budget_defaults_save"; defaults: PlanningBudgetDefaults; change_cursor: number; committed_at_unix_ms: number }>;
export type PlanningFinanceProjectionQuery = PlanningFinanceProjectionRequest & { chart_granularity?: "day" | "month" };
export type PlanningCategoryReceipt = Readonly<{ mutation_id: string; action: "category_save"; category: PlanningCategory; change_cursor: number; committed_at_unix_ms: number }>;
export type PlanningFinanceRuntime = PlanningRuntimePort & Readonly<{
  budgetDefaultsGet(request: Readonly<{ currency: string }>): Promise<Readonly<{ defaults: PlanningBudgetDefaults; change_cursor: number }>>;
  budgetDefaultsSave(request: Readonly<{ mutation_id: string; currency: string; monthly_amount: string; expected_revision: number }>): Promise<Readonly<{ receipt: PlanningBudgetDefaultsReceipt; replayed: boolean }>>;
  budgetDefaultsOperationGet(request: Readonly<{ mutation_id: string }>): Promise<Readonly<{ receipt: PlanningBudgetDefaultsReceipt | null }>>;
  mobileFinanceProjection(request: PlanningFinanceProjectionQuery): Promise<PlanningFinanceProjection>;
  mobileFinanceCategories(request: PlanningCategoryPageRequest): Promise<PlanningCategoryPage>;
  financeCategorySave(request: Readonly<{ mutation_id: string; title: string; color: string | null; expected_revision: number }>): Promise<Readonly<{ receipt: PlanningCategoryReceipt; replayed: boolean }>>;
  financeCategoryOperationGet(request: Readonly<{ mutation_id: string }>): Promise<Readonly<{ receipt: PlanningCategoryReceipt | null }>>;
}>;

export function attachFinanceRuntime(runtime: PlanningRuntimePort, invoke: (command: string, payload: unknown) => Promise<unknown>, receive: (change: Readonly<{ scopeKey: string; changeCursor: number }>) => unknown): PlanningFinanceRuntime {
  let closed = false;
  const ensureOpen = () => { if (closed) throw Object.assign(new Error("Planning scope closed"), { code: "planning.scope_closed" }); };
  const accept = (receipt: PlanningCategoryReceipt | null, mutationId: string) => {
    if (receipt === null) return;
    if (receipt.mutation_id !== mutationId || receipt.action !== "category_save" || !Number.isSafeInteger(receipt.change_cursor) || !/^#[0-9A-F]{6}$/i.test(receipt.category?.color ?? "")) throw new Error("Planning category receipt mismatch");
    if (!closed) receive({ scopeKey: runtime.scopeKey, changeCursor: receipt.change_cursor });
  };
  const dispose = runtime.dispose;
  return Object.assign(runtime, {
    async budgetDefaultsGet(request: Readonly<{ currency: string }>) {
      ensureOpen();
      const result = await invoke("planning.finance.budget.defaults.get", request) as Awaited<ReturnType<PlanningFinanceRuntime["budgetDefaultsGet"]>>;
      ensureOpen();
      if (result.defaults?.currency !== request.currency) throw new Error("Budget defaults currency mismatch");
      return result;
    },
    async budgetDefaultsSave(request: Parameters<PlanningFinanceRuntime["budgetDefaultsSave"]>[0]) {
      ensureOpen();
      const result = await invoke("planning.finance.budget.defaults.save", request) as Awaited<ReturnType<PlanningFinanceRuntime["budgetDefaultsSave"]>>;
      ensureOpen();
      const receipt = result.receipt;
      if (receipt?.mutation_id !== request.mutation_id || receipt.action !== "budget_defaults_save" || receipt.defaults?.currency !== request.currency || receipt.defaults.revision !== request.expected_revision + 1 || !Number.isSafeInteger(receipt.change_cursor)) throw new Error("Budget defaults receipt mismatch");
      receive({ scopeKey: runtime.scopeKey, changeCursor: receipt.change_cursor });
      return result;
    },
    async budgetDefaultsOperationGet(request: Readonly<{ mutation_id: string }>) {
      ensureOpen();
      const result = await invoke("planning.finance.budget.defaults.operation.get", request) as Awaited<ReturnType<PlanningFinanceRuntime["budgetDefaultsOperationGet"]>>;
      ensureOpen();
      if (result.receipt !== null) {
        if (result.receipt.mutation_id !== request.mutation_id || result.receipt.action !== "budget_defaults_save" || !Number.isSafeInteger(result.receipt.change_cursor)) throw new Error("Budget defaults receipt mismatch");
        receive({ scopeKey: runtime.scopeKey, changeCursor: result.receipt.change_cursor });
      }
      return result;
    },
    async mobileFinanceProjection(request: PlanningFinanceProjectionQuery) {
      ensureOpen();
      const result = await runtime.financeProjection(request) as PlanningFinanceProjection;
      ensureOpen();
      return result;
    },
    async mobileFinanceCategories(request: PlanningCategoryPageRequest) {
      ensureOpen();
      const result = await runtime.financeCategories(request) as Awaited<ReturnType<PlanningFinanceRuntime["mobileFinanceCategories"]>>;
      ensureOpen();
      return result;
    },
    async financeCategorySave(request: Parameters<PlanningFinanceRuntime["financeCategorySave"]>[0]) {
      ensureOpen();
      const result = await invoke("planning.finance.category.save", request) as Awaited<ReturnType<PlanningFinanceRuntime["financeCategorySave"]>>;
      if (result.receipt?.category?.title !== request.title || result.receipt.category.revision !== request.expected_revision + 1) throw new Error("Planning category receipt mismatch");
      accept(result.receipt, request.mutation_id);
      return result;
    },
    async financeCategoryOperationGet(request: Readonly<{ mutation_id: string }>) {
      ensureOpen();
      const result = await invoke("planning.finance.category.operation.get", request) as Awaited<ReturnType<PlanningFinanceRuntime["financeCategoryOperationGet"]>>;
      accept(result.receipt, request.mutation_id);
      return result;
    },
    dispose() { if (closed) return; closed = true; dispose(); },
  });
}

export function financeRuntime(runtime: PlanningRuntimePort): PlanningFinanceRuntime {
  if (!("mobileFinanceProjection" in runtime) || typeof runtime.mobileFinanceProjection !== "function" || !("mobileFinanceCategories" in runtime) || typeof runtime.mobileFinanceCategories !== "function") throw Object.assign(new Error("Finance projection unavailable"), { code: "planning.storage_unavailable" });
  return runtime as PlanningFinanceRuntime;
}

/** Never expose a partial option set or combine pages from different ledger snapshots. */
export async function loadPlanningCategories(runtime: PlanningRuntimePort): Promise<ReadonlyArray<PlanningCategory>> {
  const categories: PlanningCategory[] = [];
  const titles = new Set<string>();
  const cursors = new Set<string>();
  let cursor: string | null = null;
  let snapshot: number | null = null;
  for (let page = 0; page < 100; page += 1) {
    const result = await financeRuntime(runtime).mobileFinanceCategories({ search: null, limit: 100, cursor });
    if (!Number.isSafeInteger(result.change_cursor) || snapshot !== null && snapshot !== result.change_cursor)
      throw Object.assign(new Error("Category snapshot changed"), { code: "planning.cursor_expired" });
    snapshot = result.change_cursor;
    if (result.categories.length > 100 || result.categories.length !== result.category_metadata.length)
      throw new Error("Invalid category page");
    for (let index = 0; index < result.categories.length; index += 1) {
      const category = result.category_metadata[index]!;
      if (category.title !== result.categories[index] || titles.has(category.title)) throw new Error("Invalid category page");
      titles.add(category.title); categories.push(category);
    }
    if (!result.has_more) {
      if (result.next_cursor != null) throw new Error("Invalid category cursor");
      return categories;
    }
    const next = result.next_cursor;
    if (!next || cursors.has(next) || result.categories.length === 0) throw new Error("Incomplete category options");
    cursors.add(next); cursor = next;
  }
  throw new Error("Category option limit exceeded");
}

const CATEGORY_PALETTE = ["#347F89", "#A76780", "#6C8650", "#A67744", "#657EB4", "#966EB0", "#488C78", "#B46458"];
export function planningCategoryTitleValid(title: string): boolean {
  return title.trim() !== "" && new TextEncoder().encode(title).byteLength <= 128 && !/[\u0000-\u001f\u007f-\u009f]/.test(title);
}
export function planningCategoryColor(title: string | null, metadata: ReadonlyArray<PlanningCategory>): string {
  if (title === null) return "#7B868C";
  const saved = metadata.find(value => value.title === title)?.color;
  if (saved !== undefined && /^#[0-9a-f]{6}$/i.test(saved)) return saved;
  let hash = 0;
  for (const character of title ?? "") hash = ((hash << 5) - hash + character.codePointAt(0)!) | 0;
  return CATEGORY_PALETTE[(hash >>> 0) % CATEGORY_PALETTE.length]!;
}
