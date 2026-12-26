import { formatAmount, formatValue, lookup, plural, visibleLine } from "@/shared/lib";
import type { PolicyCondition, PolicyLimit } from "./types";

const FIELDS: Record<string, string> = {
  amount: "сумма",
  limit: "новый лимит",
  from_account: "счёт списания",
  to_account: "получатель",
  account: "счёт",
  customer_id: "клиент",
  destination: "адрес выгрузки",
  fields: "поля",
  tier: "уровень",
  memo: "назначение",
  email: "почта",
  phone: "телефон",
};

const VALUES: Record<string, string> = {
  email: "почта",
  phone: "телефон",
  name: "имя",
  notes: "заметки",
  id: "ID",
};

const COMPARISONS: Record<string, string> = {
  eq: "равно",
  ne: "не равно",
  gt: "больше",
  gte: "не меньше",
  lt: "меньше",
  lte: "не больше",
  matches: "подходит под шаблон",
};

function fieldName(field: string): string {
  return lookup(FIELDS, field) ?? visibleLine(field);
}

function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.map(valueText).join(", ");
  if (typeof value === "number") return formatAmount(value);
  if (typeof value === "string") return lookup(VALUES, value) ?? visibleLine(value);
  return formatValue(value);
}

/** «сумма больше 10 000», «получатель не из списка ACC-1001, ACC-1002». */
export function conditionText({ field, op, value }: PolicyCondition): string {
  const name = fieldName(field);
  const values = valueText(value);
  const single = Array.isArray(value) && value.length === 1;
  switch (op) {
    case "in":
      return single ? `${name} ${values}` : `${name} из списка ${values}`;
    case "not_in":
      return single ? `${name} не ${values}` : `${name} не из списка ${values}`;
    case "contains_any":
      return field === "fields" ? `среди полей есть ${values}` : `${name} содержит ${values}`;
    case "present":
      return `передано поле «${name}»`;
    default:
      return `${name} ${lookup(COMPARISONS, op) ?? op} ${values}`;
  }
}

const HOUR = 3600;

function windowText(seconds: number): string {
  if (seconds === HOUR) return "час";
  if (seconds % HOUR === 0) return `${seconds / HOUR} ч`;
  return seconds % 60 === 0 ? `${seconds / 60} мин` : `${seconds} с`;
}

/** «в сумме больше 4 000 за 24 ч», без поля — «чаще 5 раз за час». */
export function limitText(limit: PolicyLimit): string {
  const max = formatAmount(limit.max);
  const times = plural(Number(limit.max), "раза", "раз", "раз");
  const over = limit.field === null ? `чаще ${max} ${times}` : `в сумме больше ${max}`;
  const group = limit.group_by.map(fieldName).join(", ");
  return [
    `${over} за ${windowText(limit.window_seconds)}`,
    limit.per_agent && "на каждого агента",
    group && `отдельно для: ${group}`,
  ]
    .filter(Boolean)
    .join(", ");
}
