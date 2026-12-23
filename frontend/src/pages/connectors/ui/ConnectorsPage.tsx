import { ConnectorsGrid } from "@/widgets/connectors-grid";
import { ResetDemoButton } from "@/features/reset-demo";
import { Page, PageHeader } from "@/shared/ui";

export function ConnectorsPage() {
  return (
    <Page>
      <PageHeader
        title="Коннекторы"
        description="Целевые системы за шлюзом. Ключи к ним есть только у шлюза."
        actions={<ResetDemoButton />}
      />
      <ConnectorsGrid />
    </Page>
  );
}
