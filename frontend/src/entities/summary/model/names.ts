import { isRecord } from "@/shared/lib";
import type { Summary } from "./types";

export type ResourceNames = ReadonlyMap<string, string>;

export const NO_NAMES: ResourceNames = new Map();

/** Упавшая система имён не присылает, поэтому прежние остаются. Без новых ссылка не меняется. */
export function mergeNames(known: ResourceNames, resources: Summary["resources"]): ResourceNames {
  const names = new Map(known);
  for (const { data } of resources) {
    if (!Array.isArray(data?.items)) continue;
    for (const item of data.items.filter(isRecord)) {
      if (typeof item.id === "string" && typeof item.name === "string") {
        names.set(item.id, item.name);
      }
    }
  }
  const same =
    names.size === known.size && [...names].every(([id, name]) => known.get(id) === name);
  return same ? known : names;
}
