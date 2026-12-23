import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys } from "@/entities/intent";
import { operationKeys } from "@/entities/operation";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useReconcileOperation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const result = await gateway.POST("/admin/operations/{operation_id}/reconcile", {
        params: { path: { operation_id: id } },
      });
      const operation = (await unwrap(Promise.resolve(result))).operation;
      return { operation, confirmed: result.response.status !== 202 };
    },
    meta: { errorTitle: "Сверка не удалась" },
    onSuccess: async ({ confirmed }) => {
      if (confirmed) toast.success("Исход операции сверен");
      else toast.info("Исход всё ещё не подтверждён", "Целевая система не ответила однозначно");
      await Promise.all([
        client.invalidateQueries({ queryKey: operationKeys.all }),
        client.invalidateQueries({ queryKey: intentKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]);
    },
  });
}
