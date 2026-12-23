import { Play } from "lucide-react";
import { useNavigate } from "react-router";
import { useStartRun } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { Button } from "@/shared/ui";

export function RunScenarioButton({ name, disabled }: { name: string; disabled?: boolean }) {
  const navigate = useNavigate();
  const start = useStartRun({
    errorTitle: "Сценарий не запущен",
    onStarted: (run) => navigate(routes.run(run.id), { viewTransition: true }),
  });
  return (
    <Button
      size="small"
      icon={<Play size={13} />}
      loading={start.isPending}
      disabled={disabled}
      aria-label={`Запустить сценарий ${name}`}
      onClick={() => start.mutate({ mode: "scenario", name, hardened: false })}
    >
      Запустить
    </Button>
  );
}
