import { expect, it } from "vitest";
import { mainReason, reasonTexts } from "./reason";

const TAINT = "taint:crm.customers.name,crm.customers.notes";
const TAINT_REASON = "Agent read untrusted data in this session: crm.customers.name";

const bank = { connector: "bank.transfer" };

it("называет отказ проверки, а не правило, которое разрешало", () => {
  const decision = {
    effect: "deny",
    matched_rules: ["transfer-allow", "shadow_failed"],
    reasons: ["Переводы своим разрешены", "Shadow execution failed: connector_unavailable"],
  };
  expect(mainReason(decision, bank)).toBe("Банк не ответил на проверку, поэтому шлюз не рискует");
});

it("сопоставляет причины с правилами с конца: у решения по умолчанию правила нет", () => {
  const decision = {
    effect: "deny",
    matched_rules: ["simulation"],
    reasons: [
      "No policy rule matched; default effect deny",
      "Simulation predicts failure: insufficient_funds",
    ],
  };
  expect(mainReason(decision, bank)).toBe("Действие не пройдёт: на счёте не хватает денег");
  expect(reasonTexts(decision)[0]).toBe("Для этого действия нет правила");
});

it("называет чужой текст причиной, только когда другой нет", () => {
  const only = {
    effect: "require_approval",
    matched_rules: ["transfer-allow", TAINT],
    reasons: ["Rule transfer-allow", TAINT_REASON],
  };
  expect(mainReason(only)).toBe("Агент читал чужой текст в CRM");
  expect(reasonTexts(only)).toEqual([]);
  const large = { ...only, reasons: ["Перевод больше 1 000", TAINT_REASON] };
  expect(mainReason(large)).toBe("Перевод больше 1\u00a0000");
});

it("не даёт сумме в причине перенестись посередине", () => {
  const decision = {
    effect: "require_approval",
    matched_rules: ["transfer-daily"],
    reasons: ["За 24 часа: уже 0, эта операция доведёт до 4 500 при лимите 4 000"],
  };
  expect(mainReason(decision)).toBe(
    "За 24 часа: уже 0, эта операция доведёт до 4\u00a0500 при лимите 4\u00a0000",
  );
});

it("показывает незнакомый код, а не догадку", () => {
  const decision = {
    effect: "deny",
    matched_rules: ["shadow_failed"],
    reasons: ["Shadow execution failed: constructor"],
  };
  expect(mainReason(decision)).toBe("Проверить последствия не удалось: код ошибки constructor");
});

it("одну и ту же причину двух правил показывает один раз", () => {
  const reason = "Изменение контактов клиента требует подтверждения";
  const decision = {
    effect: "require_approval",
    matched_rules: ["crm-email-needs-human", "crm-phone-needs-human"],
    reasons: [reason, reason],
  };
  expect(reasonTexts(decision)).toEqual([reason]);
});
