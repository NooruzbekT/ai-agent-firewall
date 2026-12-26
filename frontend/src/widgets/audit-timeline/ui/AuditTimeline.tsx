import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { auditQueries, type AuditFilter } from "@/entities/audit-event";
import { useResourceNames } from "@/entities/summary";
import { routes } from "@/shared/config";
import { useMountedAt } from "@/shared/lib";
import { Button, DamagedNotice, EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import { byDay } from "../model/days";
import styles from "./AuditTimeline.module.css";
import { EventRow } from "./EventRow";

interface Props {
  filter: AuditFilter;
  title?: ReactNode;
  actions?: ReactNode;
  onResetFilter?: () => void;
}

export function AuditTimeline({ filter, title, actions, onResetFilter }: Props) {
  const client = useQueryClient();
  const { pathname } = useLocation();
  const options = auditQueries.list(filter);
  const query = useInfiniteQuery({
    ...options,
    refetchOnWindowFocus: ({ state }) => (state.data?.pages.length ?? 0) <= 1,
  });
  const names = useResourceNames();
  const since = useMountedAt();
  const events = query.data?.pages.flatMap((page) => page.items) ?? [];
  const damaged = query.data?.pages.flatMap((page) => page.damaged) ?? [];
  const paused = (query.data?.pages.length ?? 0) > 1;

  function showNew() {
    client.setQueryData(options.queryKey, (old) =>
      old ? { pages: old.pages.slice(0, 1), pageParams: old.pageParams.slice(0, 1) } : old,
    );
    void query.refetch();
  }

  return (
    <Panel title={title} actions={actions} flush aria-label="Журнал">
      {query.isPending ? (
        <Skeleton lines={8} />
      ) : !query.data ? (
        <ErrorState
          title="Журнал не загрузился"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : events.length === 0 && damaged.length === 0 ? (
        onResetFilter ? (
          <EmptyState
            title="По этому фильтру записей нет"
            action={<Button onClick={onResetFilter}>Сбросить фильтр</Button>}
          />
        ) : (
          <EmptyState title="Записей ещё нет" />
        )
      ) : (
        <>
          <DamagedNotice ids={damaged} inset />
          {paused && (
            <div className={styles.paused} role="status">
              Пока открыты ранние записи, новые не добавляются.
              <Button size="small" onClick={showNew}>
                Показать новые записи
              </Button>
            </div>
          )}
          {byDay(events).map((day) => (
            <section key={day.title} aria-label={day.title}>
              <h3 className={styles.day}>{day.title}</h3>
              <ol className={styles.list}>
                {day.events.map((event) => (
                  <EventRow
                    key={event.id}
                    event={event}
                    names={names}
                    since={since}
                    linked={pathname !== routes.intent(event.intent_id ?? "")}
                  />
                ))}
              </ol>
            </section>
          ))}
          {query.hasNextPage && (
            <div className={styles.more}>
              <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
                Показать более ранние
              </Button>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}
