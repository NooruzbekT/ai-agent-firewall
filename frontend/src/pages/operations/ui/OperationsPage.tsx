import { OperationsTable } from "@/widgets/operations-table";
import { Page, PageHeader } from "@/shared/ui";

export function OperationsPage() {
  return (
    <Page>
      <PageHeader
        title="Операции"
        description="Что шлюз действительно выполнил в целевых системах. Откатываемые действия можно компенсировать."
      />
      <OperationsTable />
    </Page>
  );
}
