import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider, type RouteObject } from "react-router";
import { createQueryClient } from "@/app/data/query-client";
import { Toaster } from "@/shared/ui";

export function createTestClient() {
  const client = createQueryClient();
  client.setDefaultOptions({
    queries: { ...client.getDefaultOptions().queries, retry: false },
    mutations: { retry: false },
  });
  return client;
}

export function renderRoutes(routes: RouteObject[], path: string) {
  const client = createTestClient();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
      <Toaster />
    </QueryClientProvider>,
  );
  return { ...view, client, router };
}

export function renderWithApp(ui: ReactNode, { path = "/" }: { path?: string } = {}) {
  return renderRoutes([{ path: "*", element: ui }], path);
}
