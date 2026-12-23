import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { intentKeys, putIntent } from "@/entities/intent";
import { summaryKeys } from "@/entities/summary";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useApproveIntent() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        gateway.POST("/admin/intents/{intent_id}/approve", { params: { path: { intent_id: id } } }),
      ),
    meta: { errorTitle: "Не удалось одобрить заявку" },
    onSuccess: (result) => {
      toast.success("Заявка одобрена", "Агент получит токен на одно выполнение");
      putIntent(client, result.intent);
      // Без await: очередь начинает анимацию ухода, не дожидаясь перезапроса.
      void Promise.all([
        client.invalidateQueries({ queryKey: intentKeys.all }),
        client.invalidateQueries({ queryKey: summaryKeys.all }),
        client.invalidateQueries({ queryKey: auditKeys.all }),
      ]);
    },
  });
}
