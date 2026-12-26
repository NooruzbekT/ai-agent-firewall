import { useEffect } from "react";
import { useRouteError } from "react-router";
import { routes } from "@/shared/config";
import { useDocumentTitle } from "@/shared/lib";
import { Button, EmptyState, LinkButton, Page, Panel } from "@/shared/ui";
import styles from "./ScreenError.module.css";

const TITLE = "Этот экран не открылся";

export function ScreenError() {
  useDocumentTitle(TITLE);
  const error = useRouteError();
  useEffect(() => console.error(error), [error]);
  return (
    <Page>
      <Panel>
        <EmptyState
          title={TITLE}
          action={
            <span className={styles.actions}>
              <Button variant="primary" onClick={() => window.location.reload()}>
                Обновить страницу
              </Button>
              <LinkButton to={routes.overview} variant="ghost">
                К обзору
              </LinkButton>
            </span>
          }
        >
          Остальные разделы работают. Решения шлюза от этого не зависят.
        </EmptyState>
      </Panel>
    </Page>
  );
}
