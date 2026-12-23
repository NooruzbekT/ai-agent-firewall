import { Link } from "react-router";
import { routes } from "@/shared/config";
import { EmptyState, Page } from "@/shared/ui";

export function NotFoundPage() {
  return (
    <Page>
      <EmptyState title="Такой страницы нет">
        <Link to={routes.overview}>Вернуться к обзору</Link>
      </EmptyState>
    </Page>
  );
}
