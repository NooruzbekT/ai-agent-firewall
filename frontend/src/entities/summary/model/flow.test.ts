import { expect, it } from "vitest";
import { flowOf } from "./flow";

const sum = (lanes: { value: number }[]) => lanes.reduce((total, lane) => total + lane.value, 0);

it("раскладывает заявки по дорожкам без потерь", () => {
  const { total, lanes } = flowOf({
    executed: 2,
    executing: 1,
    failed: 3,
    cancelled: 1,
    denied: 4,
  });
  expect(total).toBe(11);
  expect(sum(lanes)).toBe(total);
  expect(lanes.find((lane) => lane.key === "rest")?.value).toBe(4);
});

it("незнакомый статус прибавляет к последней дорожке", () => {
  const { total, lanes } = flowOf({ executed: 1, constructor: 2, new_status: 3 });
  expect(sum(lanes)).toBe(total);
  expect(lanes.at(-1)).toMatchObject({ key: "rest", value: 5 });
});

it("всегда показывает основные дорожки, остальные — когда в них кто-то есть", () => {
  expect(flowOf({}).lanes.map((lane) => lane.key)).toEqual([
    "executed",
    "pending",
    "denied",
    "rejected",
    "rolled_back",
  ]);
});
