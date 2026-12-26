import { isKeyOf } from "./dictionary";
import { visibleLine } from "./text";

export interface SystemWords {
  name: string;
  answered: string;
  refused: string;
  confirmed: string;
  sent: string;
  itself: string;
  /** Куда смотреть, если исход неизвестен. */
  check: string;
}

const SYSTEMS = {
  bank: {
    name: "Банк",
    answered: "ответил",
    refused: "отклонил",
    confirmed: "подтвердил",
    sent: "прислал",
    itself: "сам",
    check: "Проверьте счета в банке.",
  },
  crm: {
    name: "CRM",
    answered: "ответила",
    refused: "отклонила",
    confirmed: "подтвердила",
    sent: "прислала",
    itself: "сама",
    check: "Проверьте клиента в CRM.",
  },
} satisfies Record<string, SystemWords>;

/** Имя системы по коннектору или действию (`bank.transfer`) и глаголы в её роде. */
export function systemWords(source: string | null | undefined): SystemWords {
  const connector = source?.split(".")[0] ?? "";
  if (isKeyOf(SYSTEMS, connector)) return SYSTEMS[connector];
  const suffix = connector && ` ${visibleLine(connector)}`;
  return {
    ...SYSTEMS.crm,
    name: `Система${suffix}`,
    check: `Проверьте данные в системе${suffix}.`,
  };
}
