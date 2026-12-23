import { useQuery } from "@tanstack/react-query";
import { Biohazard } from "lucide-react";
import {
  connectorQueries,
  reversibilityLabel,
  simulationLabel,
  type Connector,
} from "@/entities/connector";
import { ChaosSelect } from "@/features/toggle-chaos";
import { cn } from "@/shared/lib";
import { Badge, EmptyState, ErrorState, Panel, Skeleton, StatusDot, Table } from "@/shared/ui";
import styles from "./ConnectorsGrid.module.css";

function ConnectorPanel({ connector }: { connector: Connector }) {
  return (
    <Panel
      flush
      title={
        <span className={styles.title}>
          <StatusDot tone={connector.healthy ? "allow" : "deny"} pulse={!connector.healthy} />
          {connector.name}
        </span>
      }
      hint={connector.healthy ? "доступен" : "не отвечает"}
    >
      <div className={styles.body}>
        <div className={styles.controls}>
          {connector.demo_controls ? (
            <>
              <ChaosSelect connector={connector} />
              <p className={styles.note}>
                Сбой включается в моке целевой системы: шлюз видит его как настоящий.
              </p>
            </>
          ) : (
            <p className={styles.note}>Демо-управление для этого коннектора выключено.</p>
          )}
        </div>
        <div className={styles.tables}>
          <div>
            <h3 className={styles.subhead}>Ресурсы для чтения</h3>
            <Table>
              <thead>
                <tr>
                  <th>Ресурс</th>
                  <th>Видит агент</th>
                  <th>Недоверенные поля</th>
                </tr>
              </thead>
              <tbody>
                {connector.resources.map((r) => (
                  <tr key={r.name}>
                    <td>
                      <div>{r.description}</div>
                      <div className={styles.mono}>
                        {connector.name}.{r.name}
                      </div>
                    </td>
                    <td>
                      <span className={styles.fields}>
                        {r.agent_fields.map((f) => (
                          <span
                            key={f}
                            className={cn(
                              styles.field,
                              r.untrusted_fields.includes(f) && styles.untrusted,
                            )}
                          >
                            {f}
                          </span>
                        ))}
                      </span>
                    </td>
                    <td>
                      {r.untrusted_fields.length ? (
                        <span className={styles.fields}>
                          {r.untrusted_fields.map((f) => (
                            <span key={f} className={cn(styles.field, styles.untrusted)}>
                              <Biohazard size={11} aria-hidden />
                              {f}
                            </span>
                          ))}
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
          <div>
            <h3 className={styles.subhead}>Действия</h3>
            <Table>
              <thead>
                <tr>
                  <th>Действие</th>
                  <th>Симуляция</th>
                  <th>Обратимость</th>
                </tr>
              </thead>
              <tbody>
                {connector.actions.map((a) => (
                  <tr key={a.name}>
                    <td>
                      <div>{a.description}</div>
                      <div className={styles.mono}>{a.name}</div>
                    </td>
                    <td>{simulationLabel(a.simulation)}</td>
                    <td>
                      <Badge tone={a.reversibility === "compensatable" ? "rollback" : "deny"}>
                        {reversibilityLabel(a.reversibility)}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
        </div>
      </div>
    </Panel>
  );
}

export function ConnectorsGrid() {
  const query = useQuery(connectorQueries.list());
  if (query.isPending)
    return (
      <Panel>
        <Skeleton lines={6} />
      </Panel>
    );
  if (query.isError)
    return (
      <Panel>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Panel>
    );
  if (query.data.length === 0)
    return (
      <Panel>
        <EmptyState title="Коннекторы не настроены" />
      </Panel>
    );
  return (
    <div className={styles.grid}>
      {query.data.map((connector) => (
        <ConnectorPanel key={connector.name} connector={connector} />
      ))}
    </div>
  );
}
