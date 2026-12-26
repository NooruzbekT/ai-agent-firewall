import { Square } from "lucide-react";
import { useCancelRun } from "@/entities/agent-run";
import { Button } from "@/shared/ui";

/** Ответ на остановку приходит раньше статуса `cancelled`: агент ещё отзывает заявки. */
export function StopRunButton({ runId }: { runId: string }) {
  const cancel = useCancelRun();
  const stopping = cancel.isPending || cancel.isSuccess;
  return (
    <Button
      size="small"
      icon={<Square size={12} aria-hidden />}
      loading={stopping}
      onClick={() => cancel.mutate(runId)}
    >
      {stopping ? "Останавливаем…" : "Остановить"}
    </Button>
  );
}
