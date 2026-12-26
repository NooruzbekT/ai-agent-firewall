import { useQuery } from "@tanstack/react-query";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { effectLabel, effectTone } from "@/entities/decision";
import { conditionText, limitText, type PolicyRule } from "@/entities/policy";
import { cn } from "@/shared/lib";
import { EmptyState, Mono, Table } from "@/shared/ui";
import { byStrength } from "../model/order";
import styles from "./PoliciesView.module.css";

function when(rule: PolicyRule): string[] {
  return [...rule.conditions.map(conditionText), ...(rule.limit ? [limitText(rule.limit)] : [])];
}

export function RulesTable({ rules }: { rules: readonly PolicyRule[] }) {
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const perAgent = rules.some((rule) => rule.agents !== null);
  if (rules.length === 0) return <EmptyState title="Правил нет" />;
  return (
    <Table aria-label="Правила" className={styles.table}>
      <thead>
        <tr>
          <th>Решение</th>
          <th>Действие</th>
          <th>Когда</th>
          <th>Что видит оператор</th>
          {perAgent && <th>Агенты</th>}
          <th>ID правила</th>
        </tr>
      </thead>
      <tbody>
        {byStrength(rules).map((rule) => {
          const conditions = when(rule);
          const description = catalog.get(rule.action)?.description;
          return (
            <tr key={rule.id}>
              <td className={cn(styles.effect, styles[effectTone(rule.effect)])}>
                {effectLabel(rule.effect)}
              </td>
              <td>
                {description ?? <Mono>{rule.action}</Mono>}
                {description && (
                  <div className={styles.muted}>
                    <Mono>{rule.action}</Mono>
                  </div>
                )}
              </td>
              <td>
                {conditions.length ? (
                  conditions.map((text) => <div key={text}>{text}</div>)
                ) : (
                  <span className={styles.muted}>всегда</span>
                )}
              </td>
              <td>{rule.reason ?? <span className={styles.muted}>без пояснения</span>}</td>
              {perAgent && <td>{rule.agents?.join(", ") ?? "все"}</td>}
              <td className={styles.muted}>
                <Mono>{rule.id}</Mono>
              </td>
            </tr>
          );
        })}
      </tbody>
    </Table>
  );
}
