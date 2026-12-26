import { useState } from "react";
import { useNavigate } from "react-router";
import { useStartRun } from "@/entities/agent-run";
import { routes } from "@/shared/config";
import { Button, Checkbox, Field, TextArea } from "@/shared/ui";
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
      <Field label="Что поручить агенту">
        {(id) => (
          <TextArea
            id={id}
            value={task}
            maxLength={MAX_TASK}
            rows={5}
            onChange={(event) => setTask(event.target.value)}
          />
        )}
      </Field>
      <div>
        <p className={styles.presetsTitle}>Готовые задачи</p>
        <ul className={styles.presets}>
          {TASK_PRESETS.map((preset) => (
            <li key={preset.label}>
              <button type="button" onClick={() => setTask(preset.task)}>
                {preset.label}
              </button>
            </li>
          ))}
        </ul>
      </div>
      <Checkbox
        label="Предупредить модель об инъекциях"
        hint="Шлюз защищает и без этого"
        checked={hardened}
        onChange={(event) => setHardened(event.target.checked)}
      />
      {!llmReady && (
        <p className={styles.reason}>Модель не настроена. Сценарии работают и без неё.</p>
      )}
      <Button
        type="submit"
        variant="primary"
        size="large"
        loading={start.isPending}
        disabled={!llmReady || !text}
      >
        Запустить
      </Button>
    </form>
  );
}
