import { useQuery } from "@tanstack/react-query";
import { memo, useState } from "react";
import { Link } from "react-router";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { effectKind, effectLabel, isEffect, mainReason, taintText } from "@/entities/decision";
import {
  ActionLine,
  BindingCode,
  closedReasonText,
  describeAction,
  intentQueries,
  intentStatusKind,
  intentStatusText,
  type Intent,
} from "@/entities/intent";
import { useResourceNames } from "@/entities/summary";
import { routes } from "@/shared/config";
import { cn, formatTime, useMountedAt, visibleLine } from "@/shared/lib";
import {
  DamagedNotice,
  EmptyState,
  ErrorState,
  Gate,
  LinkButton,
  Panel,
  Skeleton,
  TapeMark,
} from "@/shared/ui";
import styles from "./DecisionFeed.module.css";

const LIMIT = 25;

function Reason({ intent }: { intent: Intent }) {
  const { decision } = intent;
  const taint = taintText(decision.matched_rules);
  const reason = mainReason(decision, { connector: intent.action });
  return (
    <>
      {taint && (
        <span className={styles.taint}>
          <TapeMark />
          <span>{taint}</span>
        </span>
      )}
      {reason !== taint && <span className={styles.reason}>{reason}</span>}
    </>
  );
}

function Now({ intent }: { intent: Intent }) {
  // «Запрещено» уже стоит в соседней колонке.
  if (intent.status === "denied") return <span className={styles.muted}>Не исполнено</span>;
  return (
    <span className={styles.now}>
      <span className={styles[`now-${intentStatusKind(intent.status)}`]}>
        {intentStatusText(intent)}
      </span>
      {intent.status === "pending_approval" && <BindingCode code={intent.binding_code} />}
      {intent.closed_reason && intent.closed_reason !== "revoked_by_admin" && (
        <span className={styles.reason}>{closedReasonText(intent)}</span>
      )}
    </span>
  );
}

const Row = memo(function Row({
  intent,
  description,
  names,
  since,
}: {
  intent: Intent;
  description: string | undefined;
  names: ReadonlyMap<string, string>;
  since: number;
}) {
  const [fresh] = useState(() => Date.parse(intent.created_at) > since);
  const { effect } = intent.decision;
  const kind = isEffect(effect) ? effectKind(effect) : "unknown";
  return (
    <li>
      <Link to={routes.intent(intent.id)} className={styles.row} data-fresh={fresh} viewTransition>
        <time className={styles.time} dateTime={intent.created_at}>
          {formatTime(intent.created_at)}
        </time>
        <ActionLine
          action={describeAction(intent.action, intent.params, {
            names,
            preview: intent.preview,
            description,
          })}
        />
        <Gate kind={kind} fresh={fresh} />
        <span className={styles.decision}>
          <span className={cn(styles.verdict, styles[kind])}>
            {isEffect(effect) ? effectLabel(effect) : visibleLine(effect)}
          </span>
          <Reason intent={intent} />
        </span>
        <Now intent={intent} />
      </Link>
    </li>
  );
});

export function DecisionFeed() {
  const intents = useQuery(intentQueries.list({ limit: LIMIT }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const names = useResourceNames();
  const since = useMountedAt();

  return (
    <Panel title="Последние решения" flush>
      {intents.isPending ? (
        <Skeleton lines={6} />
      ) : !intents.data ? (
        <ErrorState
          title="Решения не загрузились"
          error={intents.error}
          onRetry={() => void intents.refetch()}
        />
      ) : intents.data.items.length === 0 && intents.data.damaged.length === 0 ? (
        <EmptyState
          title="Агент ещё ничего не просил"
          action={<LinkButton to={routes.agent}>Открыть сценарии</LinkButton>}
        >
          Начните со сценария «Команды, спрятанные в данных».
        </EmptyState>
      ) : (
        <>
          <DamagedNotice ids={intents.data.damaged} inset />
          {intents.data.items.length > 0 && (
            <>
              <div className={styles.head} aria-hidden="true">
                <span>Время</span>
                <span>Агент попросил</span>
                <span />
                <span>Шлюз решил</span>
                <span>Сейчас</span>
              </div>
              <ol className={styles.list} aria-label="Последние решения">
                {intents.data.items.map((intent) => (
                  <Row
                    key={intent.id}
                    intent={intent}
                    description={catalog.get(intent.action)?.description}
                    names={names}
                    since={since}
                  />
                ))}
              </ol>
            </>
          )}
        </>
      )}
    </Panel>
  );
}
