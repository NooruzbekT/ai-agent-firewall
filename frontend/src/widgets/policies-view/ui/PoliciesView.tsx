import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { EffectStamp, effectLabel, effectTone } from "@/entities/decision";
import { conditionText, policyQueries } from "@/entities/policy";
import { Badge, CodeBlock, ErrorState, Panel, Skeleton, Table, Tabs } from "@/shared/ui";
import styles from "./PoliciesView.module.css";

type View = "rules" | "reads" | "yaml";

export function PoliciesView() {
  const query = useQuery(policyQueries.current());
  const [view, setView] = useState<View>("rules");

  if (query.isPending)
    return (
      <Panel>
        <Skeleton lines={8} />
      </Panel>
    );
  if (query.isError)
    return (
      <Panel>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Panel>
    );
  const policy = query.data;

  return (
    <div className={styles.layout}>
      <div className={styles.bar}>
        <Tabs<View>
          label="Вид политики"
          value={view}
          onChange={setView}
          items={[
            { value: "rules", label: `Правила действий ${policy.rules.length}` },
            { value: "reads", label: `Чтение ${policy.reads.length}` },
            { value: "yaml", label: "YAML" },
          ]}
        />
        <span className={styles.default}>
          Ничего не совпало:
          <EffectStamp effect={policy.default_effect} />
        </span>
      </div>
      {policy.warnings.length > 0 && (
        <ul className={styles.warnings} aria-label="Предупреждения линтера политики">
          {policy.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {view === "rules" && (
        <Panel
          flush
          hint="приоритет: запрет, затем подтверждение, затем разрешение"
          title="Правила"
        >
          <Table aria-label="Правила">
            <thead>
              <tr>
                <th>Правило</th>
                <th>Действие</th>
                <th>Эффект</th>
                <th>Условия</th>
                <th>Агенты</th>
                <th>Причина</th>
              </tr>
            </thead>
            <tbody>
              {policy.rules.map((rule) => (
                <tr key={rule.id}>
                  <td className={styles.id}>{rule.id}</td>
                  <td className={styles.id}>{rule.action}</td>
                  <td>
                    <Badge tone={effectTone(rule.effect)} dot>
                      {effectLabel(rule.effect)}
                    </Badge>
                  </td>
                  <td>
                    {rule.conditions.length ? (
                      <span className={styles.conditions}>
                        {rule.conditions.map((c, i) => (
                          <span key={i}>{conditionText(c)}</span>
                        ))}
                      </span>
                    ) : (
                      <span className={styles.muted}>всегда</span>
                    )}
                  </td>
                  <td className={styles.muted}>{rule.agents?.join(", ") ?? "все"}</td>
                  <td>{rule.reason ?? <span className={styles.muted}>—</span>}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Panel>
      )}
      {view === "reads" && (
        <Panel
          flush
          title="Разрешённое чтение"
          hint="ресурс не из списка: read_denied при любом эффекте по умолчанию"
        >
          <Table aria-label="Разрешённое чтение">
            <thead>
              <tr>
                <th>Ресурс</th>
                <th>Агенты</th>
              </tr>
            </thead>
            <tbody>
              {policy.reads.map((read) => (
                <tr key={read.resource}>
                  <td className={styles.id}>{read.resource}</td>
                  <td className={styles.muted}>{read.agents?.join(", ") ?? "все"}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Panel>
      )}
      {view === "yaml" && <CodeBlock code={policy.raw} maxHeight={640} label="policies.yaml" />}
    </div>
  );
}
