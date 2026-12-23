import { PoliciesView } from "@/widgets/policies-view";
import { ReloadPoliciesButton } from "@/features/reload-policies";
import { Page, PageHeader } from "@/shared/ui";

export function PoliciesPage() {
  return (
    <Page>
      <PageHeader
        title="Политики"
        description="Правила из policies.yaml. Метку заражения шлюз добавляет к решению сам, если сеанс агента читал недоверенные поля."
        actions={<ReloadPoliciesButton />}
      />
      <PoliciesView />
    </Page>
  );
}
