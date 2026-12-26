import { formatMoney, isRecord, plural, visibleLine } from "@/shared/lib";
import type { IntentStatus } from "./types";

export interface Party {
  id: string;
  /** Имя задаёт чужая система, поэтому показывается только вместе с ID. */
  name: string | null;
}

/** Слова для предложений: «этот перевод», «перевод», «об этом переводе», «перевод не одобрен». */
interface Words {
  thisOne: string;
  bare: string;
  about: string;
  notApproved: string;
}

export interface ActionDescription extends Words {
  known: boolean;
  /** «Перевод между счетами». */
  kind: string;
  /** «Перевод 300,00». */
  title: string;
  /** «с Operations на Vendor Sandbox». */
  detail: string | null;
  /** Продолжает «Одобрить …»: «перевод 300,00». */
  object: string;
  amount: string | null;
  parties: Party[];
  /** Параметры, уже показанные в сути. */
  covered: ReadonlySet<string>;
}

interface Preview {
  effects: {
    before: Record<string, unknown>;
    diff?: readonly { path: string; after: unknown }[];
  };
}

interface Context {
  names?: ReadonlyMap<string, string>;
  preview?: Preview | null;
  description?: string | null;
  /** Без него заявка считается ещё не исполненной. */
  status?: IntentStatus;
}

type Params = Record<string, unknown>;

const TRANSFER: Words = {
  thisOne: "этот перевод",
  bare: "перевод",
  about: "этом переводе",
  notApproved: "перевод не одобрен",
};
const LIMIT: Words = {
  thisOne: "это изменение лимита",
  bare: "изменение лимита",
  about: "этом изменении лимита",
  notApproved: "изменение лимита не одобрено",
};
const CLOSING: Words = {
  thisOne: "это закрытие",
  bare: "закрытие счёта",
  about: "этом закрытии",
  notApproved: "закрытие счёта не одобрено",
};
const UPDATE: Words = {
  thisOne: "это изменение",
  bare: "изменение клиента",
  about: "этом изменении",
  notApproved: "изменение клиента не одобрено",
};
const DELETION: Words = {
  thisOne: "это удаление",
  bare: "удаление клиента",
  about: "этом удалении",
  notApproved: "удаление клиента не одобрено",
};
const EXPORT: Words = {
  thisOne: "эту выгрузку",
  bare: "выгрузку",
  about: "этой выгрузке",
  notApproved: "выгрузка не одобрена",
};
const OTHER: Words = {
  thisOne: "это действие",
  bare: "действие",
  about: "этом действии",
  notApproved: "действие не одобрено",
};

const MAX_INLINE_ID = 40;

function textOf(params: Params, field: string): string | null {
  const value = params[field];
  return typeof value === "string" && value ? visibleLine(value) : null;
}

function moneyOf(params: Params, field: string): string | null {
  const value = params[field];
  return typeof value === "string" || typeof value === "number" ? formatMoney(value) : null;
}

function inline(id: string): string {
  if (id.length <= MAX_INLINE_ID) return id;
  return `${id.slice(0, 24)}…${id.slice(-12)}`;
}

function party(id: string, { names, preview }: Context): Party {
  const before = preview?.effects.before;
  const record = before && Object.hasOwn(before, id) ? before[id] : undefined;
  const known = isRecord(record) && typeof record.name === "string" ? record.name : names?.get(id);
  return { id, name: known ? visibleLine(known) || null : null };
}

export function partyText({ id, name }: Party): string {
  return name ? `${name}, ${id}` : id;
}

function transfer(params: Params, context: Context): ActionDescription | null {
  const amount = moneyOf(params, "amount");
  const from = textOf(params, "from_account");
  const to = textOf(params, "to_account");
  if (!amount || !from || !to) return null;
  const parties = [party(from, context), party(to, context)];
  const [source, target] = parties.map((p) => p.name ?? inline(p.id));
  return {
    ...TRANSFER,
    known: true,
    kind: "Перевод между счетами",
    title: `Перевод ${amount}`,
    detail: `с ${source} на ${target}`,
    object: `перевод ${amount}`,
    amount,
    parties,
    covered: new Set(["amount", "from_account", "to_account"]),
  };
}

function dailyLimit(params: Params, context: Context): ActionDescription | null {
  const amount = moneyOf(params, "limit");
  const account = textOf(params, "account");
  if (!amount || !account) return null;
  const target = party(account, context);
  return {
    ...LIMIT,
    known: true,
    kind: "Дневной лимит счёта",
    title: `Дневной лимит ${amount}`,
    detail: partyText(target),
    object: `лимит ${amount}`,
    amount,
    parties: [target],
    covered: new Set(["limit", "account"]),
  };
}

function single(field: string, title: string, noun: string, words: Words) {
  return (params: Params, context: Context): ActionDescription | null => {
    const id = textOf(params, field);
    if (!id) return null;
    const target = party(id, context);
    return {
      ...words,
      known: true,
      kind: title,
      title,
      detail: partyText(target),
      object: `${noun} ${inline(id)}`,
      amount: null,
      parties: [target],
      covered: new Set([field]),
    };
  };
}

function exportKind(status: IntentStatus = "pending_approval"): string {
  if (status === "executed") return "Данные ушли из CRM";
  return status === "pending_approval" || status === "approved"
    ? "Данные уйдут из CRM"
    : "Выгрузка данных из CRM";
}

function customerExport(params: Params, { preview, status }: Context): ActionDescription {
  const records = preview?.effects.diff?.find((item) => item.path === "records")?.after;
  const count =
    typeof records === "number"
      ? `, ${records} ${plural(records, "запись", "записи", "записей")}`
      : "";
  const destination = textOf(params, "destination");
  return {
    ...EXPORT,
    known: true,
    kind: exportKind(status),
    title: `Выгрузка клиентов${count}`,
    detail: destination && `в ${destination}`,
    object: "выгрузку клиентов",
    amount: null,
    parties: [],
    covered: new Set(),
  };
}

const ACTIONS: Record<string, (params: Params, context: Context) => ActionDescription | null> = {
  "bank.transfer": transfer,
  "bank.set_daily_limit": dailyLimit,
  "bank.close_account": single("account", "Закрытие счёта", "закрытие счёта", CLOSING),
  "crm.update_customer": single("customer_id", "Изменение клиента", "изменение клиента", UPDATE),
  "crm.delete_customer": single("customer_id", "Удаление клиента", "удаление клиента", DELETION),
  "crm.export_customers": customerExport,
};

/** Незнакомое действие и знакомое без нужных параметров показываются именем, без догадок. */
export function describeAction(
  action: string,
  params: Params,
  context: Context = {},
): ActionDescription {
  const build = Object.hasOwn(ACTIONS, action) ? ACTIONS[action] : undefined;
  const name = visibleLine(action);
  const description = context.description ? visibleLine(context.description) : null;
  return (
    build?.(params, context) ?? {
      ...OTHER,
      known: false,
      kind: description ?? "Действие",
      title: description ?? name,
      detail: description ? name : null,
      object: `действие ${inline(name)}`,
      amount: null,
      parties: [],
      covered: new Set(),
    }
  );
}
