import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, expect, it, vi } from "vitest";
import { GW, intent } from "../../../../test/fixtures";
import { renderWithApp } from "../../../../test/render";
import { server } from "../../../../test/server";
import { AuditFilterBar } from "./AuditFilterBar";

const ID = "int_01JH2V8Q4ZC9Y6W3T1R5K7M0XB";

let lookups: number;

beforeEach(() => {
  lookups = 0;
  server.use(
    http.get(`${GW}/admin/intents`, () => {
      lookups += 1;
      return HttpResponse.json({
        items: [intent({ binding_code: "7KQ2" }), intent({ id: ID, binding_code: "K1J9" })],
        next_cursor: null,
        damaged: [],
      });
    }),
  );
});

async function search(value: string) {
  const { router } = renderWithApp(<AuditFilterBar />, { path: "/audit?group=security" });
  await userEvent.type(screen.getByRole("searchbox"), `${value}{Enter}`);
  return router;
}

it.each(["K1J9", " k1j9 ", "…7M0XB", "7M0XB", "7m0xb"])("по «%s» находит заявку", async (value) => {
  const router = await search(value);
  await waitFor(() => expect(router.state.location.search).toBe(`?group=security&intent=${ID}`));
});

it.each(["ZZZ9", "…Q0Q0Q0"])(
  "«%s» не нашёлся: говорит об этом, фильтр не меняет",
  async (value) => {
    const router = await search(value);
    expect(await screen.findByRole("status")).toHaveTextContent(
      `Среди последних 200 заявок нет «${value}»`,
    );
    expect(router.state.location.search).toBe("?group=security");
    await userEvent.type(screen.getByRole("searchbox"), "x");
    expect(screen.queryByText(/Среди последних/)).not.toBeInTheDocument();
  },
);

it("полный ID и имя агента ищет без запроса заявок", async () => {
  const router = await search(ID);
  expect(router.state.location.search).toContain(`intent=${ID}`);
  await userEvent.clear(screen.getByRole("searchbox"));
  await userEvent.type(screen.getByRole("searchbox"), "demo-agent{Enter}");
  expect(router.state.location.search).toBe("?group=security&agent=demo-agent");
  expect(lookups).toBe(0);
});

it("короткое имя агента, не похожее ни на одну заявку, остаётся именем", async () => {
  const router = await search("test");
  await waitFor(() => expect(router.state.location.search).toContain("agent=test"));
});

it("сбой поиска не выдаёт за отсутствие заявки", async () => {
  server.use(http.get(`${GW}/admin/intents`, () => new HttpResponse(null, { status: 502 })));
  await search("K1J9");
  expect(await screen.findByRole("status")).toHaveTextContent("Поиск не удался");
});

it("поиск не сбрасывает группу, выбранную, пока он шёл", async () => {
  let answer = () => {};
  const answered = new Promise<void>((resolve) => (answer = resolve));
  server.use(
    http.get(`${GW}/admin/intents`, async () => {
      await answered;
      return HttpResponse.json({
        items: [intent({ id: ID, binding_code: "K1J9" })],
        next_cursor: null,
        damaged: [],
      });
    }),
  );
  const router = await search("K1J9");
  await userEvent.click(screen.getByRole("button", { name: "Решения" }));
  answer();
  await waitFor(() =>
    expect(router.state.location.search).toBe(`?group=security&group=decisions&intent=${ID}`),
  );
});

it("после сбоя повторный Enter ищет снова", async () => {
  server.use(
    http.get(`${GW}/admin/intents`, () => new HttpResponse(null, { status: 502 }), { once: true }),
  );
  const router = await search("K1J9");
  expect(await screen.findByRole("status")).toHaveTextContent("Поиск не удался");
  await userEvent.type(screen.getByRole("searchbox"), "{Enter}");
  await waitFor(() => expect(router.state.location.search).toContain(`intent=${ID}`));
});

it("ответ на прежний поиск не перебивает новый", async () => {
  let answer = () => {};
  const answered = new Promise<void>((resolve) => (answer = resolve));
  const finished = vi.fn();
  server.use(
    http.get(`${GW}/admin/intents`, async () => {
      await answered;
      finished();
      return HttpResponse.json({
        items: [intent({ id: ID, binding_code: "K1J9" })],
        next_cursor: null,
        damaged: [],
      });
    }),
  );
  const router = await search("K1J9");
  await userEvent.clear(screen.getByRole("searchbox"));
  await userEvent.type(screen.getByRole("searchbox"), "demo-agent{Enter}");
  answer();
  await waitFor(() => expect(finished).toHaveBeenCalled());
  await act(() => new Promise((resolve) => setTimeout(resolve, 100)));
  expect(router.state.location.search).toBe("?group=security&agent=demo-agent");
});

it("после перехода по ссылке не возвращает прежний фильтр", async () => {
  const { router } = renderWithApp(<AuditFilterBar />, { path: "/audit?group=security" });
  await act(() => router.navigate("/audit?agent=demo-agent"));
  await userEvent.click(screen.getByRole("button", { name: "Решения" }));
  expect(router.state.location.search).toBe("?group=decisions&agent=demo-agent");
});
