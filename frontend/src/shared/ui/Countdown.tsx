import { cn, formatDuration, secondsLeft, useNow } from "@/shared/lib";
import styles from "./Countdown.module.css";

const SOON_SECONDS = 60;

/** Раз в секунду перерисовывается только этот узел, а не весь список. */
export function Countdown({ until, inline = false }: { until: string; inline?: boolean }) {
  const left = secondsLeft(until, useNow());
  if (left === null) return null;
  const text = left > 0 ? `Осталось ${formatDuration(left * 1000)}` : "Срок истёк";
  return (
    <span role="timer" className={cn(left < SOON_SECONDS && styles.soon)}>
      {inline ? text.toLowerCase() : text}
    </span>
  );
}
