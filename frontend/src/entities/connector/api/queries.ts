import { queryOptions } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";
import { SLOW_MS } from "@/shared/config";
import { connectorKeys } from "../model/keys";

export const connectorQueries = {
  list: () =>
    queryOptions({
      queryKey: connectorKeys.all,
      queryFn: ({ signal }) => unwrap(gateway.GET("/admin/connectors", { signal })),
      select: (page) => page.items,
      refetchInterval: SLOW_MS,
    }),
};
