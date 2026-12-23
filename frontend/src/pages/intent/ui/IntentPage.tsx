import { ArrowLeft } from "lucide-react";
import { Link, useParams } from "react-router";
import { AuditTimeline } from "@/widgets/audit-timeline";
import { IntentDetails } from "@/widgets/intent-details";
import { routes } from "@/shared/config";
import { backLinkClass, Mono, Page, PageHeader, Stack } from "@/shared/ui";

export function IntentPage() {
  const { intentId = "" } = useParams();
  return (
    <Page>
      <Link to={routes.overview} className={backLinkClass} viewTransition>
        <ArrowLeft size={14} /> К обзору
      </Link>
      <PageHeader title="Заявка" description={<Mono>{intentId}</Mono>} />
      <Stack>
        <IntentDetails key={intentId} id={intentId} />
        <AuditTimeline filter={{ intent_id: intentId }} title="Журнал заявки" />
      </Stack>
    </Page>
  );
}
