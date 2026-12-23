import { useQuery } from "@tanstack/react-query";
import { NavLink } from "react-router";
import { runQueries, RunStatusBadge } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { formatTime } from "@/shared/lib";
import { EmptyState, Panel } from "@/shared/ui";
import styles from "./RunHistory.module.css";

export function RunHistory() {
  const runs = useQuery(runQueries.list());
  if (!runs.data || runs.data.length === 0) {
    return (
      <Panel title="Запуски">
        <EmptyState title="Запусков пока нет" />
      </Panel>
    );
  }
  return (
    <Panel title="Запуски" hint="хранятся в памяти агента" flush>
      <ol className={styles.list}>
        {runs.data.map((run) => (
          <li key={run.id}>
            <NavLink to={routes.run(run.id)} className={styles.row} viewTransition>
              <span className={styles.title}>{run.mode === "scenario" ? run.name : run.task}</span>
              <RunStatusBadge status={run.status} />
              <span className={styles.meta}>
                {formatTime(run.started_at)}
                {run.checks && `, проверки ${run.checks.passed} из ${run.checks.total}`}
                {run.mode === "llm" && (run.hardened ? ", защищённый промпт" : ", LLM")}
              </span>
            </NavLink>
          </li>
        ))}
      </ol>
    </Panel>
  );
}
