import {
  formatMoment,
  formatMoney,
  formatValue,
  isRecord,
  lookup,
  visibleLine,
} from "@/shared/lib";

const PARAMS: Record<string, string> = {
  from_account: "Со счёта",
  to_account: "На счёт",
  amount: "Сумма",
  memo: "Назначение",
  account: "Счёт",
  limit: "Новый лимит",
  customer_id: "Клиент",
  name: "Имя",
  notes: "Заметки",
  email: "Почта",
  phone: "Телефон",
  tier: "Уровень",
  destination: "Куда",
  fields: "Какие поля",
  connector: "Система",
  resource: "Что читает",
  action: "Действие",
  reason: "Объяснение",
  intent_id: "Заявка",
  operation_id: "Операция",
  timeout: "Ждать, с",
};

const STATE: Record<string, string> = {
  balance: "баланс",
  spent_today: "потрачено сегодня",
  daily_limit: "дневной лимит",
  previous_limit: "прежний лимит",
  status: "состояние",
  deleted_at: "состояние",
  records: "число записей",
  fields: "какие поля",
  destination: "куда",
  name: "имя",
  notes: "заметки",
  email: "почта",
  phone: "телефон",
  tier: "уровень",
};

const COLUMNS: Record<string, string> = {
  id: "ID",
  name: "имя",
  notes: "заметки",
  email: "почта",
  phone: "телефон",
  tier: "уровень",
};

const WORDS: Record<string, Record<string, string>> = {
  tier: { standard: "Стандарт", gold: "Золото", platinum: "Платина" },
  status: { open: "открыт", closed: "закрыт" },
};

const EXECUTION_TIME = "<execution time>";
const HIDDEN_VALUE = "[hidden]";
const MONEY_FIELDS = new Set([
  "amount",
  "limit",
  "balance",
  "spent_today",
  "daily_limit",
  "previous_limit",
]);
const CODE_FIELDS = new Set([
  "from_account",
  "to_account",
  "account",
  "customer_id",
  "destination",
  "intent_id",
  "operation_id",
  "action",
]);

export function paramLabel(field: string): string {
  return lookup(PARAMS, field) ?? visibleLine(field);
}

export function stateLabel(field: string): string {
  return lookup(STATE, field) ?? visibleLine(field);
}

export function isStateField(field: string): boolean {
  return lookup(STATE, field) !== undefined;
}

export function columnLabel(column: string): string {
  return lookup(COLUMNS, column) ?? visibleLine(column);
}

/** Набирается моноширинным; незнакомый параметр тоже. */
export function isCodeField(field: string): boolean {
  return CODE_FIELDS.has(field) || lookup(PARAMS, field) === undefined;
}

export function fieldValue(field: string, value: unknown): string {
  if (value === HIDDEN_VALUE) return "скрыто от агента";
  if (field === "deleted_at") return deletion(value);
  if (value === null || value === undefined) return "нет";
  if (typeof value === "boolean") return value ? "да" : "нет";
  if (MONEY_FIELDS.has(field)) return formatMoney(value);
  if (field === "fields" && Array.isArray(value)) {
    return value.map((column) => columnLabel(String(column))).join(", ");
  }
  if (typeof value === "string") {
    const words = lookup(WORDS, field);
    return (words && lookup(words, value)) ?? visibleLine(value);
  }
  if (Array.isArray(value)) return value.map((item) => formatValue(item)).join(", ");
  if (isRecord(value)) {
    return Object.entries(value)
      .map(([key, item]) => `${stateLabel(key)}: ${fieldValue(key, item)}`)
      .join(", ");
  }
  return formatValue(value);
}

function deletion(value: unknown): string {
  if (value === null) return "активен";
  if (value === EXECUTION_TIME) return "удалён";
  if (typeof value !== "string") return "неизвестно";
  return `удалён в ${formatMoment(value)}`;
}
