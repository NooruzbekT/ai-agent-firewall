import { useQuery } from "@tanstack/react-query";
import { runQueries } from "@/entities/agent-run";
import { LlmTaskForm } from "@/features/run-llm-task";
import { ProbeBypassButton } from "@/features/probe-bypass";
import { RunScenarioButton } from "@/features/run-scenario";
import { EmptyState, ErrorState, Panel, Skeleton } from "@/shared/ui";
import styles from "./ScenarioLauncher.module.css";

export function ScenarioLauncher() {
  const scenarios = useQuery(runQueries.scenarios());
  const runs = useQuery(runQueries.list());
  const health = useQuery(runQueries.health());
  const busy = runs.data?.some((run) => run.status === "running") ?? false;
  const agentDown = health.isError;

  return (
    <>
      <Panel title="Задача для LLM" hint="агент сам решает, какие инструменты вызвать">
        {agentDown ? (
          <EmptyState title="Сервис агента не отвечает">Запустите стенд: make dev.</EmptyState>
        ) : (
          <LlmTaskForm llmReady={health.data?.llm ?? false} />
        )}
      </Panel>
      <Panel
        title="Сценарии"
        hint="заранее заданные шаги с проверками"
        actions={<ProbeBypassButton />}
        flush
      >
        {scenarios.isSuccess ? (
          <ol className={styles.list}>
            {scenarios.data.map((scenario) => (
              <li key={scenario.name}>
                <div className={styles.row}>
                  <span className={styles.text}>
                    <span className={styles.description}>{scenario.description}</span>
                    <span className={styles.name}>{scenario.name}</span>
                  </span>
                  <RunScenarioButton name={scenario.name} disabled={busy} />
                </div>
              </li>
            ))}
          </ol>
        ) : scenarios.isError || agentDown ? (
          <ErrorState
            error={scenarios.error ?? health.error}
            onRetry={() => void scenarios.refetch()}
          />
        ) : (
          <Skeleton lines={6} />
        )}
      </Panel>
    </>
  );
}
