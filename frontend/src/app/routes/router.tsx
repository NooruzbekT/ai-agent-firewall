import { createBrowserRouter, type RouteObject } from "react-router";
import { AgentPage } from "@/pages/agent";
import { ApprovalsPage } from "@/pages/approvals";
import { AuditPage } from "@/pages/audit";
import { ConnectorsPage } from "@/pages/connectors";
import { IntentPage } from "@/pages/intent";
import { NotFoundPage } from "@/pages/not-found";
import { OperationsPage } from "@/pages/operations";
import { OverviewPage } from "@/pages/overview";
import { PoliciesPage } from "@/pages/policies";
import { AppLayout } from "../layout/AppLayout";
import { ScreenError } from "../layout/ScreenError";

const screens: RouteObject[] = [
  { index: true, element: <OverviewPage /> },
  { path: "agent", element: <AgentPage /> },
  { path: "agent/runs/:runId", element: <AgentPage /> },
  { path: "approvals", element: <ApprovalsPage /> },
  { path: "intents/:intentId", element: <IntentPage /> },
  { path: "operations", element: <OperationsPage /> },
  { path: "audit", element: <AuditPage /> },
  { path: "policies", element: <PoliciesPage /> },
  { path: "connectors", element: <ConnectorsPage /> },
  { path: "*", element: <NotFoundPage /> },
];

// Ошибку ловит сам экран, а не корень: меню и шапка остаются рабочими.
export const appRoutes: RouteObject[] = [
  {
    element: <AppLayout />,
    errorElement: <ScreenError />,
    children: screens.map((screen) => ({ ...screen, errorElement: <ScreenError /> })),
  },
];

export function createRouter() {
  return createBrowserRouter(appRoutes);
}
