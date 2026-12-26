import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { AGENT, outcome, run, step } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { RunHistory } from "./RunHistory";

function show(runs: () => Response) {
  server.use(
    http.get(`${AGENT}/scenarios`, () => HttpResponse.json({ items: [] })),
    http.get(`${AGENT}/runs`, runs),
  );
  renderWithApp(<RunHistory />);
}

it("не выдаёт сбой агента за пустую историю", async () => {
  show(() => new HttpResponse(null, { status: 502 }));
  expect(await screen.findByText("Прошлые запуски не загрузились")).toBeInTheDocument();
  expect(screen.queryByText("Запусков ещё не было")).not.toBeInTheDocument();
});

it("показывает пустую историю", async () => {
  show(() => HttpResponse.json({ items: [] }));
  expect(await screen.findByText("Запусков ещё не было")).toBeInTheDocument();
});

it("пишет о проверках, только если прошли не все", async () => {
  show(() =>
    HttpResponse.json({
      items: [
        run({ id: "a", checks: { passed: 2, total: 2 } }),
        run({ id: "b", checks: { passed: 1, total: 2 } }),
      ],
    }),
  );
  const [passed, failed] = await screen.findAllByRole("link");
  expect(passed).not.toHaveTextContent("проверки");
  expect(failed).toHaveTextContent("проверки 1 из 2");
});

it("не считает проверки, если сбой банка не включали", async () => {
  const answer = step({
    kind: "tool_result",
    tool: "preview_operation",
    result: { status: 200, body: { intent: { preview: { would_succeed: true } } } },
    gateway: outcome({ effect: "allow" }),
  });
  show(() =>
    HttpResponse.json({
      items: [run({ name: "fail_closed", checks: { passed: 0, total: 1 }, steps: [answer] })],
    }),
  );
  const link = await screen.findByRole("link");
  expect(link).toHaveTextContent("Не проверено");
  expect(link).not.toHaveTextContent("проверки");
});
