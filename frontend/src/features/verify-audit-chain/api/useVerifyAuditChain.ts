import { useMutation } from "@tanstack/react-query";
import { gateway, unwrap } from "@/shared/api";

export function useVerifyAuditChain() {
  return useMutation({
    mutationFn: () => unwrap(gateway.GET("/admin/audit/verify")),
    meta: { errorTitle: "Проверка журнала не выполнена" },
  });
}
