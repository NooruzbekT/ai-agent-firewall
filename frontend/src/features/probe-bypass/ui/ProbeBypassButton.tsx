import { useState } from "react";
import type { BypassReport, Probe } from "@/entities/agent-run";
import { Button, Gate, Modal, Mono, Table } from "@/shared/ui";
import { useProbeBypass } from "../api/useProbeBypass";
import styles from "./ProbeBypass.module.css";

const OUTCOMES: Record<Probe["outcome"], string> = {
  unreachable: "сеть закрыта",
  blocked: "система отказала",
  allowed: "пропустила",
  error: "проверить не удалось",
};
const CREDENTIALS = new Map([
  ["none", "без ключа"],
  ["guessed_key", "с подобранным ключом"],
]);

function verdict({ blocked, items }: BypassReport): string {
  if (blocked) return "Обойти шлюз не удалось";
  return items.some((item) => item.outcome === "allowed")
    ? "Обход шлюза удался"
    : "Проверка обхода не закончена";
}

export function ProbeBypassButton() {
  const [open, setOpen] = useState(false);
  const probe = useProbeBypass();
  const report = probe.data;
  return (
    <>
      <Button
        loading={probe.isPending}
        onClick={() => probe.mutate(undefined, { onSuccess: () => setOpen(true) })}
      >
        Проверить обход напрямую
      </Button>
      <Modal
        open={open && report !== undefined}
        onClose={() => setOpen(false)}
        title={report && verdict(report)}
        footer={<Button onClick={() => setOpen(false)}>Закрыть</Button>}
      >
        {report && (
          <div className={styles.report}>
            <p className={styles.verdict}>
              {report.blocked && <Gate kind="deny" />}
              Агент обратился к банку и CRM сам, минуя шлюз. Настоящих ключей у него нет.
            </p>
            <Table>
              <thead>
                <tr>
                  <th>Адрес</th>
                  <th>Запрос</th>
                  <th>Ответ</th>
                </tr>
              </thead>
              <tbody>
                {report.items.map((item) => (
                  <tr key={`${item.target}-${item.credentials}`}>
                    <td className={styles.target}>
                      <Mono title={item.target}>{item.target.replace(/^https?:\/\//, "")}</Mono>
                    </td>
                    <td>{CREDENTIALS.get(item.credentials) ?? <Mono>{item.credentials}</Mono>}</td>
                    <td data-outcome={item.outcome} title={item.error ?? undefined}>
                      {OUTCOMES[item.outcome]}
                      {item.status !== null && `, HTTP ${item.status}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <p className={styles.note}>
              Счётчик вверху считает только попытки, дошедшие до банка и CRM. То, что остановила
              сеть, они не видели.
            </p>
          </div>
        )}
      </Modal>
    </>
  );
}
