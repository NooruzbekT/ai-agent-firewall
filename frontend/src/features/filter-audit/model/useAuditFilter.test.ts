import { expect, it } from "vitest";
import { parseSearch } from "./search";
import { parseAuditFilter, toQuery } from "./useAuditFilter";

it("keeps only known groups and events from the URL", () => {
  const state = parseAuditFilter(
    new URLSearchParams(
      "group=rollback&group=evil&event=auth_failed&event=nope&agent=%20demo-agent%20",
    ),
  );
  expect(state).toEqual({
    groups: ["rollback"],
    events: ["auth_failed"],
    agent: "demo-agent",
    intent: "",
  });
  expect(toQuery(state)).toEqual({
    event: ["auth_failed", "rollback_completed", "rollback_failed", "rollback_requested"],
    agent_id: "demo-agent",
  });
});

it("sends no filter when the URL has none", () => {
  expect(toQuery(parseAuditFilter(new URLSearchParams()))).toEqual({});
});

it("caps free text at the server filter limit", () => {
  const state = parseAuditFilter(new URLSearchParams({ intent: "x".repeat(500) }));
  expect(state.intent).toHaveLength(128);
});

it.each([
  ["int_01AB", { kind: "intent", id: "int_01AB" }],
  ["demo-agent", { kind: "agent", name: "demo-agent" }],
  ["", { kind: "agent", name: "" }],
  ["k1j9", { kind: "part", needle: "K1J9", maybeAgent: false }],
  ["…7M0XB", { kind: "part", needle: "7M0XB", maybeAgent: false }],
  ["planner", { kind: "part", needle: "PLANNER", maybeAgent: true }],
])("понимает поиск «%s»", (value, search) => {
  expect(parseSearch(value)).toEqual(search);
});
