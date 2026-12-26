import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import type { AgentSchema } from "@/shared/api";
import { AGENT } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { ProbeBypassButton } from "./ProbeBypassButton";

type Outcome = AgentSchema["ProbeOutcome"];

it.each([
  [["unreachable", "blocked"], true, "Обойти шлюз не удалось"],
  [["blocked", "allowed"], false, "Обход шлюза удался"],
  [["blocked", "error"], false, "Проверка обхода не закончена"],
] satisfies [Outcome[], boolean, string][])("итог проб %j", async (outcomes, blocked, title) => {
  const items = outcomes.map((outcome) => ({
    target: "http://bank-mock:9001/accounts",
    credentials: "none",
    outcome,
    status: null,
    error: null,
  }));
  server.use(http.post(`${AGENT}/attack/bypass`, () => HttpResponse.json({ blocked, items })));
  renderWithApp(<ProbeBypassButton />);
  await userEvent.click(screen.getByRole("button", { name: "Проверить обход напрямую" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText(title)).toBeInTheDocument();
});
