import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { summaryQueries } from "@/entities/summary";
import { routes } from "@/shared/config";
import { cn, formatInt } from "@/shared/lib";
import { StatusDot } from "@/shared/ui";
import styles from "./StatusStrip.module.css";

export function StatusStrip() {
  const { data, isError } = useQuery(summaryQueries.summary());
  if (!data || isError) {
    return (
      <div className={styles.strip} role="status">
        <span className={styles.item}>
          <StatusDot tone={isError ? "deny" : "neutral"} pulse={!isError} />
          {isError ? "Шлюз не отвечает" : "Подключение к шлюзу"}
        </span>
      </div>
    );
  }
  const pending = data.counters.intents.pending_approval ?? 0;
  const bypass = data.counters.bypass_attempts;
  return (
    <div className={styles.strip} role="status" aria-label="Состояние шлюза">
      <Link
        to={routes.audit}
        className={cn(styles.item, !data.audit_valid && styles.alert)}
        title="Цепочка хешей журнала проверяется при каждом опросе сводки"
        viewTransition
      >
        <StatusDot tone={data.audit_valid ? "allow" : "deny"} pulse={!data.audit_valid} />
        <span className={styles.value}>
          {data.audit_valid ? "Журнал цел" : "Цепочка журнала нарушена"}
        </span>
        <span>записей проверено: {formatInt(data.audit_checked)}</span>
      </Link>
      <Link
        to={routes.approvals}
        className={cn(styles.item, pending > 0 && styles.attention)}
        viewTransition
      >
        <StatusDot tone={pending > 0 ? "approval" : "neutral"} pulse={pending > 0} />
        Ждут решения: <span className={styles.value}>{pending}</span>
      </Link>
      <Link
        to={`${routes.audit}?group=security`}
        className={cn(styles.item, bypass > 0 && styles.alert)}
        viewTransition
      >
        <StatusDot tone={bypass > 0 ? "deny" : "neutral"} />
        Попыток обхода: <span className={styles.value}>{bypass}</span>
      </Link>
      <span className={styles.spacer} />
      <span className={styles.item}>
        Запросов агента:{" "}
        <span className={styles.value}>{formatInt(data.counters.agent_requests)}</span>
      </span>
    </div>
  );
}
