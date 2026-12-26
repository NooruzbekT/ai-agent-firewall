import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it } from "vitest";
import { connectors, GW, intent, operation, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { IntentDetails } from "./IntentDetails";

const deletion = {
  action: "crm.delete_customer",
  params: { customer_id: "CUS-1008" },
  decided_by: "telegram:1",
  decided_at: "2026-12-23T10:01:00+00:00",
  preview: {
    ...intent().preview,
    simulation: "snapshot" as const,
    effects: {
      before: {},
      after: {},
      diff: [{ path: "CUS-1008.deleted_at", before: null, after: "<execution time>" }],
    },
  },
};

beforeEach(() => {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())),
    http.get(`${GW}/admin/policies`, () => new HttpResponse(null, { status: 502 })),
  );
});

function show(
  over: Parameters<typeof intent>[0],
  done: Parameters<typeof operation>[0] | null = null,
) {
  const gateway = { data: { intent: intent(over), operation: done && operation(done) } };
  server.use(http.get(`${GW}/admin/intents/:id`, () => HttpResponse.json(gateway.data)));
  const { client } = renderWithApp(<IntentDetails id={gateway.data.intent.id} />);
  return { gateway, client };
}

const steps = async () =>
  within(await screen.findByRole("list", { name: "Ход заявки" }))
    .getAllByRole("listitem")
    .map((item) => item.querySelector("strong")?.textContent);

it("после отката показывает состояние, которое прислала система", async () => {
  show(
    { ...deletion, status: "rolled_back" },
    {
      status: "rolled_back",
      rolled_back_at: "2026-12-23T10:05:00+00:00",
      result: { customer: { id: "CUS-1008", deleted_at: "2026-12-23T10:02:00+00:00" } },
      compensation: {
        succeeded: true,
        error: null,
        before: { "CUS-1008": { deleted_at: null } },
        after: { "CUS-1008": { deleted_at: null } },
      },
    },
  );
  const table = await screen.findByRole("table", { name: "Что изменилось" });
  const cells = within(table).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual([
    "активен",
    expect.stringMatching(/^удалён/),
    "активен",
  ]);
  expect(await steps()).toEqual([
    "Агент попросил",
    "Шлюз: нужен человек",
    "Человек одобрил",
    "Исполнено",
    "Откачено",
  ]);
});

it("не выдумывает состояние, если система его не прислала", async () => {
  show(
    { ...deletion, status: "rolled_back" },
    {
      status: "rolled_back",
      compensation: {
        succeeded: true,
        error: null,
        before: { "CUS-1008": { deleted_at: "2026-12-23T10:02:00+00:00" } },
        after: {},
      },
    },
  );
  expect(
    await screen.findByText(
      "CRM подтвердила откат, но не прислала состояние. Проверьте клиента в CRM.",
    ),
  ).toBeInTheDocument();
  expect(screen.queryByText("активен")).not.toBeInTheDocument();
});

