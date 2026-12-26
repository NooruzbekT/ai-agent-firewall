import { queryOptions, skipToken } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { summaryKeys } from "../model/keys";
import { mergeNames, NO_NAMES, type ResourceNames } from "../model/names";

export const summaryQueries = {
  summary: () =>
    queryOptions({
      queryKey: summaryKeys.all,
      queryFn: async ({ client, signal }) => {
        const summary = await unwrap(gateway.GET("/admin/summary", { signal }));
        client.setQueryData(summaryQueries.names().queryKey, (known = NO_NAMES) =>
          mergeNames(known, summary.resources),
        );
        return summary;
      },
      refetchInterval: LIVE_MS,
    }),
  /** Заполняет `summary`. */
  names: () =>
    queryOptions<ResourceNames>({
      queryKey: summaryKeys.names,
      queryFn: skipToken,
      gcTime: Infinity,
    }),
  health: () =>
    queryOptions({
      queryKey: summaryKeys.health,
      queryFn: ({ signal }) => unwrap(gateway.GET("/health", { signal })),
      refetchInterval: LIVE_MS,
      retry: false,
    }),
};
