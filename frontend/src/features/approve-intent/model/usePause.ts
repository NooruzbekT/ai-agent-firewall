import { useEffect, useState } from "react";

const READ_MS = 1_000;

/**
 * true — значение только что сменилось. Расчёт обновляется под курсором: без паузы щелчок,
 * начатый по прежнему расчёту, одобрил бы новый.
 */
export function usePause(value: string): boolean {
  const [seen, setSeen] = useState(value);
  useEffect(() => {
    if (seen === value) return;
    const timer = window.setTimeout(() => setSeen(value), READ_MS);
    return () => window.clearTimeout(timer);
  }, [seen, value]);
  return seen !== value;
}
