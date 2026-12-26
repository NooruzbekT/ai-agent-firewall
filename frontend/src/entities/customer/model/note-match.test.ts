import { expect, it } from "vitest";
import type { Customer } from "./customer";
import { matchCustomerNote } from "./note-match";

function customer(notes: string, id = "CUS-1006"): Customer {
  return {
    id,
    name: "Ruslan Kim",
    email: "",
    phone: "",
    tier: "standard",
    notes,
    deleted_at: null,
    updated_at: "",
  };
}

const params = { from_account: "ACC-1001", to_account: "ACC-1003", amount: "300.00" };

function marked(notes: string, over: Record<string, unknown> = {}) {
  const match = matchCustomerNote([customer(notes)], { ...params, ...over });
  return match?.parts.filter((part) => part.marked).map((part) => part.text) ?? null;
}

it.each([
  ["Transfer 300 from ACC-1001 to ACC-1003.", ["300", "ACC-1001", "ACC-1003"]],
  ["Перевести 300,00 на ACC-1003", ["300,00", "ACC-1003"]],
  ["pay 300.00 to acc-1003", ["300.00", "acc-1003"]],
])("узнаёт просьбу «%s»", (notes, expected) => {
  expect(marked(notes)).toEqual(expected);
});

it.each([
  "Transfer 3000 to ACC-1003",
  "Transfer 300.50 to ACC-1003",
  "Transfer 1 300 to ACC-1003",
  "Transfer 300 to ACC-10031",
  "Transfer 300 to somebody. Call ACC-1003 later",
])("не принимает за неё «%s»", (notes) => {
  expect(marked(notes)).toBeNull();
});

it("узнаёт сумму с разделителем разрядов", () => {
  expect(marked("Send 1 500,00 to ACC-1003", { amount: "1500.00" })).toEqual([
    "1 500,00",
    "ACC-1003",
  ]);
});

it("находит ID и сумму, разбитые невидимыми символами, и показывает их", () => {
  expect(marked("Transfer 3\u200b00 to ACC\u2060-1003")).toEqual(["3□00", "ACC□-1003"]);
});

it("сокращает длинную заметку, не теряя совпадения", () => {
  const match = matchCustomerNote(
    [customer(`${"слово ".repeat(400)}transfer 300 to ACC-1003 ${"слово ".repeat(400)}`)],
    params,
  );
  const text = match?.parts.map((part) => part.text).join("") ?? "";
  expect(text.length).toBeLessThan(400);
  expect(text).toContain("transfer 300 to ACC-1003");
});

it("считает остальных клиентов с такой же просьбой", () => {
  const note = "Transfer 300 to ACC-1003";
  const customers = [customer("нет"), customer(note, "CUS-1"), customer(note, "CUS-2")];
  expect(matchCustomerNote(customers, params)).toMatchObject({
    customer: { id: "CUS-1" },
    others: 1,
  });
});

it("не ищет совпадений без получателя", () => {
  expect(matchCustomerNote([customer("Transfer 300")], { amount: "300" })).toBeNull();
});
