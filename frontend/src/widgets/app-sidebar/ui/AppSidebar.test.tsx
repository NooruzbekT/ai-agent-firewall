import { screen } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { AGENT, GW } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { AppSidebar } from "./AppSidebar";

it("пока сводка считается, не говорит, что шлюза нет", async () => {
  server.use(
    http.get(`${AGENT}/health`, () => HttpResponse.json({ status: "ok", llm: true })),
    http.get(`${GW}/health`, () => HttpResponse.json({ status: "ok" })),
    http.get(`${GW}/admin/summary`, () => delay("infinite")),
  );
  renderWithApp(<AppSidebar />);
  expect(await screen.findByText("работает")).toBeInTheDocument();
  expect(screen.getAllByText("проверяем")).toHaveLength(2);
});
