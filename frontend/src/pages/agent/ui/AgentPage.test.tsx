import { act, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AGENT, connectors, GW, run, summary } from "../../../../test/fixtures";
import { renderRoutes } from "../../../../test/render";
import { server } from "../../../../test/server";
import { AgentPage } from "./AgentPage";

const routes = [
  { path: "/agent", element: <AgentPage /> },
  { path: "/agent/runs/:runId", element: <AgentPage /> },
];
const scrolled = vi.fn();

beforeEach(() => {
  // В jsdom нет ни раскладки, ни прокрутки: запуск стоит ниже окна.
  Element.prototype.scrollIntoView = scrolled;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ top: 5_000 } as DOMRect);
  server.use(
    http.get(`${AGENT}/health`, () => HttpResponse.json({ status: "ok", llm: true })),
    http.get(`${AGENT}/scenarios`, () => HttpResponse.json({ items: [] })),
    http.get(`${AGENT}/runs`, () => HttpResponse.json({ items: [run({ id: "run_1" })] })),
    http.get(`${AGENT}/runs/:id`, ({ params }) =>
      HttpResponse.json(run({ id: String(params.id), name: String(params.id) })),
    ),
    http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())),
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/policies`, () => HttpResponse.json({ rules: [] })),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  scrolled.mockClear();
});

it("к выбранному запуску прокручивает, к последнему при открытии страницы — нет", async () => {
  const { router } = renderRoutes(routes, "/agent");
  await waitFor(() => expect(router.state.location.pathname).toBe("/agent/runs/run_1"));
  await screen.findByRole("heading", { name: "run_1" });
  expect(scrolled).not.toHaveBeenCalled();

  await act(() => router.navigate("/agent/runs/run_2"));
  await screen.findByRole("heading", { name: "run_2" });
  expect(scrolled).toHaveBeenCalledTimes(1);
});
