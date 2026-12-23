import { queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { SLOW_MS } from "@/shared/config";
import { policyKeys } from "../model/keys";

export const policyQueries = {
  current: () =>
    queryOptions({
      queryKey: policyKeys.all,
      queryFn: ({ signal }) => unwrap(gateway.GET("/admin/policies", { signal })),
      refetchInterval: SLOW_MS,
    }),
};
