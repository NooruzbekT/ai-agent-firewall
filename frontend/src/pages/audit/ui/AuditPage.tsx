import { AuditTimeline } from "@/widgets/audit-timeline";
import { AuditFilterBar, useAuditFilter } from "@/features/filter-audit";
import { AuditCheck, AuditProblem, useAuditCheck } from "@/features/verify-audit-chain";
import { Page, PageHeader, Stack } from "@/shared/ui";

export function AuditPage() {
  const { query, update } = useAuditFilter();
  const check = useAuditCheck();
  const filtered = Object.keys(query).length > 0;
  return (
    <Page>
      <PageHeader
        title="Журнал"
        description="Каждая запись скреплена с предыдущей. Если строку исправят или удалят, проверка это покажет."
        actions={<AuditCheck check={check} />}
      />
      <Stack>
        <AuditProblem check={check} />
        <AuditFilterBar />
        <AuditTimeline
          filter={query}
          onResetFilter={
            filtered ? () => update({ groups: [], events: [], agent: "", intent: "" }) : undefined
          }
        />
      </Stack>
    </Page>
  );
}
