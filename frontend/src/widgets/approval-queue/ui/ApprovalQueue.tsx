import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { describeAction, intentQueries, type Intent } from "@/entities/intent";
import { useResourceNames } from "@/entities/summary";
import { ApproveDialog } from "@/features/approve-intent";
import { RejectDialog } from "@/features/reject-intent";
import { routes } from "@/shared/config";
import { useMountedAt } from "@/shared/lib";
import {
  DamagedNotice,
  EmptyState,
  ErrorState,
  LinkButton,
  Panel,
  Skeleton,
  Stack,
} from "@/shared/ui";
import { useGhosts } from "../model/useGhosts";
import styles from "./ApprovalQueue.module.css";
import { QueueItem } from "./QueueItem";

const LIMIT = 50;
const EMPTY: Intent[] = [];

interface Opened {
  kind: "approve" | "reject";
  intent: Intent;
}

export function ApprovalQueue() {
  const query = useQuery(intentQueries.list({ status: ["pending_approval"], limit: LIMIT }));
  const connectors = useQuery(connectorQueries.list());
  const catalog = actionCatalog(connectors.data);
  const names = useResourceNames();
  const since = useMountedAt();
  const items = query.data?.items ?? EMPTY;
  const damaged = query.data?.damaged ?? [];
  const { rendered, leaving } = useGhosts(items);
  // Диалог выше списка: ни опрос, ни уход заявки из очереди его не закрывают.
  const [opened, setOpened] = useState<Opened | null>(null);

  function describe(intent: Intent) {
    return describeAction(intent.action, intent.params, {
      names,
      preview: intent.preview,
      description: catalog.get(intent.action)?.description,
    });
  }

  function dialog({ kind, intent }: Opened) {
    const props = {
      intent,
      current: items.find((item) => item.id === intent.id) ?? null,
      action: describe(intent),
      onClose: () => setOpened(null),
    };
    return kind === "approve" ? (
      <ApproveDialog
        {...props}
        names={names}
        onReject={() => setOpened({ kind: "reject", intent })}
      />
    ) : (
      <RejectDialog {...props} />
    );
  }

  return (
    <Stack>
      <DamagedNotice ids={damaged} />
      {query.isPending ? (
        <Panel>
          <Skeleton lines={6} />
        </Panel>
      ) : !query.data ? (
        <Panel>
          <ErrorState
            title="Заявки не загрузились"
            error={query.error}
            onRetry={() => void query.refetch()}
          />
        </Panel>
      ) : rendered.length === 0 && damaged.length === 0 ? (
        <Panel>
          <EmptyState
            title="Решать нечего"
            action={<LinkButton to={routes.agent}>Запустить сценарий</LinkButton>}
          >
            Заявка появится здесь, когда агенту понадобится человек.
          </EmptyState>
        </Panel>
      ) : (
        <ul className={styles.list} aria-label="Ждут решения">
          {rendered.map((intent) => (
            <li
              key={intent.id}
              className={styles.slot}
              data-leaving={leaving.has(intent.id)}
              inert={leaving.has(intent.id)}
            >
              <div className={styles.clip}>
                <QueueItem
                  intent={intent}
                  action={describe(intent)}
                  names={names}
                  since={since}
                  onApprove={() => setOpened({ kind: "approve", intent })}
                  onReject={() => setOpened({ kind: "reject", intent })}
                />
              </div>
            </li>
          ))}
          {query.data.next_cursor && (
            <li className={styles.rest}>
              Показаны последние {LIMIT}. Остальные появятся, когда решите эти.
            </li>
          )}
        </ul>
      )}
      {opened && dialog(opened)}
    </Stack>
  );
}
