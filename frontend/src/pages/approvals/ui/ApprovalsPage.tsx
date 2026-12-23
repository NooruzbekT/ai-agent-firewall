import { useQuery } from "@tanstack/react-query";
import { summaryQueries } from "@/entities/summary";
import { ApprovalQueue, WithdrawnIntents } from "@/widgets/approval-queue";
import { ApprovalMetrics } from "@/widgets/stats-overview";
import { Page, PageGrid, PageHeader, Panel, Skeleton, Stack } from "@/shared/ui";

export function ApprovalsPage() {
  const summary = useQuery(summaryQueries.summary());
  return (
    <Page>
      <PageHeader
        title="Подтверждения"
        description="Действия, которые политика не может решить сама. Те же заявки приходят оператору в Telegram."
      />
      <PageGrid columns="minmax(0, 1fr) 320px">
        <ApprovalQueue />
        <Stack>
          <Panel title="Решения людей">
            {summary.data ? (
              <ApprovalMetrics stats={summary.data.approvals} />
            ) : (
              <Skeleton lines={3} />
            )}
          </Panel>
          <WithdrawnIntents />
        </Stack>
      </PageGrid>
    </Page>
  );
}
