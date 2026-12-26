import { useMutation, useQueryClient } from "@tanstack/react-query";
import { putIntent, refreshIntents } from "@/entities/intent";
import { gateway, unwrap } from "@/shared/api";
import { useMounted } from "@/shared/lib";
import { toast } from "@/shared/ui";

export function useRejectIntent() {
  const client = useQueryClient();
  const open = useMounted();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        gateway.POST("/admin/intents/{intent_id}/reject", { params: { path: { intent_id: id } } }),
      ),
    meta: { silent: true },
    onSuccess: ({ intent }) => {
      toast.info(`Заявка ${intent.binding_code} отклонена`);
      putIntent(client, intent);
    },
    onError: (error) => {
      if (!open.current) toast.error(error, "Заявка не отклонена");
    },
    onSettled: () => refreshIntents(client),
  });
}
