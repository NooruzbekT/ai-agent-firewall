import { expect, it } from "vitest";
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
