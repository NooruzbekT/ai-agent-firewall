import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";
import { ActionTitle, actionCatalog, connectorQueries } from "@/entities/connector";
import { ParamsLine } from "@/entities/intent";
import {
  isOperationStatus,
  OPERATION_STATUSES,
  operationQueries,
  OperationStatusBadge,
  operationStatusLabel,
} from "@/entities/operation";
import { ReconcileOperationButton } from "@/features/reconcile-operation";
import { canRollback, RollbackOperationButton } from "@/features/rollback-operation";
import { routes } from "@/shared/config";
import { formatDateTime, isFresh, shortId, useMountedAt, useNow } from "@/shared/lib";
import { EmptyState, ErrorState, Panel, Skeleton, Table, ToggleChip } from "@/shared/ui";
import styles from "./OperationsTable.module.css";

export function OperationsTable() {
  const [params, setParams] = useSearchParams();
  const statuses = params.getAll("status").filter(isOperationStatus);
  const query = useQuery(
    operationQueries.list({ ...(statuses.length ? { status: statuses } : {}), limit: 100 }),
  );
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const now = useNow();
  const since = useMountedAt();

  function toggle(status: (typeof OPERATION_STATUSES)[number]) {
    const next = statuses.includes(status)
      ? statuses.filter((s) => s !== status)
      : [...statuses, status];
    const out = new URLSearchParams();
    next.forEach((s) => out.append("status", s));
    setParams(out, { replace: true });
  }

  return (
    <Panel
      flush
      title="Операции"
      actions={
        <div className={styles.filters} role="group" aria-label="Статус">
          {OPERATION_STATUSES.map((status) => (
            <ToggleChip
              key={status}
              pressed={statuses.includes(status)}
              onToggle={() => toggle(status)}
            >
              {operationStatusLabel(status)}
            </ToggleChip>
          ))}
        </div>
      }
    >
      {query.isPending ? (
        <Skeleton lines={6} />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <EmptyState
          title={statuses.length ? "Нет операций с таким статусом" : "Операций ещё не было"}
        />
      ) : (
        <Table aria-label="Операции">
          <thead>
            <tr>
              <th>Выполнена</th>
              <th>Действие</th>
              <th>Параметры</th>
              <th>Статус</th>
              <th>Заявка</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {query.data.items.map((op) => {
              const compensatable = catalog.get(op.action)?.reversibility === "compensatable";
              return (
                <tr key={op.id} data-fresh={isFresh(op.executed_at, now, since)}>
                  <td className={styles.time}>{formatDateTime(op.executed_at)}</td>
                  <td>
                    <ActionTitle action={op.action} catalog={catalog} />
                  </td>
                  <td>
                    <ParamsLine params={op.params} />
                  </td>
                  <td>
                    <OperationStatusBadge status={op.status} />
                    {op.compensation?.error && (
                      <div className={styles.compensationError}>{op.compensation.error}</div>
                    )}
                    {op.rolled_back_at && (
                      <div className={styles.compensation}>{formatDateTime(op.rolled_back_at)}</div>
                    )}
                  </td>
                  <td>
                    <Link className={styles.link} to={routes.intent(op.intent_id)} viewTransition>
                      {shortId(op.intent_id)}
                    </Link>
                  </td>
                  <td>
                    <div className={styles.actions}>
                      {canRollback(op, compensatable) && (
                        <RollbackOperationButton operation={op} size="small" />
                      )}
                      {op.status === "unknown" && (
                        <ReconcileOperationButton operation={op} size="small" />
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}
