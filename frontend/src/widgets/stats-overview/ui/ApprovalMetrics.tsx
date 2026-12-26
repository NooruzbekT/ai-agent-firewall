import { approvalFatigue, type ApprovalStats } from "@/entities/summary";
import { formatInt, formatSeconds, plural } from "@/shared/lib";
import styles from "./ApprovalMetrics.module.css";

export function ApprovalMetrics({ stats, period }: { stats: ApprovalStats; period?: string }) {
  if (stats.decided === 0)
    return <p className={styles.note}>Люди ещё ничего не решали{period && ` ${period}`}.</p>;
  return (
    <div className={styles.metrics}>
      <p>
        <strong className={styles.number}>
          {formatInt(stats.approved)} из {formatInt(stats.decided)}
        </strong>{" "}
        {plural(stats.decided, "заявки", "заявок", "заявок")} одобрили люди{period && ` ${period}`}
      </p>
      {stats.median_decision_seconds !== null && (
        <p className={styles.note}>
          Обычно решают за {formatSeconds(stats.median_decision_seconds)}
        </p>
      )}
      {approvalFatigue(stats) && (
        <p className={styles.fatigue} role="note">
          Почти всё одобряют за секунды. Похоже, заявки не читают.
        </p>
      )}
    </div>
  );
}
