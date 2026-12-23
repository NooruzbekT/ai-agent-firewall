import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { auditKeys } from "../model/keys";
import type { AuditFilter } from "../model/types";

const PAGE = 100;

export const auditQueries = {
  list: (filter: AuditFilter = {}) =>
    infiniteQueryOptions({
      queryKey: auditKeys.list(filter),
      queryFn: ({ signal, pageParam }) =>
        unwrap(
          gateway.GET("/admin/audit", {
            params: { query: { ...filter, limit: PAGE, cursor: pageParam } },
            signal,
          }),
        ),
      initialPageParam: null as string | null,
      getNextPageParam: (page) => page.next_cursor,
      refetchInterval: LIVE_MS,
    }),
  recent: (filter: AuditFilter, limit: number) =>
    queryOptions({
      queryKey: [...auditKeys.list(filter), "recent", limit] as const,
      queryFn: ({ signal }) =>
        unwrap(gateway.GET("/admin/audit", { params: { query: { ...filter, limit } }, signal })),
      refetchInterval: LIVE_MS,
    }),
};
