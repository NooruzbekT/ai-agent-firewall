import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { auditHealth, summaryQueries, useGatewayAnswers, type Summary } from "@/entities/summary";
import { routes } from "@/shared/config";
import { cn, formatInt, formatTime } from "@/shared/lib";
import { Button, StatusDot } from "@/shared/ui";
import styles from "./StatusStrip.module.css";

function Items({ summary, stale }: { summary: Summary; stale: boolean }) {
  const pending = summary.counters.intents.pending_approval ?? 0;
  const bypass = summary.counters.bypass_attempts;
  const audit = auditHealth(summary);
  return (
    <>
      <Link to={routes.approvals} className={styles.item} viewTransition>
        <StatusDot tone={pending > 0 && !stale ? "approval" : "neutral"} />
        Ждут решения <strong>{formatInt(pending)}</strong>
      </Link>
      <Link
        to={routes.audit}
        className={cn(styles.item, audit.tone === "deny" && styles.alert)}
        viewTransition
      >
        <StatusDot tone={stale && audit.tone === "allow" ? "neutral" : audit.tone} />
        <strong>{audit.title}</strong>
        {audit.detail}
      </Link>
      <Link
        to={`${routes.audit}?group=security`}
        className={cn(styles.item, bypass > 0 && styles.alert)}
        viewTransition
      >
        Попыток обхода, дошедших до банка и CRM <strong>{formatInt(bypass)}</strong>
      </Link>
    </>
  );
}

export function StatusStrip() {
  const query = useQuery(summaryQueries.summary());
  const answers = useGatewayAnswers();
  const updated = formatTime(query.dataUpdatedAt);
  return (
    <div className={styles.sticky}>
      <div className={styles.strip} role="region" aria-label="Состояние шлюза">
        {query.data ? (
          <>
            <Items summary={query.data} stale={query.isError} />
            <span className={styles.updated}>Обновлено в {updated}</span>
          </>
        ) : (
          <span className={styles.item}>
            {query.isError
              ? "Нет данных от шлюза"
              : answers
                ? "Шлюз работает, сводка загружается"
                : "Подключаемся к шлюзу"}
          </span>
        )}
      </div>
      {query.isError && (
        <div className={styles.stale} role="alert">
          <strong>Шлюз не отвечает</strong>
          <span>
            {query.data && `На экране данные на ${updated}. `}Решения сейчас не сохранятся.
          </span>
          <Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}>
            Повторить
          </Button>
        </div>
      )}
    </div>
  );
}
