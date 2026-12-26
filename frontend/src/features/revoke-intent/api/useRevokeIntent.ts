import { useMutation, useQueryClient } from "@tanstack/react-query";
import { putIntent, refreshIntents } from "@/entities/intent";
import { gateway, unwrap } from "@/shared/api";
import { useMounted } from "@/shared/lib";
import { toast } from "@/shared/ui";

export function useRevokeIntent() {
  const client = useQueryClient();
  const open = useMounted();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        gateway.POST("/admin/intents/{intent_id}/revoke", { params: { path: { intent_id: id } } }),
      ),
    meta: { silent: true },
    onSuccess: ({ intent }) => {
      if (intent.status === "invalidated") {
        toast.info(`Разрешение по заявке ${intent.binding_code} отозвано`);
      } else {
        toast.info("Повторы остановлены", "Исход можно проверить вручную");
      }
      putIntent(client, intent);
    },
    onError: (error) => {
      if (!open.current) toast.error(error, "Не удалось отозвать");
    },
    onSettled: () => refreshIntents(client),
  });
}
