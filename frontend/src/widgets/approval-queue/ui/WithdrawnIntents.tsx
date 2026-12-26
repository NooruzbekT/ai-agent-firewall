import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { describeAction, intentQueries } from "@/entities/intent";
import { useResourceNames } from "@/entities/summary";
import { routes } from "@/shared/config";
import { formatHourMinute, visibleLine } from "@/shared/lib";
import { DamagedNotice, ErrorState, Panel, Skeleton, Stack } from "@/shared/ui";
import styles from "./WithdrawnIntents.module.css";

export function WithdrawnIntents() {
  const query = useQuery(intentQueries.list({ status: ["cancelled"], limit: 5 }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const names = useResourceNames();
  return (
    <Panel title="Агент отозвал сам">
      {query.isPending ? (
        <Skeleton lines={3} />
      ) : !query.data ? (
        <ErrorState
          title="Отозванные заявки не загрузились"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : query.data.items.length === 0 && query.data.damaged.length === 0 ? (
        <p className={styles.note}>Агент ещё ничего не отзывал.</p>
      ) : (
        <Stack>
          <DamagedNotice ids={query.data.damaged} />
          <ul className={styles.list}>
            {query.data.items.map((intent) => (
              <li key={intent.id} className={styles.item}>
                <Link className={styles.action} to={routes.intent(intent.id)} viewTransition>
                  {
                    describeAction(intent.action, intent.params, {
                      names,
                      preview: intent.preview,
                      description: catalog.get(intent.action)?.description,
                    }).title
                  }
                </Link>
                <p>
                  {intent.cancel_reason ? `«${visibleLine(intent.cancel_reason)}»` : "Без причины"}
                </p>
                <p className={styles.note}>
                  {formatHourMinute(intent.updated_at)}, код {intent.binding_code}
                  {intent.cancel_reason && ", со слов агента"}
                </p>
              </li>
            ))}
          </ul>
        </Stack>
      )}
    </Panel>
  );
}
