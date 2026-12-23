import { ApiError, errorTitle } from "@/shared/api";

export interface ToastItem {
  id: number;
  tone: "deny" | "allow" | "neutral";
  title: string;
  detail?: string;
  code?: string;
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
  // Опрос раз в 2 с повторяет ту же ошибку: продлеваем видимый тост вместо нового.
  const same = items.find((i) => i.title === toast.title && i.code === toast.code);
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
  error(error: unknown, context?: string) {
    const title = context ?? errorTitle(error);
    if (error instanceof ApiError) {
      const detail = context ? `${errorTitle(error)}: ${error.message}` : error.message;
      show({ tone: "deny", title, detail, code: error.code });
    } else {
      show({ tone: "deny", title, detail: error instanceof Error ? error.message : undefined });
    }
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
