import { Play } from "lucide-react";
import { useNavigate } from "react-router";
import { useStartRun } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { Button } from "@/shared/ui";

interface Props {
  name: string;
  title: string;
  disabled?: boolean;
}

export function RunScenarioButton({ name, title, disabled }: Props) {
  const navigate = useNavigate();
  const start = useStartRun({
    errorTitle: "Сценарий не запущен",
    onStarted: (run) => navigate(routes.run(run.id), { viewTransition: true }),
  });
  return (
    <Button
      size="small"
      iconOnly
      icon={<Play size={13} aria-hidden />}
      loading={start.isPending}
      disabled={disabled}
      aria-label={`Запустить: ${title}`}
      title="Запустить"
      onClick={() => start.mutate({ mode: "scenario", name, hardened: false })}
    />
  );
}
