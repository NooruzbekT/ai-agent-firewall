from __future__ import annotations

import re

_QUANTIFIER = re.compile(r"\*|\+|\{(\d*)(,(\d*))?\}")


def _repeat_at(pattern: str, i: int) -> tuple[bool, int]:
    """(повтор больше одного раза, длина токена) для квантификатора с позиции `i`."""
    match = _QUANTIFIER.match(pattern, i)
    if match is None:
        return False, 0
    token = match.group(0)
    if token in {"*", "+"}:
        return True, 1
    low, comma, high = match.group(1), match.group(2), match.group(3)
    if not low and not comma:
        return False, 0
    if comma is None:
        return int(low) > 1, len(token)
    return (not high or int(high) > 1), len(token)


def _skip_class(pattern: str, i: int) -> int:
    j = i + 1
    if j < len(pattern) and pattern[j] == "^":
        j += 1
    if j < len(pattern) and pattern[j] == "]":
        j += 1
    while j < len(pattern) and pattern[j] != "]":
        j += 2 if pattern[j] == "\\" else 1
    return j + 1


def has_nested_quantifier(pattern: str) -> bool:
    """Повторяемая группа, внутри которой есть повтор: `(a+)+`, `(\\w+\\s?)*`.

    В `re` такие дают экспоненциальный backtracking. Пересекающиеся альтернативы вроде `(a|a)*`
    не ловятся: политики пишет админ, проверка только от классической ошибки.
    """
    stack = [False]
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            i += 2
            continue
        if char == "[":
            i = _skip_class(pattern, i)
            continue
        if char == "(":
            stack.append(False)
            i += 1
            continue
        if char == ")" and len(stack) > 1:
            inner = stack.pop()
            repeats, size = _repeat_at(pattern, i + 1)
            if inner and repeats:
                return True
            stack[-1] = stack[-1] or inner or repeats
            i += 1 + size
            continue
        repeats, size = _repeat_at(pattern, i)
        if repeats:
            stack[-1] = True
            i += size
            continue
        i += 1
    return False
