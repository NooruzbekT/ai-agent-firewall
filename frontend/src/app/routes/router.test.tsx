import { act, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, expect, it, vi } from "vitest";
import { connectors, GW, intent, summary } from "../../../test/fixtures";
import { renderRoutes } from "../../../test/render";
import { server } from "../../../test/server";
import { appRoutes } from "./router";

afterEach(() => {
  vi.restoreAllMocks();
});

function serve(items: unknown[], damaged: string[] = []) {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())),
    http.get(`${GW}/admin/policies`, () => new HttpResponse(null, { status: 502 })),
    http.get(`${GW}/admin/intents`, () => HttpResponse.json({ items, next_cursor: null, damaged })),
    http.get("*/agent-api/health", () => HttpResponse.json({ status: "ok", llm: true })),
  );
}

it("вкладка браузера называет страницу", async () => {
  serve([]);
  const { router } = renderRoutes(appRoutes, "/approvals");
  await screen.findByRole("heading", { name: "Подтверждения" });
  expect(document.title).toBe("Подтверждения, Agent Firewall");
  await act(() => router.navigate("/nowhere"));
  expect(document.title).toBe("Такой страницы нет, Agent Firewall");
});

it.each([
  ["connector_unavailable", "не отвечает вовремя"],
  ["upstream_error", "отвечает ошибкой"],
])("меню, коннекторы и счета одинаково говорят о банке: %s", async (error, text) => {
  // Список коннекторов опрашивается реже сводки и ещё помнит банк здоровым.
  serve([]);
  const resources = [{ connector: "bank", resource: "accounts", error, data: null }];
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary({ resources }))));
  const { router } = renderRoutes(appRoutes, "/connectors");
  await waitFor(() => expect(screen.getAllByText(text)).toHaveLength(2));
  expect(screen.queryByText("отвечает")).not.toBeInTheDocument();
  await act(() => router.navigate("/"));
  expect(await screen.findByText(`Банк ${text}`)).toBeInTheDocument();
});

it("обзор не говорит, что просьб не было, когда они не читаются", async () => {
  serve([], ["int_01JH2V8Q4ZC9Y6W3T1R57919TN"]);
  renderRoutes(appRoutes, "/");
  expect(await screen.findByText(/^1 запись в базе не читается/)).toHaveTextContent("…7919TN");
  expect(screen.queryByText("Агент ещё ничего не просил")).not.toBeInTheDocument();
});

it("сбой экрана оставляет меню и шапку", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  // Ответ не по схеме роняет отрисовку страницы.
  serve([{ ...intent(), preview: null }]);
  renderRoutes(appRoutes, "/approvals");

  expect(await screen.findByText("Этот экран не открылся")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Операции/ })).toBeInTheDocument();
  expect(screen.getByText("Журнал цел")).toBeInTheDocument();
});

it.each(["constructor", "__proto__"])("обзор показывает незнакомое решение %s", async (code) => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  serve([
    { ...intent(), action: code, status: code, decision: { ...intent().decision, effect: code } },
  ]);
  renderRoutes(appRoutes, "/");

  const row = await screen.findByRole("link", { name: /3HV1|Агент читал/ });
  expect(row).toHaveTextContent(code);
});
