import { queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { summaryKeys } from "../model/keys";

export const summaryQueries = {
  summary: () =>
    queryOptions({
      queryKey: summaryKeys.all,
      queryFn: ({ signal }) => unwrap(gateway.GET("/admin/summary", { signal })),
      refetchInterval: LIVE_MS,
    }),
};
