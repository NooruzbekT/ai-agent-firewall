import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys } from "@/entities/intent";
import { operationKeys } from "@/entities/operation";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useRollbackOperation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        gateway.POST("/admin/operations/{operation_id}/rollback", {
          params: { path: { operation_id: id } },
        }),
      ),
    meta: { errorTitle: "Откат не выполнен" },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: operationKeys.all }),
        client.invalidateQueries({ queryKey: intentKeys.all }),
        client.invalidateQueries({ queryKey: summaryKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]),
    onSuccess: () => toast.success("Операция откачена", "Компенсация выполнена в целевой системе"),
  });
}
