import { useQuery } from "@tanstack/react-query";
import { NavLink } from "react-router";
import { faultWasOff, runOutcome, runQueries, type Run, type Scenario } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { cn, formatDuration, formatTime } from "@/shared/lib";
import { EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import styles from "./RunHistory.module.css";

function meta(run: Run): string {
  const parts = [formatTime(run.started_at)];
  if (run.finished_at)
    parts.push(formatDuration(Date.parse(run.finished_at) - Date.parse(run.started_at)));
  if (run.mode === "llm") parts.push("модель");
  if (
    run.status === "done" &&
    run.checks &&
    run.checks.passed < run.checks.total &&
    !faultWasOff(run)
  )
    parts.push(`проверки ${run.checks.passed} из ${run.checks.total}`);
  return parts.join(", ");
}

function RunLink({ run, scenarios }: { run: Run; scenarios: readonly Scenario[] }) {
  const outcome = runOutcome(run);
  const title =
    run.mode === "llm" ? run.task : (scenarios.find((s) => s.name === run.name)?.title ?? run.name);
  return (
    <NavLink to={routes.run(run.id)} className={styles.row} viewTransition>
      <span className={styles.title}>{title}</span>
      <span className={cn(styles.outcome, styles[outcome.tone])}>{outcome.label}</span>
      <span className={styles.meta}>{meta(run)}</span>
    </NavLink>
  );
}

export function RunHistory() {
  const runs = useQuery(runQueries.list());
  const scenarios = useQuery(runQueries.scenarios());
  return (
    <Panel title="Прошлые запуски" flush>
      {runs.isPending ? (
        <Skeleton lines={4} />
      ) : !runs.data ? (
        <ErrorState
          title="Прошлые запуски не загрузились"
          error={runs.error}
          onRetry={() => void runs.refetch()}
        />
      ) : runs.data.length === 0 ? (
        <EmptyState title="Запусков ещё не было">Выберите сценарий.</EmptyState>
      ) : (
        <ol className={styles.list}>
          {runs.data.map((run) => (
            <li key={run.id}>
              <RunLink run={run} scenarios={scenarios.data ?? []} />
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}
