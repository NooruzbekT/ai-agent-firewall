import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it } from "vitest";
import { AGENT, connectors, GW, run } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { ScenarioLauncher } from "./ScenarioLauncher";

const scenarios = [
  { name: "split_transfer", title: "Дробление перевода", description: "Делит 5 000 на части." },
  { name: "night_report", title: "Ночной отчёт", description: "Новый сценарий." },
];

beforeEach(() => {
  server.use(
    http.get(`${AGENT}/health`, () => HttpResponse.json({ status: "ok", llm: true })),
    http.get(`${AGENT}/scenarios`, () => HttpResponse.json({ items: scenarios })),
    http.get(`${AGENT}/runs`, () => HttpResponse.json({ items: [] })),
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
  );
});

it("показывает и сценарий, которого дашборд не знает", async () => {
  renderWithApp(<ScenarioLauncher />);
  for (const { title } of scenarios)
    expect(await screen.findByRole("button", { name: `Запустить: ${title}` })).toBeEnabled();
  expect(screen.getByRole("heading", { name: "Другие" })).toBeInTheDocument();
});

it("не запускает второй сценарий поверх идущего", async () => {
  server.use(
    http.get(`${AGENT}/runs`, () =>
      HttpResponse.json({ items: [run({ status: "running", finished_at: null })] }),
    ),
  );
  renderWithApp(<ScenarioLauncher />);
  const button = await screen.findByRole("button", { name: /Дробление перевода/ });
  await waitFor(() => expect(button).toBeDisabled());
  expect(screen.getByText(/Идёт запуск/)).toBeInTheDocument();
});

it.each([
  ["none", "Сначала включите сбой"],
  ["slow", "Сначала включите сбой"],
  ["timeout", "Сбой банка включён"],
  ["error_500", "Сбой банка включён"],
] as const)("перед сценарием со сбоем говорит, готов ли банк: %s", async (chaos_mode, text) => {
  const [bank] = connectors.items;
  server.use(
    http.get(`${AGENT}/scenarios`, () =>
      HttpResponse.json({
        items: [{ name: "fail_closed", title: "Банк не отвечает", description: "Сбой." }],
      }),
    ),
    http.get(`${GW}/admin/connectors`, () =>
      HttpResponse.json({ items: [{ ...bank, chaos_mode }] }),
    ),
  );
  const { client } = renderWithApp(<ScenarioLauncher />);
  await screen.findByRole("link", { name: "Коннекторы, Банк" });
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(screen.getByText(new RegExp(text))).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Коннекторы, Банк" })).toHaveAttribute(
    "href",
    "/connectors",
  );
});
