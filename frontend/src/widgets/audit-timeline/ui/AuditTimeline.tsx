import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  AuditEventBadge,
  auditQueries,
  type AuditEvent,
  type AuditFilter,
} from "@/entities/audit-event";
import { routes } from "@/shared/config";
import { formatDateTime, isFresh, shortId, useMountedAt, useNow } from "@/shared/lib";
import { Button, EmptyState, ErrorState, JsonView, Panel, Skeleton } from "@/shared/ui";
import styles from "./AuditTimeline.module.css";

function EventRow({ event, fresh }: { event: AuditEvent; fresh: boolean }) {
  return (
    <li className={styles.event} data-fresh={fresh}>
      <details>
        <summary className={styles.summary}>
          <span className={styles.seq}>{event.seq}</span>
          <time className={styles.time} dateTime={event.ts}>
            {formatDateTime(event.ts)}
          </time>
          <span>
            <AuditEventBadge event={event.event} />
          </span>
          <span className={styles.refs}>
            <span>{event.actor}</span>
            {event.intent_id && (
              <Link
                className={styles.ref}
                to={routes.intent(event.intent_id)}
                onClick={(e) => e.stopPropagation()}
                viewTransition
              >
                заявка {shortId(event.intent_id)}
              </Link>
            )}
            {event.operation_id && (
              <span className={styles.ref}>операция {shortId(event.operation_id)}</span>
            )}
          </span>
          <span className={styles.hash} title={event.hash}>
            {shortId(event.hash, 10)}
          </span>
        </summary>
        <div className={styles.details}>
          {Object.keys(event.data).length > 0 && <JsonView value={event.data} maxHeight={320} />}
          <div className={styles.chain}>
            <span>prev {event.prev_hash}</span>
            <span>hash {event.hash}</span>
            {event.request_id && <span>request {event.request_id}</span>}
          </div>
        </div>
      </details>
    </li>
  );
}

interface Props {
  filter: AuditFilter;
  title?: string;
  actions?: React.ReactNode;
}

export function AuditTimeline({ filter, title = "События", actions }: Props) {
  const query = useInfiniteQuery(auditQueries.list(filter));
  const now = useNow();
  const since = useMountedAt();
  const events = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <Panel title={title} actions={actions} flush>
      {query.isPending ? (
        <Skeleton lines={8} />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : events.length === 0 ? (
        <EmptyState title="Событий нет" />
      ) : (
        <>
          <ol className={styles.list} aria-label="Журнал">
            {events.map((event) => (
              <EventRow key={event.id} event={event} fresh={isFresh(event.ts, now, since)} />
            ))}
          </ol>
          {query.hasNextPage && (
            <div className={styles.more}>
              <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
                Показать ещё
              </Button>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}
