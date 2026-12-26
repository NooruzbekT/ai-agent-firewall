import { useQuery } from "@tanstack/react-query";
import { summaryQueries } from "@/entities/summary";
import { ApprovalQueue, WithdrawnIntents } from "@/widgets/approval-queue";
import { ApprovalMetrics } from "@/widgets/stats-overview";
import { ErrorState, Page, PageHeader, Panel, Skeleton } from "@/shared/ui";
import styles from "./ApprovalsPage.module.css";

export function ApprovalsPage() {
  const { data, isPending, error, refetch } = useQuery(summaryQueries.summary());
  return (
    <Page>
      <PageHeader
        title="Подтверждения"
        description="Эти действия шлюз не исполнит без вас. Если подключён Telegram, те же заявки приходят и туда."
      />
      <div className={styles.grid}>
        <ApprovalQueue />
        <div className={styles.side}>
          <Panel title="Решения за сутки">
            {data ? (
              <ApprovalMetrics stats={data.approvals} />
            ) : isPending ? (
              <Skeleton lines={2} />
            ) : (
              <ErrorState
                title="Сводка не загрузилась"
                error={error}
                onRetry={() => void refetch()}
              />
            )}
          </Panel>
          <WithdrawnIntents />
        </div>
      </div>
    </Page>
  );
}
