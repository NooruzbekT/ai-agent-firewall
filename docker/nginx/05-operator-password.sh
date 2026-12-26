#!/bin/sh
# Пароль — через stdin cryptpw: в аргументах процесса его показал бы ps.
set -eu
: "${OPERATOR_PASSWORD:?OPERATOR_PASSWORD is not set}"
umask 077
file=/etc/nginx/conf.d/operator.htpasswd
: > "$file"
# Формат записей проверил config-check.
printf '%s\n' "operator:$OPERATOR_PASSWORD${OPERATOR_PASSWORDS:+,$OPERATOR_PASSWORDS}" | tr ',' '\n' |
    while IFS=: read -r name password; do
        # Отдельным присваиванием: сбой подстановки внутри аргумента printf `set -e` не видит.
        hash=$(printf '%s' "$password" | cryptpw -m sha512 -P 0)
        [ -n "$hash" ] || { echo "operator password: cryptpw gave no hash" >&2; exit 1; }
        printf '%s:%s\n' "$name" "$hash" >> "$file"
    done
