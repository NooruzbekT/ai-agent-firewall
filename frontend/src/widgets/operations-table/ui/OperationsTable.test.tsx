import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, expect, it } from "vitest";
import { connectors, GW, intent, operation, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { OperationsTable } from "./OperationsTable";

beforeEach(() => {
  server.use(http.get(`${GW}/admin/summary`, () => HttpResponse.json(summary())));
});

type View = ReturnType<typeof operation>;

/** Шлюз с одной операцией: список и заявка отдают её текущее состояние. */
function serve(first: View) {
  const gateway = { operation: first };
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, () =>
      HttpResponse.json({ items: [gateway.operation], next_cursor: null, damaged: [] }),
    ),
    http.get(`${GW}/admin/intents/:id`, () =>
      HttpResponse.json({
        intent: intent({ status: "executed" }),
        operation: gateway.operation,
      }),
    ),
  );
  return gateway;
}

function onRollback(reply: () => Response | Promise<Response>) {
  server.use(http.post(`${GW}/admin/operations/:id/rollback`, reply));
}

async function confirm(button = "Откатить") {
  await userEvent.click(await screen.findByRole("button", { name: button }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Откатить" }));
  return dialog;
}

const failed = (error: string) =>
  operation({
    status: "rollback_failed",
    compensation: { succeeded: false, error, before: {}, after: {} },
  });

it("explains why the compensation failed", async () => {
  const gateway = serve(operation());
  onRollback(() => {
    gateway.operation = failed("chaos_error");
    return HttpResponse.json(
      {
        error: {
          code: "upstream_error",
          message: "Compensation failed: chaos_error",
          details: { error: "chaos_error" },
          request_id: "req-1",
        },
      },
      { status: 502 },
    );
  });
  renderWithApp(<OperationsTable />);

  const dialog = await confirm();
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("Откат не удался");
  expect(alert).toHaveTextContent("включён учебный сбой");
  expect(alert).not.toHaveTextContent("Compensation failed");
  expect(within(dialog).getByRole("button", { name: "Откатить ещё раз" })).toBeEnabled();
});

it("диалог живёт, пока откат идёт, и показывает итог", async () => {
  const gateway = serve(operation());
  let finish: () => void = () => undefined;
  onRollback(async () => {
    gateway.operation = operation({ status: "rolling_back" });
    await new Promise<void>((resolve) => (finish = resolve));
    gateway.operation = operation({
      status: "rolled_back",
      rolled_back_at: "2026-12-23T10:05:00+00:00",
      compensation: {
        succeeded: true,
        error: null,
        before: { "ACC-1001": { balance: "50650.00" } },
        after: { "ACC-1001": { balance: "50950.00" } },
      },
    });
    return HttpResponse.json({ operation: gateway.operation });
  });
  const { client } = renderWithApp(<OperationsTable />);

  const dialog = await confirm();
  await client.refetchQueries();
  const table = screen.getByRole("table", { name: "Операции" });
  await waitFor(() => expect(within(table).queryByRole("button")).not.toBeInTheDocument());
  expect(dialog).toBeInTheDocument();
  expect(within(dialog).getByRole("status")).toHaveTextContent("Ждём ответа");

  finish();
  expect(
    await within(dialog).findByRole("heading", { name: "Откачено: перевод 75,00" }),
  ).toBeInTheDocument();
  expect(within(dialog).getByRole("table", { name: "Что изменилось" })).toHaveTextContent(
    /50\s950,00$/,
  );
  await userEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByText("Система подтвердила откат")).not.toBeInTheDocument();
});

it("обрыв ответа не выдаёт за отказ: следит за откатом до исхода", async () => {
  const gateway = serve(operation());
  onRollback(() => {
    gateway.operation = operation({ status: "rolling_back" });
    return new HttpResponse(null, { status: 504 });
  });
  const { client } = renderWithApp(<OperationsTable />);

  const dialog = await confirm();
  expect(await within(dialog).findByRole("status")).toHaveTextContent("Ждём ответа");
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();

  gateway.operation = failed("upstream_indeterminate");
  await client.refetchQueries();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "Причина: система не подтвердила результат",
  );
});

it("после закрытия диалога говорит, что откат мог начаться", async () => {
  serve(operation());
  onRollback(async () => {
    await delay(200);
    return new HttpResponse(null, { status: 504 });
  });
  renderWithApp(<OperationsTable />);

  const dialog = await confirm();
  await userEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  const toast = await screen.findByRole("alert");
  expect(toast).toHaveTextContent("Итог отката неизвестен");
  expect(toast).not.toHaveTextContent(/504|service_unavailable/);
});

it("offers rollback only for executed compensatable operations", async () => {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, () =>
      HttpResponse.json({
        items: [
          operation({ id: "op_rolled", status: "rolled_back" }),
          operation({ id: "op_other", action: "bank.close_account" }),
        ],
        next_cursor: null,
        damaged: [],
      }),
    ),
  );
  renderWithApp(<OperationsTable />);

  const table = await screen.findByRole("table", { name: "Операции" });
  expect(within(table).getAllByRole("row")).toHaveLength(3);
  expect(within(table).queryByRole("button", { name: "Откатить" })).not.toBeInTheDocument();
});

