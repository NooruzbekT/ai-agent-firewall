import { Link } from "react-router";
import { routes } from "@/shared/config";
import { Page, PageHeader } from "@/shared/ui";

export function NotFoundPage() {
  return (
    <Page>
      <PageHeader title="Такой страницы нет" />
      <Link to={routes.overview} viewTransition>
        К обзору
      </Link>
    </Page>
  );
}
