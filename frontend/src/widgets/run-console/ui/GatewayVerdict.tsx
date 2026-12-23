import { Link } from "react-router";
import type { GatewayOutcome } from "@/entities/agent-run";
import { EffectStamp, isEffect, RuleChips } from "@/entities/decision";
import { BindingCode, IntentStatusBadge, isIntentStatus } from "@/entities/intent";
import { isOperationStatus, OperationStatusBadge } from "@/entities/operation";
import { routes } from "@/shared/config";
import { Badge } from "@/shared/ui";
import styles from "./RunConsole.module.css";

export function GatewayVerdict({ outcome, fresh }: { outcome: GatewayOutcome; fresh: boolean }) {
  const effect = isEffect(outcome.effect) ? outcome.effect : null;
  const failed = outcome.http_status !== null && outcome.http_status >= 400;
  return (
    <>
      <div className={styles.verdict}>
        {effect ? (
          <EffectStamp effect={effect} fresh={fresh} />
        ) : outcome.http_status === null ? (
          outcome.error_code === "gateway_unavailable" ? (
            <Badge tone="unknown">Шлюз не ответил</Badge>
          ) : (
            <Badge>Отклонено рантаймом агента</Badge>
          )
        ) : failed ? (
          <Badge tone="deny">HTTP {outcome.http_status}</Badge>
        ) : (
          <Badge tone="allow">HTTP {outcome.http_status}</Badge>
        )}
        {outcome.error_code && <Badge tone="deny">{outcome.error_code}</Badge>}
        {isIntentStatus(outcome.intent_status) && (
          <IntentStatusBadge status={outcome.intent_status} />
        )}
        {isOperationStatus(outcome.operation_status) && (
          <OperationStatusBadge status={outcome.operation_status} />
        )}
        {outcome.binding_code && <BindingCode code={outcome.binding_code} />}
      </div>
      {outcome.rules.length > 0 && <RuleChips rules={outcome.rules} />}
      {outcome.intent_id && (
        <Link className={styles.label} to={routes.intent(outcome.intent_id)} viewTransition>
          Открыть заявку
        </Link>
      )}
    </>
  );
}
