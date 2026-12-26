import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { GW, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { AccountsPanel } from "./AccountsPanel";

function show(resource: { data: { items: unknown[] } | null; error: string | null }) {
  const resources = [{ connector: "bank", resource: "accounts", ...resource }];
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary({ resources }))));
  renderWithApp(<AccountsPanel />);
}

it("нулевой дневной лимит закрывает исходящие, а не снимает лимит", async () => {
  const account = { id: "ACC-1", name: "Reserve", balance: "10.00", spent_today: "0.00" };
  show({ error: null, data: { items: [{ ...account, daily_limit: "0.00", status: "open" }] } });
  expect(await screen.findByText("исходящие закрыты")).toBeInTheDocument();
  expect(screen.queryByText("без лимита")).not.toBeInTheDocument();
});

it("медленному банку запретов не приписывает", async () => {
  show({ error: "connector_unavailable", data: null });
  expect(await screen.findByText("Банк не отвечает вовремя")).toBeInTheDocument();
  expect(screen.queryByText(/запретит/)).not.toBeInTheDocument();
});

it("при ошибке банка предупреждает о запрете", async () => {
  show({ error: "upstream_error", data: null });
  expect(await screen.findByText(/шлюз запретит/)).toBeInTheDocument();
});
