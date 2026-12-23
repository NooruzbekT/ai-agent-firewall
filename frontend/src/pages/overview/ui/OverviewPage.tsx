import { AccountsPanel } from "@/widgets/accounts-panel";
import { CustomersPanel } from "@/widgets/customers-panel";
import { DecisionFeed } from "@/widgets/decision-feed";
import { StatsOverview } from "@/widgets/stats-overview";
import { ResetDemoButton } from "@/features/reset-demo";
import { Page, PageGrid, PageHeader, Stack } from "@/shared/ui";

export function OverviewPage() {
  return (
    <Page>
      <PageHeader
        title="Обзор"
        description="Агент не ходит в банк и CRM сам: каждое действие сначала получает решение шлюза."
        actions={<ResetDemoButton />}
      />
      <Stack>
        <PageGrid columns="minmax(0, 1fr) 360px">
          <DecisionFeed />
          <StatsOverview />
        </PageGrid>
        <PageGrid columns="minmax(0, 1fr) minmax(0, 1.35fr)">
          <AccountsPanel />
          <CustomersPanel />
        </PageGrid>
      </Stack>
    </Page>
  );
}
