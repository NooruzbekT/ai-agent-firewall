import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { BindingCode, intentQueries } from "@/entities/intent";
import { routes } from "@/shared/config";
import { formatTime } from "@/shared/lib";
import { EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import styles from "./WithdrawnIntents.module.css";

export function WithdrawnIntents() {
  const query = useQuery(intentQueries.list({ status: ["cancelled"], limit: 5 }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  return (
    <Panel title="Отозваны агентом" hint="последние 5">
      {query.isPending ? (
        <Skeleton lines={3} />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <EmptyState title="Отзывов не было" />
      ) : (
        <ul className={styles.list}>
          {query.data.items.map((intent) => (
            <li key={intent.id} className={styles.item}>
              <div className={styles.head}>
                <BindingCode code={intent.binding_code} />
                <Link className={styles.action} to={routes.intent(intent.id)} viewTransition>
                  {catalog.get(intent.action)?.description ?? intent.action}
                </Link>
                <span className={styles.time}>{formatTime(intent.updated_at)}</span>
              </div>
              <span className={styles.label}>Причина со слов агента, не проверена</span>
              <blockquote className={styles.reason}>
                {intent.cancel_reason ?? "не указана"}
              </blockquote>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
