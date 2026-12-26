import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { connectorKeys, type ChaosMode } from "@/entities/connector";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";

export function useSetChaos() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ connector, mode }: { connector: string; mode: ChaosMode }) =>
      unwrap(
        gateway.POST("/admin/chaos/{connector}", {
          params: { path: { connector } },
          body: { mode },
        }),
      ),
    meta: { errorTitle: "Учебный сбой не изменён" },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: connectorKeys.all }),
        client.invalidateQueries({ queryKey: summaryKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]),
  });
}
