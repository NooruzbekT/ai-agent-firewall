// Управляющие, bidi, нулевой ширины и пустые по виду: не уже, чем `is_hidden` в шлюзе.
const HIDDEN = /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}\u2800]/u;
const HIDDEN_ALL = new RegExp(HIDDEN.source, "gu");
const MARK = /\p{M}/u;
// Больше двух знаков над буквой подряд рисуют поверх соседних строк.
const MAX_MARKS = 2;
const HIDDEN_SIGN = "□";

export function isHiddenChar(char: string): boolean {
  return HIDDEN.test(char);
}

/** Чужой текст без символов, которые прячут или переворачивают значения: на их месте «□». */
export function visibleText(value: string): string {
  let out = "";
  let marks = 0;
  for (const char of value.normalize("NFC").replace(/\r\n?/g, "\n")) {
    marks = MARK.test(char) ? marks + 1 : 0;
    if (char === "\n" || char === "\t" || (!isHiddenChar(char) && marks <= MAX_MARKS)) out += char;
    else if (!out.endsWith(HIDDEN_SIGN)) out += HIDDEN_SIGN;
  }
  return out;
}

export function visibleLine(value: string): string {
  return visibleText(value.replace(/\s+/g, " ").trim());
}

/** JSON остаётся разбираемым: невидимое записано как \uXXXX. */
export function escapeHidden(json: string): string {
  return json.replace(HIDDEN_ALL, (char) =>
    char === "\n"
      ? char
      : Array.from(
          { length: char.length },
          (_, i) => `\\u${char.charCodeAt(i).toString(16).padStart(4, "0")}`,
        ).join(""),
  );
}
