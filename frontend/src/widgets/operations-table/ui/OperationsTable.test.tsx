import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { connectors, GW, operation } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { OperationsTable } from "./OperationsTable";

it("shows the gateway error code when the compensation fails", async () => {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, () =>
      HttpResponse.json({ items: [operation()], next_cursor: null }),
    ),
    http.post(`${GW}/admin/operations/:id/rollback`, () =>
      HttpResponse.json(
        {
          error: {
            code: "upstream_error",
            message: "Compensation failed: chaos_error",
            details: { error: "chaos_error" },
            request_id: "req-1",
          },
        },
        { status: 502 },
      ),
    ),
  );
  renderWithApp(<OperationsTable />);

  await userEvent.click(await screen.findByRole("button", { name: "Откатить" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Откатить" }));

  const alert = await screen.findByRole("alert");
  expect(within(alert).getByText("Откат не выполнен")).toBeInTheDocument();
  expect(within(alert).getByText("upstream_error")).toBeInTheDocument();
  expect(within(alert).getByText(/Compensation failed: chaos_error/)).toBeInTheDocument();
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
      }),
    ),
  );
  renderWithApp(<OperationsTable />);

  const table = await screen.findByRole("table", { name: "Операции" });
  expect(within(table).getAllByRole("row")).toHaveLength(3);
  expect(within(table).queryByRole("button", { name: "Откатить" })).not.toBeInTheDocument();
});

it("lets the operator retry a failed rollback", async () => {
  let retried = false;
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/operations`, () =>
      HttpResponse.json({
        items: [operation({ status: retried ? "rolled_back" : "rollback_failed" })],
        next_cursor: null,
      }),
    ),
    http.post(`${GW}/admin/operations/:id/rollback`, () => {
      retried = true;
      return HttpResponse.json({ operation: operation({ status: "rolled_back" }) });
    }),
  );
  renderWithApp(<OperationsTable />);

  await userEvent.click(await screen.findByRole("button", { name: "Откатить" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Откатить" }));

  await waitFor(() => expect(retried).toBe(true));
  const table = screen.getByRole("table", { name: "Операции" });
  await waitFor(() =>
    expect(within(table).queryByRole("button", { name: "Откатить" })).not.toBeInTheDocument(),
  );
});
