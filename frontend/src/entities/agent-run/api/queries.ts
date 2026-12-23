import { queryOptions } from "@tanstack/react-query";
import { agent, unwrap } from "@/shared/api";
import { LIVE_MS, SLOW_MS } from "@/shared/config";
import { runKeys } from "../model/keys";

export const runQueries = {
  list: () =>
    queryOptions({
      queryKey: runKeys.list(),
      queryFn: ({ signal }) =>
        unwrap(agent.GET("/runs", { params: { query: { limit: 20 } }, signal })),
      select: (page) => page.items,
      refetchInterval: LIVE_MS,
    }),
  detail: (id: string) =>
    queryOptions({
      queryKey: runKeys.detail(id),
      queryFn: ({ signal }) =>
        unwrap(agent.GET("/runs/{run_id}", { params: { path: { run_id: id } }, signal })),
      refetchInterval: (query) => (query.state.data?.status === "running" ? LIVE_MS : false),
    }),
  scenarios: () =>
    queryOptions({
      queryKey: runKeys.scenarios(),
      queryFn: ({ signal }) => unwrap(agent.GET("/scenarios", { signal })),
      select: (page) => page.items,
      staleTime: Infinity,
    }),
  health: () =>
    queryOptions({
      queryKey: runKeys.health(),
      queryFn: ({ signal }) => unwrap(agent.GET("/health", { signal })),
      refetchInterval: SLOW_MS,
      retry: false,
      meta: { silent: true },
    }),
};
