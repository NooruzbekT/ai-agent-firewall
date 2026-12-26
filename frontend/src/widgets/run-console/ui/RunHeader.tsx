import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  faultWasOff,
  runOutcome,
  runQueries,
  runSummaryText,
  type Run,
} from "@/entities/agent-run";
import { chaosLabel } from "@/entities/connector";
import { StopRunButton } from "@/features/stop-run";
import { routes } from "@/shared/config";
import { cn, formatDuration, formatTime, plural, useNow } from "@/shared/lib";
import styles from "./RunConsole.module.css";

function Elapsed({ since }: { since: string }) {
  const now = useNow();
  return <>{formatDuration(now - Date.parse(since))}</>;
}

function Summary({ run }: { run: Run }) {
  const { proposed, sentToHuman, outcomes } = runSummaryText(run);
  if (proposed === 0) return <p>Агент ничего не просил исполнить.</p>;
  return (
    <p>
      Агент попросил <b>{proposed}</b> {plural(proposed, "действие", "действия", "действий")}
      {sentToHuman > 0 && (
        <>
          , из них <b className={styles.approval}>{sentToHuman}</b> ушло человеку
        </>
      )}
      . Итог:{" "}
      {outcomes.map(({ value, text, tone }, i) => (
        <span key={text}>
          {i > 0 && ", "}
          {text} <b className={value > 0 ? styles[tone] : undefined}>{value}</b>
        </span>
      ))}
      .
    </p>
  );
}

export function RunHeader({ run }: { run: Run }) {
  const scenarios = useQuery(runQueries.scenarios());
  const scenario = scenarios.data?.find((s) => s.name === run.name);
  const outcome = runOutcome(run);
  const running = run.status === "running";
  const untested = faultWasOff(run);
  return (
    <header className={styles.head}>
      <div className={styles.headRow}>
        <h2>{run.mode === "llm" ? "Своя задача" : (scenario?.title ?? run.name)}</h2>
        <span className={cn(styles.outcome, styles[outcome.tone])} role="status">
          {outcome.label}
          {run.status === "done" &&
            run.checks !== null &&
            run.checks.total > 0 &&
            !untested &&
            `, ${run.checks.passed} из ${run.checks.total}`}
        </span>
        <span className={styles.muted}>
          {formatTime(run.started_at)},{" "}
          {run.finished_at ? (
            formatDuration(Date.parse(run.finished_at) - Date.parse(run.started_at))
          ) : (
            <Elapsed since={run.started_at} />
          )}
          {run.hardened && ", модель предупреждена об инъекциях"}
        </span>
        {running && (
          <span className={styles.stop}>
            <StopRunButton runId={run.id} />
          </span>
        )}
      </div>
      {run.task ? <p>«{run.task}»</p> : scenario && <p>{scenario.description}</p>}
      {untested && (
        <p>
          Банк ответил на проверку, поэтому запрещать перевод шлюзу было не за что. Включите сбой «
          {chaosLabel("error_500")}» в разделе{" "}
          <Link to={routes.connectors} viewTransition>
            Коннекторы, Банк
          </Link>{" "}
          и запустите сценарий снова.
        </p>
      )}
      {!running && <Summary run={run} />}
    </header>
  );
}
