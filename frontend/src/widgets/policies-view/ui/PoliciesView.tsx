import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { effectLabel } from "@/entities/decision";
import { riskWord } from "@/shared/lib";
import { policyQueries, type Policy } from "@/entities/policy";
import {
  CodeBlock,
  CopyButton,
  EmptyState,
  ErrorState,
  Mono,
  Notice,
  Panel,
  Skeleton,
  Table,
  Tabs,
} from "@/shared/ui";
import styles from "./PoliciesView.module.css";
import { RulesTable } from "./RulesTable";

const VIEWS = ["rules", "reads", "yaml"] as const;
type View = (typeof VIEWS)[number];

function Facts({ policy }: { policy: Policy }) {
  return (
    <ul className={styles.facts} aria-label="О политике">
      <li>Ничего не совпало: {effectLabel(policy.default_effect).toLowerCase()}</li>
      {policy.human_from_risk && (
        <li>
          При риске «{riskWord(policy.human_from_risk)}»
          {policy.human_from_risk !== "critical" && " и выше"} всегда решает человек
        </li>
      )}
      <li>
        Отпечаток <Mono title={policy.sha256}>{policy.sha256.slice(0, 8)}</Mono>
        <CopyButton text={policy.sha256} label="Скопировать отпечаток целиком" />
      </li>
    </ul>
  );
}

function ReadsTable({ reads }: { reads: Policy["reads"] }) {
  if (reads.length === 0)
    return <EmptyState title="Читать нельзя ничего">Ни один ресурс не разрешён.</EmptyState>;
  return (
    <Table aria-label="Разрешённое чтение">
      <thead>
        <tr>
          <th>Что можно прочитать</th>
          <th>Кому</th>
        </tr>
      </thead>
      <tbody>
        {reads.map((read) => (
          <tr key={read.resource}>
            <td>
              <Mono>{read.resource}</Mono>
            </td>
            <td>{read.agents?.join(", ") ?? "всем агентам"}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

export function PoliciesView() {
  const query = useQuery(policyQueries.current());
  const [params, setParams] = useSearchParams();
  const view = VIEWS.find((value) => value === params.get("view")) ?? "rules";
  const policy = query.data;

  function show(next: View) {
    setParams(next === "rules" ? {} : { view: next }, { replace: true });
  }

  if (!policy)
    return (
      <Panel flush>
        {query.isPending ? (
          <Skeleton lines={8} />
        ) : (
          <ErrorState
            title="Политика не загрузилась"
            error={query.error}
            onRetry={() => void query.refetch()}
          />
        )}
      </Panel>
    );

  return (
    <div className={styles.layout}>
      <div className={styles.bar}>
        <Tabs<View>
          label="Вид политики"
          value={view}
          onChange={show}
          items={[
            { value: "rules", label: `Правила, ${policy.rules.length}` },
            { value: "reads", label: `Чтение, ${policy.reads.length}` },
            { value: "yaml", label: "YAML" },
          ]}
        />
        <Facts policy={policy} />
      </div>
      {policy.warnings.length > 0 && (
        <Notice tone="caution" title="В политике есть спорные места">
          <ul className={styles.warnings}>
            {policy.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </Notice>
      )}
      {view === "yaml" ? (
        <CodeBlock code={policy.raw} maxHeight={640} label="policies.yaml" />
      ) : (
        <Panel flush aria-label={view === "rules" ? "Правила" : "Чтение"}>
          {view === "rules" ? (
            <RulesTable rules={policy.rules} />
          ) : (
            <ReadsTable reads={policy.reads} />
          )}
        </Panel>
      )}
    </div>
  );
}
