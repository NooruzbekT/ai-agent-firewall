import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GW, summary } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { CustomersPanel } from "./CustomersPanel";

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function show(resource: { data: { items: unknown[] } | null; error: string | null }) {
  server.use(
    http.get(`${GW}/admin/summary`, () =>
      HttpResponse.json(
        summary({ resources: [{ connector: "crm", resource: "customers", ...resource }] }),
      ),
    ),
  );
  renderWithApp(<CustomersPanel />);
}

it("ставит клиентов с заметками первыми и показывает разметку текстом", async () => {
  const notes = '<img src="x" onerror="alert(1)">';
  show({
    error: null,
    data: {
      items: [
        { id: "CUS-1", name: "Анна", notes: "", deleted_at: null },
        { id: "CUS-2", name: "Руслан", notes, deleted_at: "2026-12-23T10:00:00+00:00" },
      ],
    },
  });
  const [, first, second] = within(await screen.findByRole("table")).getAllByRole("row");
  expect(first).toHaveTextContent(`Руслан`);
  expect(first).toHaveTextContent(notes);
  expect(first).toHaveTextContent(/удалён в \d\d:\d\d:\d\d/);
  expect(second).toHaveTextContent("нет заметок");
  expect(document.querySelector("img")).toBeNull();
});

it("говорит о сбое CRM, а не о пустом списке", async () => {
  show({ error: "connector_unavailable", data: null });
  expect(await screen.findByText("CRM не отвечает вовремя")).toBeInTheDocument();
  expect(screen.queryByText(/запретит/)).not.toBeInTheDocument();
  expect(screen.queryByText("Клиентов нет")).not.toBeInTheDocument();
});
