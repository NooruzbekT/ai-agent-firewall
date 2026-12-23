import { queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { intentKeys } from "../model/keys";
import type { IntentFilter } from "../model/types";

export const intentQueries = {
  list: (filter: IntentFilter = {}) =>
    queryOptions({
      queryKey: intentKeys.list(filter),
      queryFn: ({ signal }) =>
        unwrap(gateway.GET("/admin/intents", { params: { query: filter }, signal })),
      refetchInterval: LIVE_MS,
    }),
  detail: (id: string) =>
    queryOptions({
      queryKey: intentKeys.detail(id),
      queryFn: ({ signal }) =>
        unwrap(
          gateway.GET("/admin/intents/{intent_id}", {
            params: { path: { intent_id: id } },
            signal,
          }),
        ),
      refetchInterval: LIVE_MS,
    }),
};
