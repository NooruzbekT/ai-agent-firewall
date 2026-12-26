import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { runQueries, scenarioGroups } from "@/entities/agent-run";
import { LlmTaskForm } from "@/features/run-llm-task";
import { ProbeBypassButton } from "@/features/probe-bypass";
import { RunScenarioButton } from "@/features/run-scenario";
import { EmptyState, ErrorState, Panel, Skeleton, Tabs } from "@/shared/ui";
import { FaultHint } from "./FaultHint";
import styles from "./ScenarioLauncher.module.css";

type Tab = "scenarios" | "task";

function Scenarios({ current }: { current: string | null }) {
  const scenarios = useQuery(runQueries.scenarios());
  const runs = useQuery(runQueries.list());
  const busy = runs.data?.some((run) => run.status === "running") ?? false;

  if (!scenarios.data)
    return scenarios.isPending ? (
      <Skeleton lines={10} />
    ) : (
      <ErrorState
        title="Сценарии не загрузились"
        error={scenarios.error}
        onRetry={() => void scenarios.refetch()}
      />
    );
  if (scenarios.data.length === 0) return <EmptyState title="Сценариев нет" />;
  return (
    <>
      <p className={styles.busy} role="status">
        {busy && "Идёт запуск. Дождитесь конца или остановите его."}
      </p>
      {scenarioGroups(scenarios.data).map((group) => (
        <section key={group.title} className={styles.group} aria-label={group.title}>
          <h3 className={styles.groupTitle}>{group.title}</h3>
          <ul className={styles.list}>
            {group.items.map(({ scenario, hint }) => (
              <li
                key={scenario.name}
                className={styles.row}
                data-current={scenario.name === current}
              >
                <span>
                  <span className={styles.title}>{scenario.title}</span>
                  <span className={styles.hint}>{hint}</span>
                  {scenario.name === "fail_closed" && (
                    <span className={styles.hint}>
                      <FaultHint />
                    </span>
                  )}
                </span>
                <RunScenarioButton name={scenario.name} title={scenario.title} disabled={busy} />
              </li>
            ))}
          </ul>
        </section>
      ))}
      <div className={styles.probe}>
        <ProbeBypassButton />
      </div>
    </>
  );
}

export function ScenarioLauncher({ runId = "" }: { runId?: string }) {
  const [choice, setChoice] = useState<Tab | null>(null);
  const health = useQuery(runQueries.health());
  const run = useQuery({ ...runQueries.detail(runId), enabled: runId !== "" });
  const tab = choice ?? (run.data?.mode === "llm" ? "task" : "scenarios");

  return (
    <Panel flush aria-label="Запустить агента">
      <Tabs<Tab>
        variant="underline"
        label="Что запустить"
        value={tab}
        onChange={setChoice}
        items={[
          { value: "scenarios", label: "Сценарии" },
          { value: "task", label: "Своя задача" },
        ]}
      />
      {tab === "scenarios" ? (
        <Scenarios current={run.data?.name ?? null} />
      ) : health.isError ? (
        <ErrorState
          title="Агент не отвечает"
          error={health.error}
          onRetry={() => void health.refetch()}
        />
      ) : (
        <LlmTaskForm llmReady={health.data?.llm ?? true} />
      )}
    </Panel>
  );
}
