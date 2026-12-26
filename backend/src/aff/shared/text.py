from __future__ import annotations

import unicodedata

# Управляющие, невидимые и bidi-символы: ими агент исказил бы карточку подтверждения (U+202E
# переворачивает текст, \x01 раздувает его и выталкивает поля за лимит).
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# Рисуются пустыми, хотя категория «видимая»: CGJ, заполнители хангыля и кхмерские гласные,
# монгольские и обычные селекторы вариантов, пустая брайлевская ячейка.
_BLANK = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164}
    | {0xFFA0, *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}
)


def is_hidden(ch: str) -> bool:
    return ord(ch) in _BLANK or unicodedata.category(ch) in _HIDDEN_CATEGORIES


def visible_text(value: str) -> str:
    if any(is_hidden(ch) for ch in value):
        raise ValueError("must not contain control or invisible characters")
    return value


def visible_line(value: str) -> str:
    """Свободный текст: переводы строк и прочие пробельные схлопываются в пробел, остальное
    невидимое отклоняется."""
    return visible_text(" ".join(value.split()))


def valid_unicode(value: str) -> str:
    """Непарные суррогаты (`"\\ud83d"` в JSON) не кодируются в UTF-8 и заменяются на U+FFFD."""
    return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
