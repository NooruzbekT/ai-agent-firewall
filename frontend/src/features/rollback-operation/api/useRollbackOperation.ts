import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys } from "@/entities/intent";
import { operationKeys, type Operation } from "@/entities/operation";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";
import { useMounted } from "@/shared/lib";
import { toast } from "@/shared/ui";
import { rollbackFailure } from "../model/failure";

export function useRollbackOperation() {
  const client = useQueryClient();
  const open = useMounted();
  return useMutation({
    mutationFn: ({ id }: Operation) =>
      unwrap(
        gateway.POST("/admin/operations/{operation_id}/rollback", {
          params: { path: { operation_id: id } },
        }),
      ),
    meta: { silent: true },
    onSuccess: () => {
      if (!open.current) toast.success("Откачено", "Система подтвердила откат");
    },
    onError: (error, { action }) => {
      if (!open.current) toast.error(error, rollbackFailure(error, action).title);
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: operationKeys.all });
      void client.invalidateQueries({ queryKey: intentKeys.all });
      void client.invalidateQueries({ queryKey: summaryKeys.all });
      void client.invalidateQueries({ queryKey: auditKeys.all });
    },
  });
}
