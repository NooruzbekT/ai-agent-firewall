import { errorReason, errorTitle } from "@/shared/api";

export interface ToastItem {
  id: number;
  tone: "deny" | "allow" | "neutral";
  title: string;
  detail?: string;
}

type Listener = () => void;

const LIFETIME_MS = { deny: 7000, allow: 3500, neutral: 4500 } as const;

let items: ToastItem[] = [];
let nextId = 1;
const timers = new Map<number, number>();
const listeners = new Set<Listener>();

function emit() {
  for (const listener of listeners) listener();
}

function schedule(item: ToastItem) {
  window.clearTimeout(timers.get(item.id));
  timers.set(
    item.id,
    window.setTimeout(() => dismiss(item.id), LIFETIME_MS[item.tone]),
  );
}

export function dismiss(id: number) {
  window.clearTimeout(timers.get(id));
  timers.delete(id);
  items = items.filter((item) => item.id !== id);
  emit();
}

function show(toast: Omit<ToastItem, "id">) {
  // Повтор того же сообщения продлевает видимый тост.
  const same = items.find((i) => i.title === toast.title && i.detail === toast.detail);
  if (same) {
    schedule(same);
    return;
  }
  const item = { ...toast, id: nextId++ };
  items = [...items.slice(-3), item];
  schedule(item);
  emit();
}

export const toast = {
  success(title: string, detail?: string) {
    show({ tone: "allow", title, detail });
  },
  info(title: string, detail?: string) {
    show({ tone: "neutral", title, detail });
  },
  failure(title: string, detail?: string) {
    show({ tone: "deny", title, detail });
  },
  error(error: unknown, context?: string) {
    const title = context ?? errorTitle(error);
    const detail = errorReason(error);
    show({ tone: "deny", title, ...(detail !== title && { detail }) });
  },
};

export function subscribe(listener: Listener) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function snapshot(): ToastItem[] {
  return items;
}
