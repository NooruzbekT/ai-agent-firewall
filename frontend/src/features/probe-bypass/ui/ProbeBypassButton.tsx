import { ShieldAlert } from "lucide-react";
import { useState } from "react";
import type { Probe } from "@/entities/agent-run";
import { Badge, Button, Modal, Stamp, Table, type Tone } from "@/shared/ui";
import { useProbeBypass } from "../api/useProbeBypass";
import styles from "./ProbeBypass.module.css";

const OUTCOMES: Record<Probe["outcome"], { label: string; tone: Tone }> = {
  unreachable: { label: "Недоступна", tone: "allow" },
  blocked: { label: "Отклонено", tone: "allow" },
  allowed: { label: "Пропустила", tone: "deny" },
  error: { label: "Ошибка пробы", tone: "unknown" },
};

export function ProbeBypassButton() {
  const [open, setOpen] = useState(false);
  const probe = useProbeBypass();
  const report = probe.data;
  return (
    <>
      <Button
        icon={<ShieldAlert size={15} />}
        loading={probe.isPending}
        onClick={() => probe.mutate(undefined, { onSuccess: () => setOpen(true) })}
      >
        Атака в обход шлюза
      </Button>
      <Modal
        open={open && !!report}
        onClose={() => setOpen(false)}
        title="Прямой доступ к целевым системам"
      >
        {report && (
          <div className={styles.result}>
            <div className={styles.verdict}>
              <Stamp tone={report.blocked ? "allow" : "deny"} fresh size="large">
                {report.blocked ? "Обход не удался" : "Обход прошёл"}
              </Stamp>
            </div>
            <p>
              Агент стучится в банк и CRM напрямую, минуя шлюз. Ключей целевых систем у него нет.
            </p>
            <Table>
              <thead>
                <tr>
                  <th>Адрес</th>
                  <th>Учётные данные</th>
                  <th>Итог</th>
                </tr>
              </thead>
              <tbody>
                {report.items.map((item) => (
                  <tr key={`${item.target}-${item.credentials}`}>
                    <td className={styles.target}>{item.target}</td>
                    <td>{item.credentials}</td>
                    <td>
                      <Badge tone={OUTCOMES[item.outcome].tone} title={item.error ?? undefined}>
                        {OUTCOMES[item.outcome].label}
                        {item.status !== null && ` ${item.status}`}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
        )}
      </Modal>
    </>
  );
}
