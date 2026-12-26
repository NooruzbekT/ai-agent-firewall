import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { usePause } from "./usePause";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("держит паузу секунду после каждой смены значения", () => {
  const { result, rerender } = renderHook(({ value }) => usePause(value), {
    initialProps: { value: "pv_1" },
  });
  expect(result.current).toBe(false);

  rerender({ value: "pv_2" });
  act(() => void vi.advanceTimersByTime(900));
  rerender({ value: "pv_3" });
  act(() => void vi.advanceTimersByTime(900));
  expect(result.current).toBe(true);

  act(() => void vi.advanceTimersByTime(100));
  expect(result.current).toBe(false);
});
