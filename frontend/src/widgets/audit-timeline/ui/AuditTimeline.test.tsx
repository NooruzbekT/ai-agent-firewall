import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, it, vi } from "vitest";
import { auditEvent, GW } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { AuditTimeline } from "./AuditTimeline";

const toggles = () => screen.queryAllByRole("button", { expanded: false });

it("после ранних записей возвращается к первой странице", async () => {
  let last = 4;
  server.use(
    http.get(`${GW}/admin/audit`, ({ request }) => {
      const cursor = new URL(request.url).searchParams.get("cursor");
      const top = cursor ? Number(cursor) : last;
      return HttpResponse.json({
        items: [auditEvent(top), auditEvent(top - 1)],
        next_cursor: top > 2 ? String(top - 2) : null,
        damaged: [],
      });
    }),
  );
  renderWithApp(<AuditTimeline filter={{}} />);
  await userEvent.click(await screen.findByRole("button", { name: "Показать более ранние" }));
  await waitFor(() => expect(toggles()).toHaveLength(4));
  expect(screen.getByText(/новые не добавляются/)).toBeInTheDocument();

  last = 5;
  await userEvent.click(screen.getByRole("button", { name: "Показать новые записи" }));
  expect(await screen.findByText("5")).toBeInTheDocument();
  expect(toggles()).toHaveLength(2);
  expect(screen.queryByText(/новые не добавляются/)).not.toBeInTheDocument();
});

it("отличает пустой фильтр от пустого журнала", async () => {
  server.use(
    http.get(`${GW}/admin/audit`, () =>
      HttpResponse.json({ items: [], next_cursor: null, damaged: [] }),
    ),
  );
  const reset = vi.fn();
  const { unmount } = renderWithApp(<AuditTimeline filter={{}} onResetFilter={reset} />);
  await userEvent.click(await screen.findByRole("button", { name: "Сбросить фильтр" }));
  expect(reset).toHaveBeenCalledOnce();
  unmount();

  renderWithApp(<AuditTimeline filter={{}} />);
  expect(await screen.findByText("Записей ещё нет")).toBeInTheDocument();
});

it("раскрывает запись с хешами и JSON", async () => {
  server.use(
    http.get(`${GW}/admin/audit`, () =>
      HttpResponse.json({ items: [auditEvent(7)], next_cursor: null, damaged: [] }),
    ),
  );
  renderWithApp(<AuditTimeline filter={{}} />);
  await userEvent.click(await screen.findByRole("button", { expanded: false }));
  expect(screen.getByText("Предыдущая запись")).toBeInTheDocument();
  expect(screen.queryByText(/evt_7/)).not.toBeInTheDocument();
});

it("на странице заявки не ссылается на неё же", async () => {
  server.use(
    http.get(`${GW}/admin/audit`, () =>
      HttpResponse.json({
        items: [{ ...auditEvent(7), intent_id: "int_1" }],
        next_cursor: null,
        damaged: [],
      }),
    ),
  );
  const { unmount } = renderWithApp(<AuditTimeline filter={{}} />);
  expect(await screen.findByRole("link", { name: "Открыть заявку int_1" })).toBeInTheDocument();
  unmount();

  renderWithApp(<AuditTimeline filter={{ intent_id: "int_1" }} />, { path: "/intents/int_1" });
  await screen.findByRole("button", { expanded: false });
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
});

it("называет нечитаемые записи всех открытых страниц", async () => {
  server.use(
    http.get(`${GW}/admin/audit`, ({ request }) =>
      HttpResponse.json(
        new URL(request.url).searchParams.get("cursor")
          ? { items: [auditEvent(1)], next_cursor: null, damaged: ["2"] }
          : { items: [], next_cursor: "3", damaged: ["4", "3"] },
      ),
    ),
  );
  renderWithApp(<AuditTimeline filter={{}} />);
  expect(await screen.findByText(/^2 записи в базе не читаются/)).toHaveTextContent("№4, №3.");
  expect(screen.queryByText("Записей ещё нет")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Показать более ранние" }));
  expect(await screen.findByText(/^3 записи в базе не читаются/)).toHaveTextContent("№4, №3, №2.");
});
