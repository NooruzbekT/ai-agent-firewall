import { queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { LIVE_MS } from "@/shared/config";
import { operationKeys } from "../model/keys";
import type { OperationFilter } from "../model/types";

export const operationQueries = {
  list: (filter: OperationFilter = {}) =>
    queryOptions({
      queryKey: operationKeys.list(filter),
      queryFn: ({ signal }) =>
        unwrap(gateway.GET("/admin/operations", { params: { query: filter }, signal })),
      refetchInterval: LIVE_MS,
    }),
};
