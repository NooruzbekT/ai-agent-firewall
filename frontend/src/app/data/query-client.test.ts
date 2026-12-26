import {
  MutationObserver,
  onlineManager,
  type QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "@/shared/api";
import { snapshot } from "@/shared/ui/toast-store";
import { createQueryClient } from "./query-client";

let client: QueryClient;

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  client = createQueryClient();
});
afterEach(() => {
  vi.restoreAllMocks();
  onlineManager.setOnline(true);
  client.clear();
});

const failing = (status: number) => vi.fn(() => Promise.reject(new ApiError(status, "x", "сбой")));

it.each([
  [404, 1],
  [502, 2],
])("HTTP %i: запросов %i, ошибку показывает экран, а не тост", async (status, calls) => {
  const queryFn = failing(status);
  await expect(client.fetchQuery({ queryKey: ["q"], queryFn, retryDelay: 0 })).rejects.toThrow();
  expect(queryFn).toHaveBeenCalledTimes(calls);
  expect(snapshot()).toHaveLength(0);
});

it("при повторном запросе держит ошибку на экране, пока не придёт ответ", async () => {
  let answer: (data: string) => void = () => undefined;
  const queryFn = vi
    .fn<() => Promise<string>>()
    .mockRejectedValueOnce(new ApiError(404, "x", "сбой"))
    .mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
  const { result } = renderHook(() => useQuery({ queryKey: ["q"], queryFn }), { wrapper });
  await waitFor(() => expect(result.current.isError).toBe(true));

  act(() => void result.current.refetch());
  await waitFor(() => expect(result.current.isFetching).toBe(true));
  expect(result.current.error).toMatchObject({ message: "сбой" });

  act(() => answer("данные"));
  await waitFor(() => expect(result.current.data).toBe("данные"));
  expect(result.current.isError).toBe(false);
});

it("не повторяет мутацию и показывает её ошибку", async () => {
  const mutationFn = failing(502);
  await expect(new MutationObserver(client, { mutationFn }).mutate()).rejects.toThrow();
  expect(mutationFn).toHaveBeenCalledTimes(1);
  expect(snapshot()).toHaveLength(1);
});

it("молчит об ошибке мутации с meta.silent", async () => {
  const mutation = { mutationFn: failing(409), meta: { silent: true } };
  await expect(new MutationObserver(client, mutation).mutate()).rejects.toThrow();
  expect(snapshot()).toHaveLength(0);
});

it("берёт заголовок ошибки мутации из meta.errorTitle", async () => {
  const mutation = { mutationFn: failing(409), meta: { errorTitle: "Не одобрено" } };
  await expect(new MutationObserver(client, mutation).mutate()).rejects.toThrow();
  expect(snapshot()[0]?.title).toBe("Не одобрено");
});

it("не показывает сырой текст и код ответа, а пишет их в консоль", async () => {
  const error = new ApiError(502, "upstream_error", "Compensation failed: chaos_error", {
    error: "chaos_error",
  });
  const mutation = {
    mutationFn: () => Promise.reject(error),
    meta: { errorTitle: "Исход не проверен" },
  };
  await expect(new MutationObserver(client, mutation).mutate()).rejects.toThrow();
  expect(snapshot()).toEqual([
    {
      id: expect.any(Number) as number,
      tone: "deny",
      title: "Исход не проверен",
      detail: "Причина: включён учебный сбой",
    },
  ]);
  expect(console.error).toHaveBeenCalledWith(error);
});

it("работает без интернета: дашборд на localhost", async () => {
  onlineManager.setOnline(false);
  const queryFn = vi.fn(() => Promise.resolve("ok"));
  const mutationFn = vi.fn(() => Promise.resolve("ok"));
  await expect(client.fetchQuery({ queryKey: ["q"], queryFn })).resolves.toBe("ok");
  await expect(new MutationObserver(client, { mutationFn }).mutate()).resolves.toBe("ok");
});
