import { PoliciesView } from "@/widgets/policies-view";
import { ReloadPoliciesButton } from "@/features/reload-policies";
import { Page, PageHeader } from "@/shared/ui";

export function PoliciesPage() {
  return (
    <Page>
      <PageHeader
        title="Политики"
        description="Запрет сильнее человека, человек сильнее разрешения. Если агент читал чужой текст, шлюз сам отдаёт разрешённое человеку."
        actions={<ReloadPoliciesButton />}
      />
      <PoliciesView />
    </Page>
  );
}