it("lets the operator retry a failed rollback", async () => {
  const gateway = serve(failed("chaos_error"));
  onRollback(() => {
    gateway.operation = operation({ status: "rolled_back" });
    return HttpResponse.json({ operation: gateway.operation });
  });
  renderWithApp(<OperationsTable />);

  const dialog = await confirm("Откатить ещё раз");
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  expect(await within(dialog).findByRole("heading", { name: /^Откачено/ })).toBeInTheDocument();
  const table = screen.getByRole("table", { name: "Операции" });
  await waitFor(() =>
    expect(within(table).queryByRole("button", { name: /Откатить/ })).not.toBeInTheDocument(),
  );
});

it("называет заявку её кодом и показывает время неизвестного исхода", async () => {
  serve(
    operation({
      status: "unknown",
      executed_at: null,
      updated_at: "2026-12-23T11:22:33+00:00",
      binding_code: "K1J9",
    }),
  );
  renderWithApp(<OperationsTable />);
  const link = await screen.findByRole("link", { name: /^Открыть заявку K1J9/ });
  expect(link).toHaveTextContent(/^K1J9$/);
  const [time] = within(link.closest("tr")!).getAllByRole("cell");
  expect(time).toHaveTextContent(/:22:33$/);
});

it("после перепроверки называет, чем закончилась операция", async () => {
  serve(operation({ status: "unknown", executed_at: null }));
  server.use(
    http.post(`${GW}/admin/operations/:id/reconcile`, () =>
      HttpResponse.json({ operation: operation() }),
    ),
  );
  renderWithApp(<OperationsTable />);
  await userEvent.click(await screen.findByRole("button", { name: "Проверить исход" }));
  expect(await screen.findByText("Исход выяснен: исполнено")).toBeInTheDocument();
});

it("filters by status from the URL and offers a way back", async () => {
  const seen: string[][] = [];
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, ({ request }) => {
      const statuses = new URL(request.url).searchParams.getAll("status");
      seen.push(statuses);
      return HttpResponse.json({
        items: statuses.length ? [] : [operation()],
        next_cursor: null,
        damaged: [],
      });
    }),
  );
  renderWithApp(<OperationsTable />, { path: "/operations?status=failed&status=rollback_failed" });

  expect(await screen.findByText("Нет операций с таким статусом")).toBeInTheDocument();
  expect(seen[0]).toEqual(["failed", "rollback_failed"]);
  expect(screen.getByRole("button", { name: "С ошибкой" })).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(screen.getByRole("button", { name: "Показать все" }));
  expect(await screen.findByRole("table", { name: "Операции" })).toBeInTheDocument();
});

it.each([[[]], [[operation()]]])("говорит, что часть операций не читается", async (items) => {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, () =>
      HttpResponse.json({ items, next_cursor: null, damaged: ["op_01JH2V8Q4ZC9Y6W3BW2ZMP"] }),
    ),
  );
  renderWithApp(<OperationsTable />);
  expect(await screen.findByText(/^1 запись в базе не читается/)).toHaveTextContent("…BW2ZMP");
  expect(screen.queryByText("Операций ещё не было")).not.toBeInTheDocument();
  expect(screen.queryAllByRole("table")).toHaveLength(items.length);
});

it("потерянный ответ на повтор не объясняет причиной прошлой попытки", async () => {
  serve(failed("chaos_error"));
  onRollback(() => HttpResponse.error());
  renderWithApp(<OperationsTable />);

  const dialog = await confirm("Откатить ещё раз");
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent(/Итог отката неизвестен.*Шлюз не ответил/);
  expect(alert).not.toHaveTextContent("учебный сбой");
});

it("отказ шлюза начать откат не выдаёт за ответ банка", async () => {
  serve(operation());
  onRollback(() =>
    HttpResponse.json(
      { error: { code: "irreversible", message: "", details: {}, request_id: null } },
      { status: 409 },
    ),
  );
  renderWithApp(<OperationsTable />);
  const dialog = await confirm();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    /^Откат не началсяОперацию нельзя откатить\.$/,
  );
});

it("обрыв связи при проверке исхода называет обрывом связи", async () => {
  serve(operation({ status: "unknown", executed_at: null }));
  server.use(http.post(`${GW}/admin/operations/:id/reconcile`, () => HttpResponse.error()));
  renderWithApp(<OperationsTable />);
  await userEvent.click(await screen.findByRole("button", { name: "Проверить исход" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с сервером");
});

it("не предлагает откатить перевод, которого в банке уже нет", async () => {
  const gateway = serve(operation());
  onRollback(() => {
    gateway.operation = failed("transfer_not_found");
    return HttpResponse.json(
      {
        error: {
          code: "upstream_error",
          message: "",
          details: { error: "transfer_not_found" },
          request_id: null,
        },
      },
      { status: 502 },
    );
  });
  renderWithApp(<OperationsTable />);
  const dialog = await confirm();
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Откатывать нечего");
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /Откатить/ })).not.toBeInTheDocument(),
  );
});
