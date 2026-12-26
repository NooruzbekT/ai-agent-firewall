import { infiniteQueryOptions } from "@tanstack/react-query";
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
      // Перечитывать каждые 2 с все открытые страницы дорого: с ранними записями опрос стоит.
      refetchInterval: (query) => ((query.state.data?.pages.length ?? 0) > 1 ? false : LIVE_MS),
    }),
};
