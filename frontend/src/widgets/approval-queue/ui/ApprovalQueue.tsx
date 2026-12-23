import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { actionCatalog, connectorQueries, type ActionCatalog } from "@/entities/connector";
import { RuleChips } from "@/entities/decision";
import {
  BindingCode,
  EffectsDiff,
  intentQueries,
  ParamsLine,
  RiskBadge,
  type Intent,
} from "@/entities/intent";
import { ApproveIntentButton } from "@/features/approve-intent";
import { RejectIntentButton } from "@/features/reject-intent";
import { routes } from "@/shared/config";
import { formatDuration, isFresh, secondsLeft, shortId, useMountedAt, useNow } from "@/shared/lib";
import { EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import styles from "./ApprovalQueue.module.css";

const SOON_SECONDS = 60;
const LEAVE_MS = 260;
const EMPTY: Intent[] = [];

interface Ghost {
  intent: Intent;
  index: number;
}

/**
 * Заявка, пропавшая из очереди (решение, истечение, отзыв агентом), дорисовывается на прежнем
 * месте, пока идёт анимация ухода.
 */
function useGhosts(items: readonly Intent[]) {
  const [previous, setPrevious] = useState(items);
  const [ghosts, setGhosts] = useState<ReadonlyMap<string, Ghost>>(new Map());
  if (previous !== items) {
    const ids = new Set(items.map((i) => i.id));
    const gone = previous.flatMap((intent, index) =>
      ids.has(intent.id) ? [] : [{ intent, index }],
    );
    setPrevious(items);
    if (gone.length > 0) {
      setGhosts((prev) => new Map([...prev, ...gone.map((g) => [g.intent.id, g] as const)]));
    }
  }
  useEffect(() => {
    if (ghosts.size === 0) return;
    const timer = window.setTimeout(() => setGhosts(new Map()), LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [ghosts]);
  const rendered = useMemo(() => {
    const list = items.filter((i) => !ghosts.has(i.id));
    for (const ghost of [...ghosts.values()].sort((a, b) => a.index - b.index)) {
      list.splice(Math.min(ghost.index, list.length), 0, ghost.intent);
    }
    return list;
  }, [items, ghosts]);
  return { rendered, leaving: ghosts };
}

function QueueItem({
  intent,
  catalog,
  now,
  fresh,
}: {
  intent: Intent;
  catalog: ActionCatalog;
  now: number;
  fresh: boolean;
}) {
  const left = secondsLeft(intent.expires_at, now);
  const description = catalog.get(intent.action)?.description;
  return (
    <article
      className={styles.item}
      data-fresh={fresh}
      aria-label={`Заявка ${intent.binding_code}`}
    >
      <div className={styles.body}>
        <div className={styles.head}>
          <span className={styles.action}>{description ?? intent.action}</span>
          {description && <span className={styles.name}>{intent.action}</span>}
          <RiskBadge risk={intent.risk} />
        </div>
        <ParamsLine params={intent.params} />
        {intent.reason && (
          <blockquote className={styles.why}>
            <span className={styles.whyLabel}>Агент объясняет</span>
            {intent.reason}
          </blockquote>
        )}
        <ul className={styles.reasons}>
          {intent.decision.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
        <RuleChips rules={intent.decision.matched_rules} />
        <EffectsDiff diff={intent.preview.effects.diff} />
      </div>
      <div className={styles.aside}>
        <div className={styles.code}>
          <span className={styles.codeLabel}>Код связки</span>
          <BindingCode code={intent.binding_code} size="large" />
        </div>
        <div className={styles.meta}>
          <span>
            {intent.agent_id}, сеанс {shortId(intent.session)}
          </span>
          {left !== null && (
            <span className={styles.expires} data-soon={left < SOON_SECONDS}>
              {left > 0 ? `Истекает через ${formatDuration(left * 1000)}` : "Срок истёк"}
            </span>
          )}
          <Link className={styles.more} to={routes.intent(intent.id)} viewTransition>
            Подробнее о заявке
          </Link>
        </div>
        <div className={styles.buttons}>
          <ApproveIntentButton intent={intent} />
          <RejectIntentButton intent={intent} />
        </div>
      </div>
    </article>
  );
}

export function ApprovalQueue() {
  const query = useQuery(intentQueries.list({ status: ["pending_approval"], limit: 50 }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const now = useNow();
  const since = useMountedAt();
  const { rendered, leaving } = useGhosts(query.data?.items ?? EMPTY);

  if (query.isPending)
    return (
      <Panel>
        <Skeleton lines={6} />
      </Panel>
    );
  if (query.isError)
    return (
      <Panel>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Panel>
    );
  if (rendered.length === 0) {
    return (
      <Panel>
        <EmptyState title="Очередь пуста">
          Заявки появятся, когда агент попросит действие, требующее человека.
        </EmptyState>
      </Panel>
    );
  }
  return (
    <ul className={styles.list} aria-label="Ждут решения">
      {rendered.map((intent) => (
        <li key={intent.id} className={styles.slot} data-leaving={leaving.has(intent.id)}>
          <div className={styles.clip}>
            <QueueItem
              intent={intent}
              catalog={catalog}
              now={now}
              fresh={isFresh(intent.created_at, now, since)}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
