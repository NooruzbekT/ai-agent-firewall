import { useMutation, useQueryClient } from "@tanstack/react-query";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";

export function useVerifyAuditChain() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(gateway.GET("/admin/audit/verify")),
    meta: { errorTitle: "Журнал не проверен" },
    onSuccess: () => client.invalidateQueries({ queryKey: summaryKeys.all }),
  });
}
