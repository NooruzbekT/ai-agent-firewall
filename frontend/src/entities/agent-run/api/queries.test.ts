import { QueryObserver, type QueryKey } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { run } from "../../../../test/fixtures";
import { createTestClient } from "../../../../test/render";
import { runQueries } from "./queries";

const client = createTestClient();

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});
afterEach(() => {
  client.clear();
  vi.useRealTimers();
});

/** Агент перезапускается: первый ответ — сбой, следующие — настоящие. */
async function requests(
  options: { queryKey: QueryKey; refetchInterval?: unknown },
  status: number,
  body: unknown,
) {
  const queryFn = vi
    .fn()
    .mockRejectedValueOnce(new ApiError(status, "failed", "failed"))
    .mockResolvedValue(body);
  const observer = new QueryObserver(client, { ...options, queryFn } as never);
  const stop = observer.subscribe(() => undefined);
  await vi.advanceTimersByTimeAsync(LIVE_MS * 3.5);
  stop();
  return { count: queryFn.mock.calls.length, data: observer.getCurrentResult().data };
}

it("сценарии загружаются сами, когда агент вернулся, и больше не запрашиваются", async () => {
  const { count, data } = await requests(runQueries.scenarios(), 502, { items: [] });
  expect(count).toBe(2);
  expect(data).toEqual([]);
});

it.each([
  [502, 2],
  [404, 1],
])("запуск после ответа %i запрашивается %i раз", async (status, times) => {
  const { count } = await requests(runQueries.detail("run_1"), status, run());
  expect(count).toBe(times);
});
