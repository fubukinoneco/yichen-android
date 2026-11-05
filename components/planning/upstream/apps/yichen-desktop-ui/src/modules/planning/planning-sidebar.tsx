import { Plus } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { createPlanningMutationId, type PlanningRuntimePort } from "./api.js";
import { planningSystemTimeZone } from "./calendar/dates.js";
import {
  executePlanningMutation,
  PlanningMutationUncertainError,
  planningErrorMessage,
} from "./errors.js";
import { PlanningPendingOperationView } from "./pending-operation-view.js";
import {
  finishPlanningOperation,
  subscribePlanningOperationResults,
} from "./pending-operations.js";
import type { PlanningOpenTarget } from "./planning-page.js";
import { PlanningSidebarOverview } from "./planning-sidebar-overview.js";
import { usePlanningStyleSheet } from "./planning-style.js";
import { PlanningResourcePendingView } from "./use-resource-mutation.js";
import { planningRuntimeViewKey } from "./view-scope.js";

export type PlanningSidebarProps = Readonly<{
  runtime: PlanningRuntimePort;
  timeZone?: string;
  onOpen: (target?: PlanningOpenTarget) => void;
}>;
export function PlanningSidebar(props: PlanningSidebarProps) {
  usePlanningStyleSheet();
  return (
    <PlanningSidebarContent
      key={planningRuntimeViewKey(props.runtime)}
      {...props}
    />
  );
}
function PlanningSidebarContent({
  runtime,
  timeZone = planningSystemTimeZone(),
  onOpen,
}: PlanningSidebarProps) {
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const pending = useRef<Readonly<{
    mutation_id: string;
    title: string;
    notes: string;
    parent_task_id: null;
    task_date: null;
  }> | null>(null);
  const busyRef = useRef(false);
  const scope = useRef(runtime);
  const live = useRef(true);
  scope.current = runtime;
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  useEffect(
    () =>
      subscribePlanningOperationResults(runtime, (resolution) => {
        if (
          !live.current ||
          busyRef.current ||
          pending.current?.mutation_id !== resolution.mutationId
        )
          return;
        pending.current = null;
        if (resolution.status === "committed") {
          setTitle("");
          setError(null);
        } else setError(resolution.error);
      }),
    [runtime],
  );
  const uncertain = error instanceof PlanningMutationUncertainError;

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    if (busyRef.current || (!uncertain && title.trim() === "")) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    const request = pending.current ?? {
      mutation_id: createPlanningMutationId(),
      title: title.trim(),
      notes: "",
      parent_task_id: null,
      task_date: null,
    };
    pending.current = request;
    try {
      await executePlanningMutation(
        runtime,
        request.mutation_id,
        "task_create",
        () => runtime.taskCreate(request),
      );
      if (live.current && scope.current === runtime) {
        pending.current = null;
        setTitle("");
        setError(null);
      }
    } catch (failure) {
      if (live.current && scope.current === runtime) {
        setError(failure);
        if (!(failure instanceof PlanningMutationUncertainError))
          pending.current = null;
      }
    } finally {
      busyRef.current = false;
      if (live.current && scope.current === runtime) setBusy(false);
    }
  };

  const lookup = async () => {
    const request = pending.current;
    if (request === null || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      const result = await runtime.operationGet({
        mutation_id: request.mutation_id,
      });
      if (
        live.current &&
        scope.current === runtime &&
        result.receipt !== null &&
        result.receipt.action === "task_create" &&
        result.receipt.mutation_id === request.mutation_id
      ) {
        finishPlanningOperation(runtime, request.mutation_id, {
          mutationId: request.mutation_id,
          status: "committed",
          receipt: result.receipt,
        });
        pending.current = null;
        setTitle("");
        setError(null);
      }
    } catch (failure) {
      if (live.current && scope.current === runtime)
        setError(
          new PlanningMutationUncertainError(request.mutation_id, failure),
        );
    } finally {
      busyRef.current = false;
      if (live.current && scope.current === runtime) setBusy(false);
    }
  };

  return (
    <PlanningSidebarOverview
      runtime={runtime}
      timeZone={timeZone}
      onOpen={onOpen}
      pendingOperations={<PlanningResourcePendingView runtime={runtime} />}
    >
      <form
        className="planning-quick-capture"
        onSubmit={(event) => void submit(event)}
      >
        <input
          aria-label="新任务标题"
          placeholder="新任务"
          required
          maxLength={1024}
          value={title}
          disabled={busy || uncertain}
          onChange={(event) => {
            setTitle(event.currentTarget.value);
            setError(null);
            pending.current = null;
          }}
        />
        <button
          type="submit"
          className="planning-icon-button"
          aria-label="添加任务"
          title="添加任务"
          disabled={busy || uncertain || title.trim() === ""}
        >
          <Plus size={17} />
        </button>
      </form>
      {error !== null ? (
        <p className="planning-error" role="alert">
          {planningErrorMessage(error)}
        </p>
      ) : null}
      {uncertain ? (
        <div className="planning-actions">
          <button
            type="button"
            className="planning-text-button"
            disabled={busy}
            onClick={() => void lookup()}
          >
            查询结果
          </button>
          <button
            type="button"
            className="planning-text-button"
            disabled={busy}
            onClick={() => void submit()}
          >
            重试同次操作
          </button>
        </div>
      ) : (
        <PlanningPendingOperationView runtime={runtime} />
      )}
    </PlanningSidebarOverview>
  );
}
