import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { actionCatalog, connectorQueries, type ConnectorAction } from "@/entities/connector";
import { describeAction } from "@/entities/intent";
import {
  isOperationStatus,
  operationQueries,
  operationStatusKind,
  operationStatusLabel,
  type Operation,
} from "@/entities/operation";
import { useResourceNames } from "@/entities/summary";
import { ReconcileOperationButton } from "@/features/reconcile-operation";
import {
  canRollback,
  RollbackDialog,
  RollbackOperationButton,
} from "@/features/rollback-operation";
import { systemErrorText } from "@/shared/api";
import { routes } from "@/shared/config";
import { formatDateTime, formatTime } from "@/shared/lib";
import {
  Button,
  DamagedNotice,
  EmptyState,
  ErrorState,
  GateVerdict,
  Panel,
  Skeleton,
  Table,
  ToggleChip,
} from "@/shared/ui";
import { FILTERS, isActive } from "../model/filters";
import styles from "./OperationsTable.module.css";

interface RollbackProps {
  operation: Operation;
  action?: ConnectorAction;
  onOpen: (operation: Operation) => void;
}

function Rollback({ operation, action, onOpen }: RollbackProps) {
  const error = operation.compensation?.error;
  return (
    <div className={styles.rollback}>
      {operation.rolled_back_at && <span>в {formatTime(operation.rolled_back_at)}</span>}
      {operation.status === "rollback_failed" && error && (
        <span className={styles.error}>{systemErrorText(error) ?? <code>{error}</code>}</span>
      )}
      {operation.status === "executed" && action?.reversibility === "irreversible" && (
        <span>нельзя откатить</span>
      )}
      {canRollback(operation, action?.reversibility === "compensatable") && (
        <RollbackOperationButton operation={operation} size="small" onOpen={onOpen} />
      )}
      {operation.status === "unknown" && (
        <ReconcileOperationButton operation={operation} size="small" />
      )}
    </div>
  );
}

export function OperationsTable() {
  const [params, setParams] = useSearchParams();
  const statuses = params.getAll("status").filter(isOperationStatus);
  const query = useQuery(
    operationQueries.list({ ...(statuses.length ? { status: statuses } : {}), limit: 100 }),
  );
  const damaged = query.data?.damaged ?? [];
  const onlyDamaged = damaged.length > 0 && query.data?.items.length === 0;
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const names = useResourceNames();
  const [opened, setOpened] = useState<Operation | null>(null);

  function show(next: readonly string[]) {
    setParams(new URLSearchParams(next.map((s) => ["status", s])), { replace: true });
  }

  return (
    <div className={styles.layout}>
      <div className={styles.filters} role="group" aria-label="Какие операции показать">
        {FILTERS.map((option) => (
          <ToggleChip
            key={option.label}
            pressed={isActive(option, statuses)}
            onToggle={() => show(option.statuses)}
          >
            {option.label}
          </ToggleChip>
        ))}
      </div>
      <DamagedNotice ids={damaged} />
      {!onlyDamaged && (
        <Panel flush aria-label="Список операций">
          {query.isPending ? (
            <Skeleton lines={6} />
          ) : !query.data ? (
            <ErrorState
              title="Операции не загрузились"
              error={query.error}
              onRetry={() => void query.refetch()}
            />
          ) : query.data.items.length === 0 ? (
            statuses.length ? (
              <EmptyState
                title="Нет операций с таким статусом"
                action={<Button onClick={() => show([])}>Показать все</Button>}
              />
            ) : (
              <EmptyState title="Операций ещё не было">
                Здесь появится то, что шлюз исполнил в банке и CRM.
              </EmptyState>
            )
          ) : (
            <Table aria-label="Операции" className={styles.table}>
              <thead>
                <tr>
                  <th>Время</th>
                  <th>Действие</th>
                  <th>Статус</th>
                  <th>Откат</th>
                  <th>Заявка</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((operation) => {
                  const action = catalog.get(operation.action);
                  const { title, detail } = describeAction(operation.action, operation.params, {
                    names,
                    description: action?.description,
                  });
                  return (
                    <tr key={operation.id}>
                      <td className={styles.time}>
                        {formatDateTime(operation.executed_at ?? operation.updated_at)}
                      </td>
                      <td className={styles.action}>
                        <span className={styles.title}>{title}</span>
                        {detail && <div className={styles.detail}>{detail}</div>}
                      </td>
                      <td>
                        <GateVerdict kind={operationStatusKind(operation.status)}>
                          {operationStatusLabel(operation.status)}
                        </GateVerdict>
                      </td>
                      <td>
                        <Rollback operation={operation} action={action} onOpen={setOpened} />
                      </td>
                      <td>
                        <Link
                          className={styles.link}
                          to={routes.intent(operation.intent_id)}
                          aria-label={`Открыть заявку ${operation.binding_code}`}
                          title={operation.intent_id}
                          viewTransition
                        >
                          {operation.binding_code}
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}
        </Panel>
      )}
      {opened && <RollbackDialog operation={opened} onClose={() => setOpened(null)} />}
    </div>
  );
}
