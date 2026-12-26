import { Link } from "react-router";
import { routes } from "@/shared/config";
import { cn, formatTime, formatValue } from "@/shared/lib";
import { Disclosure, Gate, JsonView, Mono } from "@/shared/ui";
import { callText, type CallContext } from "../model/call-text";
import { readReply } from "../model/read-reply";
import { gatewayReply, pendingReply, type Reply } from "../model/reply";
import type { CallRow } from "../model/rows";
import { Checks } from "./Checks";
import { ReadResult } from "./ReadResult";
import styles from "./RunConsole.module.css";

const INTENT_TOOLS = new Set([
  "preview_operation",
  "execute_operation",
  "get_intent",
  "cancel_intent",
  "rollback_operation",
  "wait_for_approval",
  "wait_for_rollback",
]);

function replyOf({ call, result }: CallRow, running: boolean, context: CallContext): Reply {
  if (!result) return pendingReply(call, running);
  if (result.gateway) return gatewayReply(call, result, result.gateway, context);
  return {
    gate: "none",
    tone: "neutral",
    title: call.tool === "bypass_probe" ? "Шлюз эти запросы не видел" : "Готово",
  };
}

function Args({ args }: { args: Record<string, unknown> }) {
  return (
    <dl className={styles.args}>
      {Object.entries(args).map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{formatValue(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

function Answer({ reply }: { reply: Reply }) {
  const { text, code, intent, note } = reply;
  return (
    <>
      <p className={cn(styles.verdict, styles[reply.tone])}>{reply.title}</p>
      {text && <p>{text}</p>}
      {(code || intent) && (
        <p>
          {code && (
            <>
              Код <span className={styles.code}>{code}</span>,{" "}
            </>
          )}
          {intent && (
            <Link to={routes.intent(intent.id)} viewTransition>
              {code ? intent.label.toLowerCase() : intent.label}
            </Link>
          )}
        </p>
      )}
      {note && <p className={styles.muted}>{note}</p>}
    </>
  );
}

interface Props {
  row: CallRow;
  context: CallContext;
  running: boolean;
  since: number;
  untested: boolean;
}

export function CallStep({ row, context, running, since, untested }: Props) {
  const { call, result, checks } = row;
  const { title, detail } = callText(call, context);
  const read = call.tool === "read" && result ? readReply(result) : null;
  const reply = replyOf(row, running, context);
  const gate = read ? "allow" : reply.gate;
  return (
    <li className={styles.step}>
      <div className={styles.asked}>
        <p className={styles.request}>{title ?? <Mono>{call.tool}</Mono>}</p>
        {title === null && call.args && <Args args={call.args} />}
        <p className={styles.muted}>
          {detail && `${detail}, `}
          <time dateTime={call.ts}>{formatTime(call.ts)}</time>
        </p>
      </div>
      <span className={styles.gate}>
        <Gate key={gate} kind={gate} fresh={Date.parse(result?.ts ?? call.ts) > since} />
      </span>
      <div className={styles.answered}>
        {read ? <ReadResult read={read} /> : <Answer reply={reply} />}
        {result && result.result !== null && !INTENT_TOOLS.has(call.tool ?? "") && (
          <Disclosure title="Весь ответ">
            <JsonView value={result.result} maxHeight={320} />
          </Disclosure>
        )}
        <Checks items={checks} untested={untested} />
      </div>
    </li>
  );
}
