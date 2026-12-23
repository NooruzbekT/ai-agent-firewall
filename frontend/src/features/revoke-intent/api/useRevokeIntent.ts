import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys, putIntent } from "@/entities/intent";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useRevokeIntent() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        gateway.POST("/admin/intents/{intent_id}/revoke", { params: { path: { intent_id: id } } }),
      ),
    meta: { errorTitle: "Не удалось отозвать" },
    onSuccess: async (result) => {
      if (result.intent.status === "invalidated") {
        toast.info("Одобрение отозвано", "Токен агента больше не действует");
      } else {
        toast.info("Автоповтор остановлен", "Исход можно уточнить ручной сверкой");
      }
      putIntent(client, result.intent);
      await Promise.all([
        client.invalidateQueries({ queryKey: intentKeys.all }),
        client.invalidateQueries({ queryKey: summaryKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]);
    },
  });
}
