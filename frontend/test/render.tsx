import { QueryClient, QueryClientProvider, MutationCache, QueryCache } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { toast, Toaster } from "@/shared/ui";

export function renderWithApp(ui: ReactNode, { path = "/" }: { path?: string } = {}) {
  const client = new QueryClient({
    queryCache: new QueryCache({ onError: (error) => toast.error(error) }),
    mutationCache: new MutationCache({
      onError: (error, _v, _c, mutation) => toast.error(error, mutation.meta?.errorTitle),
    }),
    defaultOptions: {
      queries: { retry: false, refetchInterval: false },
      mutations: { retry: false },
    },
  });
  const router = createMemoryRouter([{ path: "*", element: ui }], { initialEntries: [path] });
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
      <Toaster />
    </QueryClientProvider>,
  );
  return { ...view, client };
}
