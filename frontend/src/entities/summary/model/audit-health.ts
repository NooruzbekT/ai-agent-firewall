import { formatHourMinute } from "@/shared/lib";
import type { Tone } from "@/shared/ui";
import type { Summary } from "./types";

type Audit = Pick<Summary, "audit_valid" | "audit_problem" | "audit_verified_at">;

export function auditHealth({ audit_valid, audit_problem, audit_verified_at }: Audit): {
  tone: Tone;
  title: string;
  detail: string | null;
} {
  if (audit_problem === "not_confirmed")
    return { tone: "approval", title: "Журнал не проверен", detail: "проверка не завершилась" };
  if (!audit_valid) return { tone: "deny", title: "Журнал повреждён", detail: null };
  if (!audit_verified_at)
    return {
      tone: "neutral",
      title: "Журнал ещё не проверен целиком",
      detail: "новые записи целы",
    };
  return {
    tone: "allow",
    title: "Журнал цел",
    detail: `проверен целиком в ${formatHourMinute(audit_verified_at)}`,
  };
}
