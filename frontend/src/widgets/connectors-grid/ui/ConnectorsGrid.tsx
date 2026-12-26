import { useQuery } from "@tanstack/react-query";
import {
  connectorQueries,
  reversibilityLabel,
  simulationLabel,
  type Connector,
} from "@/entities/connector";
import { useSystemStates } from "@/entities/summary";
import { ChaosSelect } from "@/features/toggle-chaos";
import { cn } from "@/shared/lib";
import {
  EmptyState,
  ErrorState,
  Mono,
  Panel,
  Skeleton,
  StatusDot,
  Table,
  TapeMark,
} from "@/shared/ui";
import styles from "./ConnectorsGrid.module.css";

const NAMES = new Map([
  ["bank", "Банк"],
  ["crm", "CRM"],
]);

function Fields({ names, untrusted }: { names: readonly string[]; untrusted: readonly string[] }) {
  return (
    <ul className={styles.fields}>
      {names.map((name) => (
        <li key={name}>
          {untrusted.includes(name) && <TapeMark />}
          <Mono>{name}</Mono>
        </li>
      ))}
    </ul>
  );
}

function Resources({ connector }: { connector: Connector }) {
  return (
    <Table aria-label={`Что агент читает: ${connector.name}`}>
      <thead>
        <tr>
          <th>Что агент может прочитать</th>
          <th>Какие поля видит</th>
        </tr>
      </thead>
      <tbody>
        {connector.resources.map((resource) => (
          <tr key={resource.name}>
            <td>
              {resource.description}
              <div className={styles.muted}>
                <Mono>
                  {connector.name}.{resource.name}
                </Mono>
              </div>
            </td>
            <td>
              <Fields names={resource.agent_fields} untrusted={resource.untrusted_fields} />
              {resource.untrusted_fields.length > 0 && (
                <p className={styles.legend}>
                  <TapeMark />
                  Поле может заполнить посторонний. Прочитав его, агент дальше действует только с
                  согласия человека.
                </p>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function Actions({ connector }: { connector: Connector }) {
  return (
    <Table aria-label={`Что агент делает: ${connector.name}`}>
      <thead>
        <tr>
          <th>Что агент может попросить</th>
          <th>Как шлюз считает последствия</th>
          <th>Откат</th>
        </tr>
      </thead>
      <tbody>
        {connector.actions.map((action) => (
          <tr key={action.name}>
            <td>
              {action.description}
              <div className={styles.muted}>
                <Mono>{action.name}</Mono>
              </div>
            </td>
            <td>{simulationLabel(action.simulation, connector.name)}</td>
            <td className={cn(action.reversibility === "irreversible" && styles.irreversible)}>
              {reversibilityLabel(action.reversibility)}
            </td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function ConnectorPanel({ connector }: { connector: Connector }) {
  const { text, failed } = useSystemStates()(connector.name);
  return (
    <Panel
      flush
      title={NAMES.get(connector.name) ?? connector.name}
      hint={
        <span className={styles.health}>
          {failed && <StatusDot tone="deny" />}
          {text}
        </span>
      }
      actions={connector.demo_controls && <ChaosSelect connector={connector} />}
    >
      {connector.resources.length > 0 && <Resources connector={connector} />}
      <Actions connector={connector} />
    </Panel>
  );
}

export function ConnectorsGrid() {
  const query = useQuery(connectorQueries.list());
  if (!query.data?.length)
    return (
      <Panel flush>
        {query.isPending ? (
          <Skeleton lines={6} />
        ) : query.data ? (
          <EmptyState title="Коннекторы не настроены" />
        ) : (
          <ErrorState
            title="Коннекторы не загрузились"
            error={query.error}
            onRetry={() => void query.refetch()}
          />
        )}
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
