import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { flowOf, summaryQueries } from "@/entities/summary";
import { routes } from "@/shared/config";
import { cn, formatInt, plural } from "@/shared/lib";
import { ErrorState, Panel, Skeleton } from "@/shared/ui";
import { ApprovalMetrics } from "./ApprovalMetrics";
import styles from "./StatsOverview.module.css";

type Lane = ReturnType<typeof flowOf>["lanes"][number];

function LaneRow({ lane }: { lane: Lane }) {
  const className = cn(
    styles.lane,
    styles[lane.kind],
    lane.value ? styles[lane.tone] : styles.zero,
  );
  const content = (
    <>
      <span className={styles.path} aria-hidden />
      <strong className={styles.value}>{formatInt(lane.value)}</strong>
      <span className={styles.label}>{lane.label}</span>
    </>
  );
  return (
    <li>
      {lane.key === "pending" ? (
        <Link className={className} to={routes.approvals} viewTransition>
          {content}
        </Link>
      ) : (
        <div className={className}>{content}</div>
      )}
    </li>
  );
}

export function StatsOverview() {
  const { data, isPending, error, refetch } = useQuery(summaryQueries.summary());
  if (!data)
    return (
      <Panel flush className={styles.placeholder}>
        {isPending ? (
          <Skeleton lines={5} />
        ) : (
          <ErrorState title="Сводка не загрузилась" error={error} onRetry={() => void refetch()} />
        )}
      </Panel>
    );

  const { total, lanes } = flowOf(data.counters.intents);
  return (
    <section className={styles.flow} aria-label="Что стало с действиями агента">
      <p className={styles.asked}>
        <strong className={styles.total}>{formatInt(total)}</strong>
        {plural(total, "действие", "действия", "действий")} попросил агент
      </p>
      <span className={styles.barrier} aria-hidden />
      <ul className={styles.lanes}>
        {lanes.map((lane) => (
          <LaneRow key={lane.key} lane={lane} />
        ))}
      </ul>
      <div className={styles.people}>
        <ApprovalMetrics
          stats={data.approvals}
          period={
            data.approvals.window_hours === 24 ? "за сутки" : `за ${data.approvals.window_hours} ч`
          }
        />
      </div>
    </section>
  );
}
