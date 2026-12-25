import { MutationObserver, onlineManager, type QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "@/shared/api";
import { snapshot } from "@/shared/ui/toast-store";
import { createQueryClient } from "./query-client";

let client: QueryClient;

beforeEach(() => {
  client = createQueryClient();
});
afterEach(() => {
  onlineManager.setOnline(true);
  client.clear();
});

const failing = (status: number) => vi.fn(() => Promise.reject(new ApiError(status, "x", "сбой")));

it.each([
  [404, 1],
  [502, 2],
])("HTTP %i: запросов %i и один тост", async (status, calls) => {
  const queryFn = failing(status);
  await expect(client.fetchQuery({ queryKey: ["q"], queryFn, retryDelay: 0 })).rejects.toThrow();
  expect(queryFn).toHaveBeenCalledTimes(calls);
  expect(snapshot()).toHaveLength(1);
});

it("не повторяет мутацию и показывает её ошибку", async () => {
  const mutationFn = failing(502);
  await expect(new MutationObserver(client, { mutationFn }).mutate()).rejects.toThrow();
  expect(mutationFn).toHaveBeenCalledTimes(1);
  expect(snapshot()).toHaveLength(1);
});

it("молчит об ошибке запроса с meta.silent", async () => {
  const query = { queryKey: ["q"], queryFn: failing(404), meta: { silent: true } };
  await expect(client.fetchQuery(query)).rejects.toThrow();
  expect(snapshot()).toHaveLength(0);
});

it("берёт заголовок ошибки мутации из meta.errorTitle", async () => {
  const mutation = { mutationFn: failing(409), meta: { errorTitle: "Не одобрено" } };
  await expect(new MutationObserver(client, mutation).mutate()).rejects.toThrow();
  expect(snapshot()[0]?.title).toBe("Не одобрено");
});

it("работает без интернета: дашборд на localhost", async () => {
  onlineManager.setOnline(false);
  const queryFn = vi.fn(() => Promise.resolve("ok"));
  const mutationFn = vi.fn(() => Promise.resolve("ok"));
  await expect(client.fetchQuery({ queryKey: ["q"], queryFn })).resolves.toBe("ok");
  await expect(new MutationObserver(client, { mutationFn }).mutate()).resolves.toBe("ok");
});
