import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { EffectStamp, RuleChips } from "@/entities/decision";
import { BindingCode, intentQueries, IntentStatusBadge, ParamsLine } from "@/entities/intent";
import { routes } from "@/shared/config";
import { formatTime, isFresh, shortId, useMountedAt, useNow } from "@/shared/lib";
import { EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import styles from "./DecisionFeed.module.css";

const LIMIT = 25;

export function DecisionFeed() {
  const intents = useQuery(intentQueries.list({ limit: LIMIT }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const now = useNow();
  const since = useMountedAt();

  return (
    <Panel title="Решения шлюза" hint="каждое действие агента проходит здесь" flush>
      {intents.isPending ? (
        <Skeleton lines={6} />
      ) : intents.isError ? (
        <ErrorState error={intents.error} onRetry={() => void intents.refetch()} />
      ) : intents.data.items.length === 0 ? (
        <EmptyState title="Агент ещё ничего не просил">
          Запустите сценарий на странице «Агент».
        </EmptyState>
      ) : (
        <ol className={styles.list} aria-label="Последние решения">
          {intents.data.items.map((intent) => {
            const fresh = isFresh(intent.created_at, now, since);
            const description = catalog.get(intent.action)?.description;
            return (
              <li key={intent.id}>
                <Link
                  to={routes.intent(intent.id)}
                  className={styles.row}
                  data-fresh={fresh}
                  viewTransition
                >
                  <time className={styles.time} dateTime={intent.created_at}>
                    {formatTime(intent.created_at)}
                  </time>
                  <span>
                    <EffectStamp effect={intent.decision.effect} fresh={fresh} />
                  </span>
                  <span className={styles.main}>
                    <span className={styles.title}>
                      <span className={styles.action}>{description ?? intent.action}</span>
                      <span className={styles.who}>
                        {intent.agent_id}, сеанс {shortId(intent.session)}
                      </span>
                    </span>
                    <ParamsLine params={intent.params} />
                    {intent.decision.reasons[0] && (
                      <span className={styles.reason}>{intent.decision.reasons[0]}</span>
                    )}
                    <RuleChips rules={intent.decision.matched_rules} empty="Правило по умолчанию" />
                  </span>
                  <span className={styles.side}>
                    <IntentStatusBadge status={intent.status} />
                    {intent.status === "pending_approval" && (
                      <BindingCode code={intent.binding_code} />
                    )}
                  </span>
                </Link>
              </li>
            );
          })}
        </ol>
      )}
    </Panel>
  );
}
