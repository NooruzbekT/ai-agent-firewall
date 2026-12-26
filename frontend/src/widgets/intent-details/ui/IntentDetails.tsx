import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { isTainted, taintSourcesText } from "@/entities/decision";
import {
  ActionGist,
  AgentWords,
  BindingCode,
  describeAction,
  IntentFacts,
  intentQueries,
  IntentStatusVerdict,
  TechnicalDetails,
  type ActionDescription,
  type AdminIntent,
  type Intent,
} from "@/entities/intent";
import type { Operation } from "@/entities/operation";
import { useResourceNames } from "@/entities/summary";
import { ApproveDialog, TaintWarning } from "@/features/approve-intent";
import { ReconcileOperationButton } from "@/features/reconcile-operation";
import { RejectDialog } from "@/features/reject-intent";
import { canRevoke, RevokeDialog, RevokeIntentButton } from "@/features/revoke-intent";
import {
  canRollback,
  recordedFailure,
  RollbackDialog,
  RollbackOperationButton,
} from "@/features/rollback-operation";
import {
  Button,
  Countdown,
  ErrorState,
  JsonView,
  Mono,
  Notice,
  Panel,
  Skeleton,
  TapeMark,
} from "@/shared/ui";
import { Changes } from "./Changes";
import styles from "./IntentDetails.module.css";
import { Progress } from "./Progress";

// Открытый диалог хранится выше кнопок: они исчезают со сменой статуса, а он показывает итог.
type Opened =
  | { kind: "approve" | "reject" | "revoke"; intent: Intent }
  | { kind: "rollback"; operation: Operation };

interface ActionsProps {
  data: AdminIntent;
  onOpen: (opened: Opened) => void;
}

function Actions({ data: { intent, operation }, onOpen }: ActionsProps) {
  const tainted = isTainted(intent.decision.matched_rules);
  const approve = (
    <Button
      variant={tainted ? "secondary" : "allow"}
      onClick={() => onOpen({ kind: "approve", intent })}
    >
      Одобрить
    </Button>
  );
  const reject = (
    <Button
      variant={tainted ? "primary" : "secondary"}
      onClick={() => onOpen({ kind: "reject", intent })}
    >
      Отклонить
    </Button>
  );
  return (
    <div className={styles.actions}>
      {intent.status === "pending_approval" &&
        (tainted ? (
          <>
            {reject}
            {approve}
          </>
        ) : (
          <>
            {approve}
            {reject}
          </>
        ))}
      {operation && canRollback(operation, intent.preview.reversibility === "compensatable") && (
        <RollbackOperationButton
          operation={operation}
          onOpen={(opened) => onOpen({ kind: "rollback", operation: opened })}
        />
      )}
      {operation?.status === "unknown" && <ReconcileOperationButton operation={operation} />}
      {canRevoke(intent) && (
        <RevokeIntentButton
          intent={intent}
          onOpen={(opened) => onOpen({ kind: "revoke", intent: opened })}
        />
      )}
    </div>
  );
}

function Deadline({ intent }: { intent: Intent }) {
  if (!intent.expires_at) return null;
  if (intent.status === "pending_approval") {
    return (
      <p>
        Код <BindingCode code={intent.binding_code} />,{" "}
        <Countdown until={intent.expires_at} inline />
      </p>
    );
  }
  if (intent.status !== "approved") return null;
  return (
    <p>
      Разрешение действует, <Countdown until={intent.expires_at} inline />
    </p>
  );
}

function Taint({ intent, action }: { intent: Intent; action: ActionDescription }) {
  const rules = intent.decision.matched_rules;
  if (!isTainted(rules)) return null;
  if (intent.status === "pending_approval") return <TaintWarning intent={intent} action={action} />;
  return (
    <p className={styles.taint}>
      <TapeMark /> Перед заявкой агент читал чужой текст: {taintSourcesText(rules)}
    </p>
  );
}

function technicalExtra({ operation }: AdminIntent) {
  if (!operation) return [];
  const { compensation } = operation;
  return [
    { label: "ID операции", value: <Mono>{operation.id}</Mono> },
    {
      label: "Ответ системы",
      value: <JsonView value={operation.result} maxHeight={240} />,
      hidden: !operation.result,
    },
    {
      label: "Откат",
      value: <JsonView value={compensation} maxHeight={240} />,
      hidden: !compensation,
    },
  ];
}

function Content({ data }: { data: AdminIntent }) {
  const { intent, operation } = data;
  const connectors = useQuery(connectorQueries.list());
  const names = useResourceNames();
  const [opened, setOpened] = useState<Opened | null>(null);
  const action = describeAction(intent.action, intent.params, {
    names,
    preview: intent.preview,
    status: intent.status,
    description: actionCatalog(connectors.data).get(intent.action)?.description,
  });
  const onClose = () => setOpened(null);
  const failure =
    operation?.status === "rollback_failed"
      ? recordedFailure(operation.compensation?.error, operation.action)
      : null;

  return (
    <div className={styles.layout}>
      <section className={styles.hero} aria-label="Суть заявки">
        <div className={styles.head}>
          <ActionGist action={action} />
          <div className={styles.status}>
            <IntentStatusVerdict intent={intent} size="large" />
            <Deadline intent={intent} />
            <Actions data={data} onOpen={setOpened} />
          </div>
        </div>
        <Progress data={data} />
      </section>

      {failure && (
        <Notice tone="error" title={failure.title}>
          {failure.text}
        </Notice>
      )}
      <Taint intent={intent} action={action} />

      <div className={styles.columns}>
        <Changes data={data} names={names} />
        <Panel title="Сведения">
          <div className={styles.facts}>
            <IntentFacts intent={intent} action={action} />
            {intent.cancel_reason && (
              <p>
                Агент отозвал заявку: <AgentWords text={intent.cancel_reason} />
              </p>
            )}
            <TechnicalDetails intent={intent} extra={technicalExtra(data)} />
          </div>
        </Panel>
      </div>

      {opened?.kind === "approve" && (
        <ApproveDialog
          intent={opened.intent}
          current={intent}
          action={action}
          names={names}
          onReject={() => setOpened({ kind: "reject", intent })}
          onClose={onClose}
        />
      )}
      {opened?.kind === "reject" && (
        <RejectDialog intent={opened.intent} current={intent} action={action} onClose={onClose} />
      )}
      {opened?.kind === "revoke" && (
        <RevokeDialog intent={opened.intent} current={intent} action={action} onClose={onClose} />
      )}
      {opened?.kind === "rollback" && (
        <RollbackDialog operation={opened.operation} onClose={onClose} />
      )}
    </div>
  );
}

export function IntentDetails({ id }: { id: string }) {
  const query = useQuery(intentQueries.detail(id));
  if (query.data) return <Content data={query.data} />;
  return (
    <Panel>
      {query.isPending ? (
        <Skeleton lines={8} />
      ) : (
        <ErrorState
          title="Заявка не загрузилась"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      )}
    </Panel>
  );
}
