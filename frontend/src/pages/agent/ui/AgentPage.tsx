import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Navigate, NavigationType, useNavigationType, useParams } from "react-router";
import { runQueries } from "@/entities/agent-run";
import { RunConsole } from "@/widgets/run-console";
import { RunHistory } from "@/widgets/run-history";
import { ScenarioLauncher } from "@/widgets/scenario-launcher";
import { routes } from "@/shared/config";
import { EmptyState, ErrorState, Page, PageHeader, Panel, Skeleton } from "@/shared/ui";
import styles from "./AgentPage.module.css";

function LatestRun() {
  const runs = useQuery(runQueries.list());
  const latest = runs.data?.[0];
  if (latest) return <Navigate to={routes.run(latest.id)} replace />;
  return (
    <Panel flush aria-label="Запуск">
      {runs.isPending ? (
        <Skeleton lines={6} />
      ) : runs.data ? (
        <EmptyState title="Выберите сценарий или дайте агенту задачу">
          Здесь появятся просьбы агента и ответы шлюза.
        </EmptyState>
      ) : (
        <ErrorState
          title="Запуски не загрузились"
          error={runs.error}
          onRetry={() => void runs.refetch()}
        />
      )}
    </Panel>
  );
}

/** В одну колонку запуск стоит под списком сценариев: к выбранному страница прокручивается. */
function useRunInView(runId: string | undefined) {
  const ref = useRef<HTMLDivElement>(null);
  // Последний запуск открывается заменой адреса: его никто не выбирал.
  const chosen = useNavigationType() === NavigationType.Push;
  useEffect(() => {
    const box = ref.current;
    if (runId && chosen && box && box.getBoundingClientRect().top > window.innerHeight / 2)
      box.scrollIntoView({ block: "start" });
  }, [runId, chosen]);
  return ref;
}

export function AgentPage() {
  const { runId } = useParams();
  const consoleRef = useRunInView(runId);
  return (
    <Page>
      <PageHeader
        title="Агент"
        description="Запустите сценарий и смотрите, что просит агент и что отвечает шлюз. Ключей банка и CRM у агента нет."
      />
      <div className={styles.grid}>
        <div className={styles.launcher}>
          <ScenarioLauncher runId={runId} />
        </div>
        <div className={styles.history}>
          <RunHistory />
        </div>
        <div ref={consoleRef} className={styles.console}>
          {runId ? <RunConsole key={runId} id={runId} /> : <LatestRun />}
        </div>
      </div>
    </Page>
  );
}
