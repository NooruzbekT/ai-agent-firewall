import { useMutation, useQueryClient } from "@tanstack/react-query";
import { intentQueries, putIntent, refreshIntents } from "@/entities/intent";
import { ApiError, gateway, unwrap } from "@/shared/api";
import { formatTime, useMounted } from "@/shared/lib";
import { toast } from "@/shared/ui";

interface Approval {
  id: string;
  /** Версия расчёта на экране: другую шлюз не одобрит. */
  version: string | null;
}

export function useApproveIntent() {
  const client = useQueryClient();
  const open = useMounted();

  return useMutation({
    mutationFn: ({ id, version }: Approval) =>
      unwrap(
        gateway.POST("/admin/intents/{intent_id}/approve", {
          params: { path: { intent_id: id } },
          body: { preview_version: version },
        }),
      ),
    meta: { silent: true },
    onSuccess: ({ intent }) => {
      toast.success(
        `Заявка ${intent.binding_code} одобрена`,
        [
          "Разрешение на одно исполнение",
          intent.expires_at && `до ${formatTime(intent.expires_at)}`,
        ]
          .filter(Boolean)
          .join(", "),
      );
      putIntent(client, intent);
      refreshIntents(client);
    },
    onError: async (error, { id }) => {
      if (!open.current) toast.error(error, "Заявка не одобрена");
      if (error instanceof ApiError && error.status === 409) {
        // Версии нового расчёта в ответе нет: до неё диалог предлагал бы одобрить старый.
        const fresh = await client
          .fetchQuery({ ...intentQueries.detail(id), staleTime: 0 })
          .catch(() => null);
        if (fresh) putIntent(client, fresh.intent);
      }
      refreshIntents(client);
    },
  });
}
