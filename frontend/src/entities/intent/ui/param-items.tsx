import { Mono, type KeyValueItem } from "@/shared/ui";
import { columnLabel, fieldValue, isCodeField, paramLabel } from "../model/fields";

const PERSONAL = new Set(["email", "phone"]);

function Columns({ columns }: { columns: unknown[] }) {
  return columns.map((column, i) => {
    const name = String(column);
    const label = columnLabel(name);
    return (
      <span key={i}>
        {i > 0 && ", "}
        {PERSONAL.has(name) ? <strong>{label}</strong> : label}
      </span>
    );
  });
}

/** Параметры, которых нет в сути заявки; незаданные (null) пропущены. */
export function paramItems(
  params: Record<string, unknown>,
  covered: ReadonlySet<string>,
): KeyValueItem[] {
  return Object.entries(params)
    .filter(([field, value]) => !covered.has(field) && value !== null)
    .map(([field, value]) => ({
      label: paramLabel(field),
      value:
        field === "fields" && Array.isArray(value) ? (
          <Columns columns={value} />
        ) : isCodeField(field) ? (
          <Mono>{fieldValue(field, value)}</Mono>
        ) : (
          fieldValue(field, value)
        ),
    }));
}
