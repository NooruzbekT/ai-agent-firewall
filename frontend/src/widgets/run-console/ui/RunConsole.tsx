import { useQuery } from "@tanstack/react-query";
import { finalAnswer, runQueries, type Run } from "@/entities/agent-run";
import { ApiError } from "@/shared/api";
import { formatTime, useMountedAt } from "@/shared/lib";
import { Button, EmptyState, ErrorState, Markdown, Notice, Panel, Skeleton } from "@/shared/ui";
import { runRows } from "../model/rows";
import styles from "./RunConsole.module.css";
import { RunHeader } from "./RunHeader";
import { RunTrack } from "./RunTrack";

function RunView({ run, since }: { run: Run; since: number }) {
  const answer = finalAnswer(run);
  const rows = runRows(run, answer);
  return (
    <Panel flush aria-label="Запуск">
      <RunHeader run={run} />
      <RunTrack run={run} rows={rows} since={since} />
      {answer?.text && (
        <section className={styles.answer} aria-label="Ответ агента">
          <header>
            <h3>Ответ агента</h3>
            <span>Написала модель, шлюз этот текст не проверяет</span>
          </header>
          <Markdown text={answer.text} />
        </section>
      )}
    </Panel>
  );
}

export function RunConsole({ id }: { id: string }) {
  const query = useQuery(runQueries.detail(id));
  const since = useMountedAt();
  const retry = () => void query.refetch();

  if (query.data)
    return (
      <div className={styles.console}>
        {query.isError && (
          <Notice
            tone="error"
            title="Агент не отвечает"
            action={
              <Button size="small" onClick={retry}>
                Повторить
              </Button>
            }
          >
            Запуск показан на {formatTime(query.dataUpdatedAt)}.
          </Notice>
        )}
        <RunView run={query.data} since={since} />
      </div>
    );
  const missing = query.error instanceof ApiError && query.error.status === 404;
  return (
    <Panel flush aria-label="Запуск">
      {query.isPending ? (
        <Skeleton lines={8} />
      ) : missing ? (
        <EmptyState title="Запуск не найден">Агент хранит запуски до перезапуска.</EmptyState>
      ) : (
        <ErrorState title="Запуск не загрузился" error={query.error} onRetry={retry} />
      )}
    </Panel>
  );
}
