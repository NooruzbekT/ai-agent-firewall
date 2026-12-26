import { screen } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { summaryKeys } from "@/entities/summary";
import { GW, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { StatusStrip } from "./StatusStrip";

it("оставляет данные на экране и говорит, что шлюз молчит", async () => {
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())));
  const { client } = renderWithApp(<StatusStrip />);
  expect(await screen.findByText("Журнал цел")).toBeInTheDocument();
  expect(screen.queryByText("Шлюз не отвечает")).not.toBeInTheDocument();

  server.use(http.get(`${GW}/admin/summary`, () => new HttpResponse(null, { status: 502 })));
  await client.invalidateQueries({ queryKey: summaryKeys.all });

  expect(await screen.findByText(/^На экране данные на \d\d:\d\d:\d\d/)).toBeInTheDocument();
  expect(screen.getByText("Шлюз не отвечает")).toBeInTheDocument();
  expect(screen.getByText("Журнал цел")).toBeInTheDocument();
});

it("предупреждает о повреждённом журнале", async () => {
  server.use(
    http.get(`${GW}/admin/summary`, () =>
      HttpResponse.json(summary({ audit_valid: false, audit_problem: "chain" })),
    ),
  );
  renderWithApp(<StatusStrip />);
  expect(await screen.findByText("Журнал повреждён")).toBeInTheDocument();
  expect(screen.queryByText("Журнал цел")).not.toBeInTheDocument();
});

it("медленную сводку не выдаёт за молчащий шлюз", async () => {
  server.use(
    http.get(`${GW}/health`, () => HttpResponse.json({ status: "ok" })),
    http.get(`${GW}/admin/summary`, () => delay("infinite")),
  );
  renderWithApp(<StatusStrip />);
  expect(await screen.findByText("Шлюз работает, сводка загружается")).toBeInTheDocument();
  expect(screen.queryByText("Подключаемся к шлюзу")).not.toBeInTheDocument();
});

it.each([
  [{ audit_valid: false, audit_problem: "not_confirmed" }, "Журнал не проверен"],
  [{ audit_verified_at: null }, "Журнал ещё не проверен целиком"],
] as const)(
  "не говорит, что журнал цел или повреждён, пока это неизвестно: %o",
  async (state, text) => {
    server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary(state))));
    renderWithApp(<StatusStrip />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(/Журнал (цел|повреждён)/)).not.toBeInTheDocument();
  },
);
