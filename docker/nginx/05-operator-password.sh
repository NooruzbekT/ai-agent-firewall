#!/bin/sh
# Пароль оператора — в htpasswd (sha512-crypt) на tmpfs; в аргументы процесса он не попадает.
set -eu
: "${OPERATOR_PASSWORD:?OPERATOR_PASSWORD is not set}"
umask 077
# Отдельным присваиванием: сбой подстановки внутри аргумента printf `set -e` не видит.
hash=$(printf '%s' "$OPERATOR_PASSWORD" | cryptpw -m sha512 -P 0)
[ -n "$hash" ] || { echo "operator password: cryptpw gave no hash" >&2; exit 1; }
printf 'operator:%s\n' "$hash" > /etc/nginx/conf.d/operator.htpasswd
