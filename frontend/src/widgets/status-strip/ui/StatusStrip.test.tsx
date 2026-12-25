import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { summaryKeys } from "@/entities/summary";
import type { GatewaySchema } from "@/shared/api";
import { GW } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { StatusStrip } from "./StatusStrip";

type Summary = GatewaySchema["SummaryView"];
const summary = {
  audit_valid: true,
  audit_checked: 5,
  counters: { intents: {}, bypass_attempts: 0, agent_requests: 1 },
} as unknown as Summary;

it("не показывает старую сводку, когда шлюз перестал отвечать", async () => {
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary)));
  const { client } = renderWithApp(<StatusStrip />);
  expect(await screen.findByText("Журнал цел")).toBeInTheDocument();

  server.use(http.get(`${GW}/admin/summary`, () => new HttpResponse(null, { status: 502 })));
  await client.invalidateQueries({ queryKey: summaryKeys.all });

  expect(await screen.findByText("Шлюз не отвечает")).toBeInTheDocument();
  expect(screen.queryByText("Журнал цел")).not.toBeInTheDocument();
});
