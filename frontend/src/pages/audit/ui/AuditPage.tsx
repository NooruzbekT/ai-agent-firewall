import { AuditTimeline } from "@/widgets/audit-timeline";
import { AuditFilterBar, useAuditFilter } from "@/features/filter-audit";
import { VerifyAuditChainButton } from "@/features/verify-audit-chain";
import { Page, PageHeader, Stack } from "@/shared/ui";

export function AuditPage() {
  const { query } = useAuditFilter();
  return (
    <Page>
      <PageHeader
        title="Журнал"
        description="Каждая запись связана с предыдущей HMAC-хешем: правка или удаление записи ломает цепочку."
        actions={<VerifyAuditChainButton />}
      />
      <Stack>
        <AuditFilterBar />
        <AuditTimeline filter={query} />
      </Stack>
    </Page>
  );
}
