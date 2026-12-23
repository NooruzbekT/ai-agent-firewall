import { expect, it } from "vitest";
import { step } from "../../../../test/fixtures";
import { groupSteps } from "./steps";

it("pairs a call with the next result of the same tool", () => {
  const items = groupSteps([
    step({ n: 1, kind: "thought", text: "plan" }),
    step({ n: 2, kind: "tool_call", tool: "read" }),
    step({ n: 3, kind: "tool_result", tool: "read" }),
    step({ n: 4, kind: "tool_call", tool: "preview_operation" }),
    step({ n: 5, kind: "tool_result", tool: "other" }),
    step({ n: 6, kind: "check", ok: true }),
  ]);
  expect(items.map((i) => [i.kind, i.key])).toEqual([
    ["note", 1],
    ["call", 2],
    ["call", 4],
    ["note", 5],
    ["check", 6],
  ]);
  const [, read, preview] = items;
  expect(read?.kind === "call" && read.result?.n).toBe(3);
  expect(preview?.kind === "call" && preview.result).toBeNull();
});
