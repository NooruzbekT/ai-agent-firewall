import { useQuery } from "@tanstack/react-query";
import { Navigate, useParams } from "react-router";
import { runQueries } from "@/entities/agent-run";
import { RunConsole } from "@/widgets/run-console";
import { RunHistory } from "@/widgets/run-history";
import { ScenarioLauncher } from "@/widgets/scenario-launcher";
import { routes } from "@/shared/config";
import { EmptyState, Page, PageGrid, PageHeader, Panel, Stack } from "@/shared/ui";

function LatestRun() {
  const runs = useQuery(runQueries.list());
  const latest = runs.data?.[0];
  if (latest) return <Navigate to={routes.run(latest.id)} replace />;
  return (
    <Panel title="Консоль запуска">
      <EmptyState title="Выберите сценарий или дайте агенту задачу">
        Здесь появятся шаги агента и решение шлюза по каждому вызову.
      </EmptyState>
    </Panel>
  );
}

export function AgentPage() {
  const { runId } = useParams();
  return (
    <Page>
      <PageHeader
        title="Агент"
        description="Запуски демо-агента: сценарии с проверками или свободная задача для LLM. Ключей банка и CRM у агента нет."
      />
      <PageGrid columns="420px minmax(0, 1fr)">
        <Stack>
          <ScenarioLauncher />
          <RunHistory />
        </Stack>
        {runId ? <RunConsole key={runId} id={runId} /> : <LatestRun />}
      </PageGrid>
    </Page>
  );
}
