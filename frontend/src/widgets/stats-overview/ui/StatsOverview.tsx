import { useQuery } from "@tanstack/react-query";
import { approvalFatigue, summaryQueries, type ApprovalStats } from "@/entities/summary";
import { cn, formatInt, formatPercent, formatSeconds } from "@/shared/lib";
import { ErrorState, Panel, Skeleton, type Tone } from "@/shared/ui";
import styles from "./StatsOverview.module.css";

function sum(counts: Record<string, number>, keys: string[]): number {
  return keys.reduce((total, key) => total + (counts[key] ?? 0), 0);
}

export function ApprovalMetrics({ stats }: { stats: ApprovalStats }) {
  return (
    <div className={styles.approvals}>
      <div className={styles.line}>
        <span>Решений человека за {stats.window_hours} ч</span>
        <span>{formatInt(stats.decided)}</span>
      </div>
      {stats.approval_rate !== null && (
        <>
          <div className={styles.meter} aria-hidden>
            <div className={styles.meterFill} style={{ width: `${stats.approval_rate * 100}%` }} />
          </div>
          <div className={styles.line}>
            <span>Одобрено</span>
            <span>
              {formatInt(stats.approved)} из {formatInt(stats.decided)},{" "}
              {formatPercent(stats.approval_rate)}
            </span>
          </div>
        </>
      )}
      {stats.median_decision_seconds !== null && (
        <div className={styles.line}>
          <span>Медиана времени решения</span>
          <span>{formatSeconds(stats.median_decision_seconds)}</span>
        </div>
      )}
      {approvalFatigue(stats) && (
        <p className={styles.fatigue} role="note">
          Похоже на усталость от одобрений: почти всё одобряется за секунды. Подтверждение перестаёт
          быть проверкой.
        </p>
      )}
    </div>
  );
}

export function StatsOverview() {
  const { data, isPending, isError, error, refetch } = useQuery(summaryQueries.summary());
  if (isPending)
    return (
      <Panel title="Счётчики">
        <Skeleton lines={5} />
      </Panel>
    );
  if (isError)
    return (
      <Panel title="Счётчики">
        <ErrorState error={error} onRetry={() => void refetch()} />
      </Panel>
    );

  const { intents, operations } = data.counters;
  const rows: { label: string; value: number; tone?: Tone }[] = [
    { label: "Ждут решения", value: intents.pending_approval ?? 0, tone: "approval" },
    { label: "Выполнено операций", value: sum(operations, ["executed"]), tone: "allow" },
    { label: "Запрещено шлюзом", value: sum(intents, ["denied"]), tone: "deny" },
    { label: "Отклонено человеком", value: sum(intents, ["rejected"]) },
    { label: "Откачено", value: sum(operations, ["rolled_back"]), tone: "rollback" },
    { label: "Исход неизвестен", value: sum(operations, ["unknown"]) },
  ];
  return (
    <Panel title="Счётчики">
      <dl className={styles.list}>
        {rows.map((row) => (
          <div
            key={row.label}
            className={cn(styles.row, row.value > 0 && row.tone && styles[row.tone])}
          >
            <dt>{row.label}</dt>
            <dd>{formatInt(row.value)}</dd>
          </div>
        ))}
      </dl>
      <h3 className={styles.section}>Подтверждения людьми</h3>
      <ApprovalMetrics stats={data.approvals} />
    </Panel>
  );
}
