import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { connectors, GW, intent } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { ApprovalQueue } from "./ApprovalQueue";
import { WithdrawnIntents } from "./WithdrawnIntents";

it("approves after showing the binding code and drops the item from the queue", async () => {
  const pending = intent();
  let approved = false;
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/intents`, ({ request }) => {
      expect(new URL(request.url).searchParams.getAll("status")).toEqual(["pending_approval"]);
      return HttpResponse.json({ items: approved ? [] : [pending], next_cursor: null });
    }),
    http.post(`${GW}/admin/intents/:id/approve`, ({ params }) => {
      expect(params.id).toBe(pending.id);
      approved = true;
      return HttpResponse.json({ intent: { ...pending, status: "approved" }, operation: null });
    }),
  );
  renderWithApp(<ApprovalQueue />);

  const item = await screen.findByRole("article", { name: "Заявка 3HV1" });
  expect(within(item).getByText("Перевод между счетами")).toBeInTheDocument();
  expect(within(item).getByText("taint:crm.customers.notes")).toBeInTheDocument();

  await userEvent.click(within(item).getByRole("button", { name: "Одобрить" }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByLabelText("Код связки 3HV1")).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole("button", { name: "Одобрить" }));

  expect(await screen.findByText("Заявка одобрена")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByText("Очередь пуста")).toBeInTheDocument());
  expect(approved).toBe(true);
});

async function approveFromQueue() {
  const item = await screen.findByRole("article", { name: "Заявка 3HV1" });
  await userEvent.click(within(item).getByRole("button", { name: "Одобрить" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: "Одобрить" }));
  await screen.findByText("Заявка одобрена");
}

it("does not bring an approved item back while the list is reloading", async () => {
  const pending = intent();
  let approved = false;
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/intents`, async () => {
      if (approved) await delay(800);
      return HttpResponse.json({ items: approved ? [] : [pending], next_cursor: null });
    }),
    http.post(`${GW}/admin/intents/:id/approve`, () => {
      approved = true;
      return HttpResponse.json({ intent: { ...pending, status: "approved" }, operation: null });
    }),
  );
  renderWithApp(<ApprovalQueue />);
  await approveFromQueue();

  await new Promise((resolve) => setTimeout(resolve, 400));
  expect(screen.queryByRole("article", { name: "Заявка 3HV1" })).not.toBeInTheDocument();
  expect(screen.getByText("Очередь пуста")).toBeInTheDocument();
});

it("ignores a poll that started before the decision", async () => {
  const pending = intent();
  let approved = false;
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/intents`, async () => {
      const items = approved ? [] : [pending];
      await delay(300);
      return HttpResponse.json({ items, next_cursor: null });
    }),
    http.post(`${GW}/admin/intents/:id/approve`, () => {
      approved = true;
      return HttpResponse.json({ intent: { ...pending, status: "approved" }, operation: null });
    }),
  );
  const { client } = renderWithApp(<ApprovalQueue />);
  await screen.findByRole("article", { name: "Заявка 3HV1" });

  void client.refetchQueries({ queryKey: ["intents"] });
  await approveFromQueue();

  for (let i = 0; i < 8; i++) {
    await new Promise((resolve) => setTimeout(resolve, 100));
    const item = screen.queryByRole("article", { name: "Заявка 3HV1" });
    if (item) expect(item.closest("li")).toHaveAttribute("data-leaving", "true");
  }
  expect(screen.getByText("Очередь пуста")).toBeInTheDocument();
});

it("asks before rejecting and shows the binding code", async () => {
  const pending = intent();
  let rejected = false;
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/intents`, () =>
      HttpResponse.json({ items: rejected ? [] : [pending], next_cursor: null }),
    ),
    http.post(`${GW}/admin/intents/:id/reject`, () => {
      rejected = true;
      return HttpResponse.json({ intent: { ...pending, status: "rejected" }, operation: null });
    }),
  );
  renderWithApp(<ApprovalQueue />);

  const item = await screen.findByRole("article", { name: "Заявка 3HV1" });
  await userEvent.click(within(item).getByRole("button", { name: "Отклонить" }));
  expect(rejected).toBe(false);
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByLabelText("Код связки 3HV1")).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole("button", { name: "Отклонить" }));

  expect(await screen.findByText("Заявка отклонена")).toBeInTheDocument();
  expect(rejected).toBe(true);
});

it("shows why the agent withdrew its requests", async () => {
  server.use(
    http.get(`${GW}/admin/connectors`, () => HttpResponse.json(connectors)),
    http.get(`${GW}/admin/intents`, ({ request }) => {
      expect(new URL(request.url).searchParams.getAll("status")).toEqual(["cancelled"]);
      return HttpResponse.json({
        items: [intent({ status: "cancelled", cancel_reason: "Client changed their mind" })],
        next_cursor: null,
      });
    }),
  );
  renderWithApp(<WithdrawnIntents />);

  expect(await screen.findByText("Client changed their mind")).toBeInTheDocument();
  expect(screen.getByText("Причина со слов агента, не проверена")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Перевод между счетами" })).toBeInTheDocument();
});
