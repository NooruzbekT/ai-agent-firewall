import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys } from "@/entities/intent";
import { operationKeys, operationStatusLabel } from "@/entities/operation";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useReconcileOperation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const reply = gateway.POST("/admin/operations/{operation_id}/reconcile", {
        params: { path: { operation_id: id } },
      });
      const { operation } = await unwrap(reply);
      return { operation, confirmed: (await reply).response.status !== 202 };
    },
    meta: { errorTitle: "Исход не проверен" },
    onSuccess: async ({ operation, confirmed }) => {
      if (confirmed)
        toast.success(`Исход выяснен: ${operationStatusLabel(operation.status).toLowerCase()}`);
      else toast.info("Исход всё ещё неизвестен", "Система не дала однозначного ответа");
      await Promise.all([
        client.invalidateQueries({ queryKey: operationKeys.all }),
        client.invalidateQueries({ queryKey: intentKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]);
    },
  });
}
