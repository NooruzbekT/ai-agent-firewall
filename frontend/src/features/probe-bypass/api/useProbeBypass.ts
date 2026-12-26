import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { summaryKeys } from "@/entities/summary";
import { agent, unwrap } from "@/shared/api";

export function useProbeBypass() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(agent.POST("/attack/bypass")),
    meta: { errorTitle: "Проверка обхода не выполнена" },
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: auditKeys.all }),
        client.invalidateQueries({ queryKey: summaryKeys.all }),
      ]),
  });
}
