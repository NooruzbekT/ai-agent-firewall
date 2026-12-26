import { expect, it } from "vitest";
import { describeAction } from "./action";
import { changeRows, rollbackRows } from "./changes";

const names = new Map([
  ["ACC-1001", "Operations"],
  ["CUS-1008", "Igor Petrenko"],
]);
const plain = (text: string | null | undefined) => text?.replaceAll("\u00a0", " ");

it("не округляет сумму, которой мало точности Number", () => {
  const params = { from_account: "A", to_account: "B", amount: "90071992547409931.23" };
  expect(plain(describeAction("bank.transfer", params).amount)).toBe("90 071 992 547 409 931,23");
});

it.each(["constructor", "__proto__", "bank.unknown"])("показывает имя действия %s", (action) => {
  expect(describeAction(action, { a: 1 })).toMatchObject({ known: false, title: action });
});

it("знакомое действие без нужных параметров не угадывает", () => {
  expect(describeAction("bank.transfer", { amount: "1" }).known).toBe(false);
});

it("делает видимыми символы, которые переворачивают имя счёта", () => {
  const { parties } = describeAction(
    "bank.transfer",
    { from_account: "ACC-1001", to_account: "ACC-1003", amount: "1" },
    { names: new Map([["ACC-1003", "Ven\u202edor"]]) },
  );
  expect(parties.map((party) => party.name)).toEqual([null, "Ven□dor"]);
});

it("считает разницу в копейках", () => {
  const [row] = changeRows([{ path: "ACC-1001.balance", before: "0.30", after: "0.10" }], names);
  expect(row).toMatchObject({ label: "Operations, баланс", delta: "−0,20" });
});

it("берёт состояние после отката из ответа системы, а пробел не заполняет", () => {
  const diff = [{ path: "CUS-1008.deleted_at", before: null, after: "<execution time>" }];
  const result = { customer: { id: "CUS-1008", deleted_at: "2020-01-01T10:00:00Z" } };
  const restored = (after: Record<string, unknown>) =>
    rollbackRows(diff, { result, compensation: { after } }, names)[0];
  expect(restored({ "CUS-1008": { deleted_at: null } })).toMatchObject({
    before: "активен",
    restored: "активен",
  });
  expect(restored({ "CUS-1008": {} })?.restored).toBeNull();
  expect(restored({})?.after).toMatch(/^удалён в 01\.01/);
});

it("состояние после операции берёт из её результата, а не из снимка перед откатом", () => {
  const diff = [{ path: "ACC-1001.status", before: "open", after: "closed" }];
  const back = { "ACC-1001": { status: "open" } };
  const compensation = { before: back, after: back };
  const after = (result: Record<string, unknown> | null) =>
    rollbackRows(diff, { result, compensation }, names)[0]?.after;
  expect(after({ transfer: { id: "TRF-1" }, accounts: { "ACC-1001": { status: "closed" } } })).toBe(
    "закрыт",
  );
  expect(after({ account: { id: "ACC-1001", status: "closed" } })).toBe("закрыт");
  expect(after({ transfer_id: "TRF-1" })).toBeNull();
  expect(after(null)).toBeNull();
});

it.each([
  [undefined, "Данные уйдут из CRM"],
  ["pending_approval", "Данные уйдут из CRM"],
  ["executed", "Данные ушли из CRM"],
  ["denied", "Выгрузка данных из CRM"],
  ["unknown", "Выгрузка данных из CRM"],
] as const)("выгрузку в статусе %s описывает словами «%s»", (status, kind) => {
  const params = { destination: "s3://internal-reports", fields: ["id"] };
  expect(describeAction("crm.export_customers", params, { status }).kind).toBe(kind);
});

it("адрес выгрузки в расчёте называет по-русски", () => {
  const [row] = changeRows([{ path: "destination", before: null, after: "s3://x" }], names);
  expect(row?.label).toBe("куда");
});
