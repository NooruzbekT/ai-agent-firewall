import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import { intentQueries } from "@/entities/intent";
import { AuditTimeline } from "@/widgets/audit-timeline";
import { IntentDetails } from "@/widgets/intent-details";
import { Page, PageHeader, Stack } from "@/shared/ui";

export function IntentPage() {
  const { intentId = "" } = useParams();
  const { data } = useQuery(intentQueries.detail(intentId));
  return (
    <Page>
      <PageHeader title={data ? `Заявка ${data.intent.binding_code}` : "Заявка"} />
      <Stack>
        <IntentDetails key={intentId} id={intentId} />
        <AuditTimeline filter={{ intent_id: intentId }} title="Журнал заявки" />
      </Stack>
    </Page>
  );
}
