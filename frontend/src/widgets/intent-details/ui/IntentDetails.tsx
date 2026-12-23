import { useQuery } from "@tanstack/react-query";
import {
  actionCatalog,
  connectorQueries,
  reversibilityLabel,
  simulationLabel,
} from "@/entities/connector";
import { EffectStamp, RuleChips } from "@/entities/decision";
import {
  BindingCode,
  EffectsDiff,
  intentQueries,
  IntentStatusBadge,
  RiskBadge,
  type AdminIntent,
} from "@/entities/intent";
import { OperationStatusBadge, type Operation } from "@/entities/operation";
import { ApproveIntentButton } from "@/features/approve-intent";
import { ReconcileOperationButton } from "@/features/reconcile-operation";
import { RejectIntentButton } from "@/features/reject-intent";
import { canRevoke, RevokeIntentButton } from "@/features/revoke-intent";
import { canRollback, RollbackOperationButton } from "@/features/rollback-operation";
import { formatDateTime, shortId } from "@/shared/lib";
import {
  Badge,
  EmptyState,
  ErrorState,
  JsonView,
  KeyValue,
  Mono,
  Panel,
  Skeleton,
} from "@/shared/ui";
import styles from "./IntentDetails.module.css";

function OperationPanel({
  operation,
  compensatable,
}: {
  operation: Operation;
  compensatable: boolean;
}) {
  const compensation = operation.compensation;
  return (
    <Panel
      title="Операция"
      actions={
        <>
          {canRollback(operation, compensatable) && (
            <RollbackOperationButton operation={operation} size="small" />
          )}
          {operation.status === "unknown" && (
            <ReconcileOperationButton operation={operation} size="small" />
          )}
        </>
      }
    >
      <KeyValue
        items={[
          { label: "Статус", value: <OperationStatusBadge status={operation.status} /> },
          { label: "Выполнена", value: formatDateTime(operation.executed_at) },
          {
            label: "Откачена",
            value: formatDateTime(operation.rolled_back_at),
            hidden: !operation.rolled_back_at,
          },
          { label: "ID", value: <Mono>{operation.id}</Mono> },
        ]}
      />
      {operation.result && (
        <>
          <h3 className={styles.subhead}>Ответ целевой системы</h3>
          <JsonView value={operation.result} maxHeight={260} />
        </>
      )}
      {compensation && (
        <>
          <h3 className={styles.subhead}>
            Компенсация{" "}
            <Badge tone={compensation.succeeded ? "rollback" : "deny"}>
              {compensation.succeeded ? "выполнена" : "не удалась"}
            </Badge>
          </h3>
          {compensation.error && <p className={styles.error}>{compensation.error}</p>}
          <JsonView
            value={{ before: compensation.before, after: compensation.after }}
            maxHeight={260}
          />
        </>
      )}
    </Panel>
  );
}

function Actions({ data, compensatable }: { data: AdminIntent; compensatable: boolean }) {
  const { intent, operation } = data;
  return (
    <div className={styles.actions}>
      {intent.status === "pending_approval" && (
        <>
          <ApproveIntentButton intent={intent} />
          <RejectIntentButton intent={intent} />
        </>
      )}
      {canRevoke(intent) && <RevokeIntentButton intent={intent} />}
      {operation && canRollback(operation, compensatable) && (
        <RollbackOperationButton operation={operation} />
      )}
      {operation?.status === "unknown" && <ReconcileOperationButton operation={operation} />}
    </div>
  );
}

export function IntentDetails({ id }: { id: string }) {
  const query = useQuery(intentQueries.detail(id));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);

  if (query.isPending)
    return (
      <Panel>
        <Skeleton lines={8} />
      </Panel>
    );
  if (query.isError)
    return (
      <Panel>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Panel>
    );

  const { intent, operation } = query.data;
  const { decision, preview } = intent;
  const description = catalog.get(intent.action)?.description;
  const compensatable = preview.reversibility === "compensatable";

  return (
    <div className={styles.layout}>
      <section className={styles.hero} aria-label="Заявка">
        <div className={styles.heroMain}>
          <div className={styles.heroTitle}>
            <h2>{description ?? intent.action}</h2>
            <Mono muted>{intent.action}</Mono>
          </div>
          <div className={styles.heroTitle}>
            <IntentStatusBadge status={intent.status} />
            <RiskBadge risk={intent.risk} />
            <span>
              {intent.agent_id}, сеанс <Mono>{shortId(intent.session, 12)}</Mono>
            </span>
          </div>
          <Actions data={query.data} compensatable={compensatable} />
        </div>
        <div className={styles.heroSide}>
          <EffectStamp effect={decision.effect} size="large" />
          <BindingCode code={intent.binding_code} size="large" />
        </div>
      </section>

      <div className={styles.columns}>
        <div className={styles.stack}>
          <Panel title="Решение шлюза">
            {decision.reasons.length > 0 && (
              <ul className={styles.reasons}>
                {decision.reasons.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            )}
            <RuleChips
              rules={decision.matched_rules}
              empty="Ни одно правило не совпало: применён эффект по умолчанию"
            />
          </Panel>
          <Panel title="Предпросмотр" hint="что изменится в целевой системе">
            <div className={styles.previewHead}>
              <Badge>{simulationLabel(preview.simulation)}</Badge>
              <Badge tone={compensatable ? "rollback" : "deny"}>
                {reversibilityLabel(preview.reversibility)}
              </Badge>
              <Badge tone={preview.would_succeed ? "allow" : "deny"}>
                {preview.would_succeed ? "Выполнится" : "Целевая система откажет"}
              </Badge>
            </div>
            <EffectsDiff diff={preview.effects.diff} />
            {preview.error && <p className={styles.error}>{preview.error}</p>}
          </Panel>
          <Panel title="Параметры">
            <JsonView value={intent.params} maxHeight={240} />
          </Panel>
        </div>
        <div className={styles.stack}>
          <Panel title="Сведения">
            <KeyValue
              items={[
                { label: "Создана", value: formatDateTime(intent.created_at) },
                {
                  label: "Истекает",
                  value: formatDateTime(intent.expires_at),
                  hidden: !intent.expires_at,
                },
                { label: "Решил", value: intent.decided_by ?? "—", hidden: !intent.decided_by },
                {
                  label: "Решение принято",
                  value: formatDateTime(intent.decided_at),
                  hidden: !intent.decided_at,
                },
                { label: "Причина от агента", value: intent.reason ?? "—" },
                {
                  label: "Отозвана агентом",
                  value: <span className={styles.cancel}>{intent.cancel_reason}</span>,
                  hidden: !intent.cancel_reason,
                },
                { label: "Сеанс", value: <Mono>{intent.session}</Mono> },
                { label: "ID", value: <Mono>{intent.id}</Mono> },
              ]}
            />
          </Panel>
          {operation ? (
            <OperationPanel operation={operation} compensatable={compensatable} />
          ) : (
            <Panel title="Операция">
              <EmptyState title="Операции нет">Агент ещё не выполнял это действие.</EmptyState>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}
