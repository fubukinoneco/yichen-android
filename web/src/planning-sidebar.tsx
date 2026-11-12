import { useEffect, useRef, useState, type TouchEvent } from "react";
import { createRoot } from "react-dom/client";
import { ArrowUpRight, CalendarDays, ListTodo, Wallet } from "lucide-react";
import { planningAmountRatio } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-sidebar-finance.js";
import { invokeHost } from "./native-host.js";
import { incomeShare, projectSidebar, sidebarSnapshotFromNative, taskPercent, type SidebarSnapshot } from "./planning-projection.js";

export function mountPlanningSidebar(element: HTMLElement) {
  const root = createRoot(element);
  let refresh = () => {};
  function View() {
    const [revision, update] = useState(0);
    const [state, setState] = useState<{ data?: SidebarSnapshot; error?: boolean }>({});
    const [navigationError, setNavigationError] = useState(false);
    const navigationAttempt = useRef(0);
    const sidebar = useRef<HTMLElement>(null);
    const gesture = useRef<{ panel: HTMLElement; startY: number; released: boolean } | null>(null);
    const releaseOuter = () => { void invokeHost("presentation.scroll_intercept", { disallow: false }).catch(() => undefined); };
    const touchStart = (event: TouchEvent<HTMLElement>) => {
      const panel = (event.target as HTMLElement).closest<HTMLElement>(".projection-scroll");
      if (!panel || panel.scrollHeight <= panel.clientHeight || event.touches.length !== 1) {
        gesture.current = null; releaseOuter(); return;
      }
      gesture.current = { panel, startY: event.touches[0].clientY, released: false };
    };
    const touchMove = (event: TouchEvent<HTMLElement>) => {
      const current = gesture.current;
      if (!current || current.released || event.touches.length !== 1) return;
      const delta = event.touches[0].clientY - current.startY;
      if (Math.abs(delta) < 8) return;
      const atEdge = delta > 0 ? current.panel.scrollTop <= 1
        : current.panel.scrollTop + current.panel.clientHeight >= current.panel.scrollHeight - 1;
      if (atEdge) { current.released = true; releaseOuter(); }
    };
    refresh = () => update((value) => value + 1);
    useEffect(() => {
      let active = true;
      void invokeHost("presentation.sidebar").then(sidebarSnapshotFromNative).then((data) => {
        if (active) setState({ data });
      }).catch(() => { if (active) setState((previous) => ({ ...previous, error: true })); });
      return () => { active = false; };
    }, [revision]);
    const open = (target: Record<string, unknown>) => {
      const attempt = ++navigationAttempt.current;
      setNavigationError(false);
      void invokeHost("presentation.open", target).catch(() => {
        if (attempt === navigationAttempt.current) setNavigationError(true);
      });
    };
    const data = state.data;
    useEffect(() => {
      const node = sidebar.current;
      if (!node || typeof ResizeObserver !== "function") return;
      let lastHeight = 0;
      const observer = new ResizeObserver(() => {
        const height = Math.ceil(node.getBoundingClientRect().height);
        if (!Number.isFinite(height) || height <= 0 || height > 4096 || height === lastHeight) return;
        lastHeight = height;
        void invokeHost("presentation.sidebar_height", { height }).catch(() => undefined);
      });
      observer.observe(node);
      return () => observer.disconnect();
    }, [Boolean(data)]);
    if (!data) return <p className="sidebar-notice" role="status">{state.error ? "计划暂时无法读取" : "正在读取计划"}</p>;
    const projection = projectSidebar(data);
    const today = data.range.start_date;
    const calendarMore = data.calendar.next_cursor != null || data.recurrences.has_more;
    return <section ref={sidebar} className="planning-compact" aria-label="计划模块摘要" onTouchStart={touchStart} onTouchMove={touchMove}
      onTouchEnd={() => { gesture.current = null; }} onTouchCancel={() => { gesture.current = null; }}>
      {state.error && <p className="sidebar-notice" role="alert">刷新失败，当前为上次读取内容</p>}
      {navigationError && <p className="sidebar-notice" role="alert">无法打开，请重新选择</p>}
      <section className="projection-section" aria-label="计划">
        <header><h2><CalendarDays size={16}/>计划</h2><button title="打开计划" aria-label="打开计划" onClick={() => open({ view: "plans" })}><ArrowUpRight size={17}/></button></header>
        <div className="projection-scroll plan-scroll" tabIndex={0} aria-label="今日与未来计划">
          {projection.dates.map((date) => {
            const entries = projection.entries.get(date) ?? [];
            if (entries.length === 0 && date !== today) return null;
            return <div key={date} className="plan-date-group">
              <p className="projection-date">{date === today ? "今日" : date.slice(5).replace("-", "/")}</p>
              {entries.length === 0 && <p className="sidebar-notice">{calendarMore ? "更多计划请打开查看" : "今日暂无计划"}</p>}
              {entries.map(({ item, timeLabel }) => {
                const occurrence = projection.occurrences.get(item.item_id);
                const target = occurrence ? { seriesId: occurrence.series_id, occurrenceId: occurrence.occurrence_id }
                  : { itemId: item.item_id, view: "plans" };
                return <button key={item.item_id} className={`projection-plan-row ${date === today ? "is-today" : "is-future"}`}
                  data-item-id={item.item_id} title={`${item.title} · ${date} ${timeLabel}`} onClick={() => open(target)}>
                  <i className="status-dot" aria-hidden="true"/><span>{item.title}</span><small>{timeLabel}</small>
                </button>;
              })}
            </div>;
          })}
          <button className="projection-more" onClick={() => open({ view: "plans" })}>{calendarMore ? "更多计划 · 查看全部" : "查看全部计划"}</button>
        </div>
      </section>
      <section className="projection-section" aria-label="任务">
        <header><h2><ListTodo size={16}/>任务</h2><button title="打开任务" aria-label="打开任务" onClick={() => open({ view: "tasks" })}><ArrowUpRight size={17}/></button></header>
        <div className="projection-scroll task-scroll" tabIndex={0} aria-label="任务进度">
          {data.tasks.items.map((task) => {
            const progress = projection.progress.get(task.item_id);
            const percent = taskPercent(progress);
            return <button key={task.item_id} className={`projection-task-row is-${task.task_status}`} data-task-id={task.item_id}
              title={task.title} onClick={() => open({ itemId: task.item_id, view: "tasks" })}>
              <span className="task-title"><strong>{task.title}</strong><small>{percent === null ? "暂无有效子任务" : `${percent}%`}</small></span>
              <span className="task-progress" role="progressbar" aria-label={`${task.title} 总进度`} aria-valuemin={0} aria-valuemax={100}
                aria-valuenow={percent ?? undefined} aria-valuetext={progress ? `${progress.completed_leaf_tasks}/${progress.total_leaf_tasks} 叶任务完成` : "进度暂不可用"}>
                <i style={{ width: `${percent ?? 0}%` }}/>
              </span>
            </button>;
          })}
          {data.tasks.items.length === 0 && <p className="sidebar-notice">暂无任务</p>}
          <button className="projection-more" onClick={() => open({ view: "tasks" })}>{data.tasks.next_cursor ? "更多任务 · 查看全部" : "查看全部任务"}</button>
        </div>
      </section>
      <section className="projection-section" aria-label="记账">
        <header><h2><Wallet size={16}/>记账</h2><button title="打开记账" aria-label="打开记账" onClick={() => open({ view: "finance", financeSection: "records" })}><ArrowUpRight size={17}/></button></header>
        <div className="projection-scroll money-scroll" tabIndex={0} aria-label="本月收支与预算">
          {data.finance.projection.totals.map((total) => {
            const share = incomeShare(total.income, total.expense);
            return <button className="projection-money-row" key={total.currency} title={`本月 ${total.currency} 收支`}
              onClick={() => open({ view: "finance", financeSection: "records" })}>
              <span className="money-chart" role="img" aria-label={`${total.currency} 本月收入 ${total.income}，支出 ${total.expense}`}>
                <span className={`money-pie ${share === null ? "is-empty" : ""}`} style={share === null ? undefined : { background: `conic-gradient(#168976 0% ${share}%, #e28b66 ${share}% 100%)` }}>
                  <span><b>{share === null ? "0" : `${Math.round(share)}%`}</b></span>
                </span>
              </span>
              <span className="money-numbers"><strong>{total.currency} <small>本月</small></strong>
                <span><i className="status-dot income"/>收入 <b>{total.income}</b></span>
                <span><i className="status-dot expense"/>支出 <b>{total.expense}</b></span>
                <small>净收支 {total.net}</small>
              </span>
            </button>;
          })}
          {data.finance.projection.totals.length === 0 && <button className="projection-money-row" onClick={() => open({ view: "finance", financeSection: "records" })}>
            <span className="money-chart"><span className="money-pie is-empty"><span><b>0</b></span></span></span>
            <span className="money-numbers"><strong>本月收支</strong><small>暂无记录</small></span>
          </button>}
          {data.finance.projection.budgets.budgets.map(({ budget, expense, remaining, exceeded }) => <button className={`projection-budget-row ${exceeded ? "is-exceeded" : ""}`} key={budget.budget_id}
            onClick={() => open({ budgetId: budget.budget_id })}>
            <span className="task-title"><strong>{budget.title}</strong><small>{budget.limit.currency}</small></span>
            <small>{budget.period_start_date} 至 {budget.period_end_date}（不含）</small>
            <span className="task-progress" role="progressbar" aria-label={`${budget.title} 已用预算`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={planningAmountRatio(expense, budget.limit.amount)}>
              <i style={{ width: `${planningAmountRatio(expense, budget.limit.amount)}%` }}/>
            </span><small>已用 {expense} · {exceeded ? `超出 ${remaining.replace(/^-/, "")}` : `剩余 ${remaining}`}</small>
          </button>)}
          <button className="projection-more" onClick={() => open({ view: "finance", financeSection: "budgets" })}>{data.finance.projection.budgets.next_cursor ? "更多预算 · 查看全部" : "查看预算"}</button>
        </div>
      </section>
    </section>;
  }
  root.render(<View/>);
  return { dispose: () => root.unmount(), refresh: () => refresh(),
    setDisplayPercent: (percent: number) => { element.dataset.displayPercent = String(percent); } };
}
