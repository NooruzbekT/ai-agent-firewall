import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { GW, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { StatsOverview } from "./StatsOverview";

it("ведёт на подтверждения только с заявок, которые ждут человека", async () => {
  const intents = { executed: 1, pending_approval: 2, approved: 1, unknown: 1, brand_new: 1 };
  server.use(
    http.get(`${GW}/admin/summary`, () =>
      HttpResponse.json(
        summary({ counters: { agent_requests: 0, bypass_attempts: 0, operations: {}, intents } }),
      ),
    ),
  );
  renderWithApp(<StatsOverview />);
  expect(await screen.findByText("6")).toBeInTheDocument();
  expect(screen.getAllByRole("link")).toEqual([
    screen.getByRole("link", { name: /ждут вашего решения/ }),
  ]);
  expect(screen.getByText("разрешено, ещё не исполнено")).toBeInTheDocument();
});
