import { toolTitle, type RunStep } from "@/entities/agent-run";
import { describeAction } from "@/entities/intent";
import { isRecord } from "@/shared/lib";
import type { ReplyContext } from "./reply";
import { sameParams, type KnownIntent } from "./rows";

export interface CallContext extends ReplyContext {
  names: ReadonlyMap<string, string>;
  descriptions: ReadonlyMap<string, string>;
  known: ReadonlyMap<string, KnownIntent>;
}

export interface CallText {
  /** null — инструмент незнаком: показываются имя и параметры как есть. */
  title: string | null;
  detail: string | null;
}

export function callText({ tool, args }: RunStep, context: CallContext): CallText {
  const { action, params } = args ?? {};
  const intent = context.known.get(typeof args?.intent_id === "string" ? args.intent_id : "");
  const described =
    typeof action === "string"
      ? describeAction(action, isRecord(params) ? params : {}, {
          names: context.names,
          description: context.descriptions.get(action),
        })
      : null;

  if (tool === "preview_operation" && described) return described;
  if (tool === "execute_operation" && described) {
    const same = isRecord(params) && intent?.action === action;
    if (intent && same && sameParams(intent.params, params))
      return {
        title: `Исполнить ${described.thisOne}${intent.denied ? " всё равно" : ""}`,
        detail: null,
      };
    return { title: `Исполнить ${described.object}`, detail: described.detail };
  }
  if (tool === "cancel_intent" && intent?.code)
    return { title: `Отозвать заявку ${intent.code}`, detail: null };
  return { title: tool ? toolTitle(tool, args) : null, detail: null };
}
