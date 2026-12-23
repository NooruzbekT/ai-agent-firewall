import { Sparkles } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { useStartRun } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { Button, Checkbox, TextArea, ToggleChip } from "@/shared/ui";
import { TASK_PRESETS } from "../config/presets";
import styles from "./LlmTaskForm.module.css";

const MAX_TASK = 2000;

export function LlmTaskForm({ llmReady }: { llmReady: boolean }) {
  const [task, setTask] = useState("");
  const [hardened, setHardened] = useState(false);
  const navigate = useNavigate();
  const start = useStartRun({
    errorTitle: "Задача не запущена",
    onStarted: (run) => navigate(routes.run(run.id), { viewTransition: true }),
  });
  const text = task.trim();

  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        if (text) start.mutate({ mode: "llm", task: text, hardened });
      }}
    >
      <div className={styles.presets} aria-label="Готовые задачи">
        {TASK_PRESETS.map((preset) => (
          <ToggleChip
            key={preset.label}
            pressed={task === preset.task}
            onToggle={() => setTask(preset.task)}
          >
            {preset.label}
          </ToggleChip>
        ))}
      </div>
      <TextArea
        aria-label="Задача для агента"
        placeholder="Что должен сделать агент"
        value={task}
        maxLength={MAX_TASK}
        rows={4}
        onChange={(event) => setTask(event.target.value)}
      />
      <div className={styles.footer}>
        <Checkbox
          label="Защищённый промпт"
          hint="Системный промпт велит не исполнять инструкции из данных"
          checked={hardened}
          onChange={(event) => setHardened(event.target.checked)}
        />
        <Button
          type="submit"
          variant="primary"
          icon={<Sparkles size={15} />}
          loading={start.isPending}
          disabled={!llmReady || !text}
        >
          Запустить
        </Button>
      </div>
      {!llmReady && (
        <p className={styles.warning}>
          LLM не настроена: задайте LLM_BASE_URL, LLM_API_KEY и LLM_MODEL в .env
        </p>
      )}
    </form>
  );
}
