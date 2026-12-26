import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { ReloadPoliciesButton } from "@/features/reload-policies";
import type { GatewaySchema } from "@/shared/api";
import { connectors, GW } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { PoliciesView } from "./PoliciesView";

type Policy = GatewaySchema["PolicyView"];

const rule = (over: Partial<Policy["rules"][number]>): Policy["rules"][number] => ({
  id: "transfer-allow",
  action: "bank.transfer",
  effect: "allow",
  reason: null,
  agents: null,
  conditions: [],
  limit: null,
  ...over,
});

const policy: Policy = {
  raw: "default_effect: deny\n",
  sha256: "ab12cd34".repeat(8),
  default_effect: "deny",
  human_from_risk: "critical",
  warnings: [],
  reads: [],
  rules: [
    rule({}),
    rule({
      id: "transfer-daily-total",
      effect: "require_approval",
      limit: { field: "amount", window_seconds: 86400, max: "4000", per_agent: true, group_by: [] },
    }),
    rule({ id: "no-account-closure", action: "bank.close_account", effect: "deny" }),
  ],
};

it("вкладка живёт в адресе", async () => {
  server.use(
    http.get(`${GW}/admin/policies`, () => HttpResponse.json(policy)),
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
  );
  const { router } = renderWithApp(<PoliciesView />, { path: "/policies?view=reads" });
  expect(await screen.findByRole("tab", { name: /Чтение/ })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await userEvent.click(screen.getByRole("tab", { name: "YAML" }));
  expect(router.state.location.search).toBe("?view=yaml");
  await userEvent.click(screen.getByRole("tab", { name: /Правила/ }));
  expect(router.state.location.search).toBe("");
});

it("показывает лимит за период, отпечаток и порог риска", async () => {
  server.use(
    http.get(`${GW}/admin/policies`, () => HttpResponse.json(policy)),
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
  );
  renderWithApp(<PoliciesView />);

  const rows = within(await screen.findByRole("table", { name: "Правила" })).getAllByRole("row");
  expect(rows.slice(1).map((row) => row.lastElementChild?.textContent)).toEqual([
    "no-account-closure",
    "transfer-daily-total",
    "transfer-allow",
  ]);
  expect(rows[2]).toHaveTextContent(/4\s000/);
  expect(rows[2]).not.toHaveTextContent("всегда");
  expect(screen.getByText("ab12cd34")).toHaveAttribute("title", policy.sha256);
  expect(screen.getByText(/всегда решает человек/)).toBeInTheDocument();
});

it("непринятый файл называет непринятым, а разбор YAML даёт подробностью", async () => {
  const error = "invalid YAML: expected ',' or ']'";
  const body = { code: "validation_error", message: "", details: { error }, request_id: null };
  server.use(
    http.post(`${GW}/admin/policies/reload`, () =>
      HttpResponse.json({ error: body }, { status: 422 }),
    ),
  );
  renderWithApp(<ReloadPoliciesButton />);
  await userEvent.click(screen.getByRole("button", { name: "Перечитать файл" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    `Файл не принят, действуют прежние правилаТехнические подробности: ${error}`,
  );
});

it("обрыв связи не выдаёт за непринятый файл", async () => {
  server.use(http.post(`${GW}/admin/policies/reload`, () => HttpResponse.error()));
  renderWithApp(<ReloadPoliciesButton />);
  await userEvent.click(screen.getByRole("button", { name: "Перечитать файл" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Правила не перечитаны");
  expect(alert).not.toHaveTextContent("Файл не принят");
});