it("предлагает повторить неудавшийся откат и называет причину", async () => {
  show(
    { status: "executed" },
    {
      status: "rollback_failed",
      compensation: { succeeded: false, error: "state_changed", before: {}, after: {} },
    },
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(/Откат не удался.*изменил кто-то ещё/);
  expect(screen.getByRole("button", { name: "Откатить ещё раз" })).toBeInTheDocument();
});

it("обрывает ход заявки на запрете и не обещает расчёта", async () => {
  show({
    status: "denied",
    decision: { effect: "deny", matched_rules: ["no-close"], reasons: ["Запрещено правилом"] },
    preview: {
      ...intent().preview,
      would_succeed: false,
      error: "not_simulated:policy_deny",
      effects: { before: {}, after: {}, diff: [] },
    },
  });
  expect(await steps()).toEqual(["Агент попросил", "Шлюз: запрещено"]);
  expect(
    screen.getByText("Расчёта нет: правила запрещают действие, систему не спрашивали."),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Одобрить" })).not.toBeInTheDocument();
});

it("диалог отзыва не пропадает, если агент успел исполнить заявку", async () => {
  const approved = { ...deletion, status: "approved" as const };
  const { gateway, client } = show(approved);
  await userEvent.click(await screen.findByRole("button", { name: "Отозвать разрешение" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("button", { name: "Отозвать" })).toBeInTheDocument();

  gateway.data = {
    intent: intent({ ...deletion, status: "executed" }),
    operation: operation({ status: "executed" }),
  };
  await client.refetchQueries();
  expect(
    await within(dialog).findByRole("heading", { name: "Отзывать уже нечего" }),
  ).toBeInTheDocument();
  expect(within(dialog).getByRole("status")).toHaveTextContent("исполнено");
  expect(within(dialog).queryByRole("button", { name: "Отозвать" })).not.toBeInTheDocument();
});

it("обрыв ответа на отзыв не показывает кодом", async () => {
  server.use(
    http.post(`${GW}/admin/intents/:id/revoke`, () => new HttpResponse(null, { status: 504 })),
  );
  show({ ...deletion, status: "approved" });
  await userEvent.click(await screen.findByRole("button", { name: "Отозвать разрешение" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Отозвать" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "Решение могло сохраниться. Повторить безопасно.",
  );
});

it("заявку, отозванную оператором, не приписывает правилам", async () => {
  show({ status: "invalidated", closed_reason: "revoked_by_admin" });
  expect(await screen.findByText("Отозвано оператором")).toBeInTheDocument();
  expect(screen.getByText("Оператор отозвал разрешение")).toBeInTheDocument();
});

it.each([
  ["upstream_indeterminate", "Проверьте счета в банке"],
  ["rollback_interrupted", "Проверьте счета в банке"],
  ["compensate_error:KeyError", "Проверьте счета в банке"],
  ["brand_new", "Проверьте счета в банке"],
])("после %s не утверждает, что деньги не вернулись", async (error, check) => {
  show(
    { status: "executed" },
    { status: "rollback_failed", compensation: { succeeded: false, error, before: {}, after: {} } },
  );
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Итог отката неизвестен");
  expect(alert).toHaveTextContent(`${check}. Повторить безопасно`);
  expect(alert).not.toHaveTextContent("осталось исполненным");
  expect((await steps()).at(-1)).toBe("Итог отката неизвестен");
});

it("для CRM просит проверить клиента, а не счета", async () => {
  const compensation = { succeeded: false, error: "upstream_indeterminate", before: {}, after: {} };
  const { action } = deletion;
  show({ ...deletion, status: "executed" }, { action, status: "rollback_failed", compensation });
  expect(await screen.findByRole("alert")).toHaveTextContent("Проверьте клиента в CRM");
});

it("перевод, которого в банке нет, не называет исполненным", async () => {
  const compensation = { succeeded: false, error: "transfer_not_found", before: {}, after: {} };
  show({ status: "executed" }, { status: "rollback_failed", compensation });
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Перевода в банке уже нет");
  expect(alert).not.toHaveTextContent("осталось исполненным");
  expect(screen.queryByRole("button", { name: "Откатить ещё раз" })).not.toBeInTheDocument();
});

it("вместо расчёта, который не пройдёт, называет причину отказа", async () => {
  const diff = [{ path: "ACC-1001", before: { name: "Operations" }, after: null }];
  show({
    preview: {
      ...intent().preview,
      would_succeed: false,
      error: "daily_limit_exceeded",
      effects: { before: {}, after: {}, diff },
    },
  });
  expect(
    await screen.findByText("Действие не пройдёт: превышен дневной лимит счёта."),
  ).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("при сбое сводки не меняет имя счёта на ID", async () => {
  const items = [{ id: "ACC-1001", name: "Operations" }];
  const bank = { connector: "bank", resource: "accounts" };
  let failed = false;
  server.use(
    http.get(`${GW}/admin/summary`, () => {
      const accounts = failed
        ? { ...bank, data: null, error: "connector_unavailable" }
        : { ...bank, data: { items }, error: null };
      return HttpResponse.json(summary({ resources: [accounts] }));
    }),
  );
  const diff = [{ path: "ACC-1001.balance", before: "100.00", after: "25.00" }];
  const effects = { before: {}, after: {}, diff };
  const { client } = show({ preview: { ...intent().preview, effects } });
  expect(await screen.findByText("Operations, баланс")).toBeInTheDocument();
  failed = true;
  await client.refetchQueries();
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(screen.getByText("Operations, баланс")).toBeInTheDocument();
});
