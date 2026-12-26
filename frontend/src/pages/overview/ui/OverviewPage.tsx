import { AccountsPanel } from "@/widgets/accounts-panel";
import { CustomersPanel } from "@/widgets/customers-panel";
import { DecisionFeed } from "@/widgets/decision-feed";
import { StatsOverview } from "@/widgets/stats-overview";
import { ResetDemoButton } from "@/features/reset-demo";
import { Page, PageHeader } from "@/shared/ui";
import styles from "./OverviewPage.module.css";

export function OverviewPage() {
  return (
    <Page>
      <PageHeader
        title="Обзор"
        description="Агент не ходит в банк и CRM сам: сначала каждое действие проверяет шлюз."
        actions={<ResetDemoButton />}
      />
      <div className={styles.grid}>
        <div className={styles.flow}>
          <StatsOverview />
        </div>
        <DecisionFeed />
        <div className={styles.systems}>
          <AccountsPanel />
          <CustomersPanel />
        </div>
      </div>
    </Page>
  );
}
