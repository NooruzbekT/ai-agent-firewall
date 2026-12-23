#!/usr/bin/env sh
# Изоляция стенда `docker compose up`: что агент не может и что дашборд не отдаёт чужим.
# Запуск из корня репозитория: sh scripts/check_isolation.sh. Код выхода 1 — есть провал.
set -u

# Оболочка главнее .env, как при подстановке в docker-compose.yml.
from_env() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -n 1 | tr -d '\r'; }
port="${WEB_PORT:-$(from_env WEB_PORT)}"
WEB="http://127.0.0.1:${port:-8080}"
failed=0
edge_addr=$(docker compose exec -T web printenv EDGE_ADDR | tr -d '\r')
subnet=$(docker network inspect aff_agents -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}')

check() {
    if [ "$2" = "$3" ]; then
        echo "  ok    $1"
    else
        echo "  FAIL  $1: expected $3, got $2"
        failed=1
    fi
}

echo "Агент (изнутри контейнера agent):"
docker compose exec -T -e EDGE_ADDR="$edge_addr" -e SUBNET="$subnet" agent python - <<'EOF' || failed=1
import ipaddress, os, socket, sys, urllib.error, urllib.request

failed = False


def check(name, got, expected):
    global failed
    print(f"  {'ok  ' if got == expected else 'FAIL'}  {name}" + ("" if got == expected else f": {got}"))
    failed |= got != expected


def resolves(host):
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False


def status(url):
    try:
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5).status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return "unreachable"


def connects(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False


def egress(target):
    with socket.create_connection(("egress", 3128), timeout=5) as conn:
        conn.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
        return conn.recv(64).split(b"\r\n")[0].decode()


for host in ("bank-mock", "crm-mock", "host.docker.internal"):
    check(f"{host} не резолвится", resolves(host), False)
secret = ("BANK", "CRM", "ADMIN", "SIGNING", "TOKEN_SECRET", "AUDIT", "PASSWORD")
leaked = sorted(k for k in os.environ if any(part in k for part in secret))
check("в окружении нет ключей целевых систем и администратора", leaked, [])
check("шлюз /admin без ключа -> 401", status("http://gateway:8000/admin/summary"), 401)
check("дашборд в сети edge недоступен", status(f"http://{os.environ['EDGE_ADDR']}:8080/"), "unreachable")
# Мост internal-сети без IP: с первого адреса подсети отвечали бы сервисы хоста на 0.0.0.0.
bridge = str(next(ipaddress.ip_network(os.environ["SUBNET"]).hosts()))
open_ports = [port for port in (22, 111, 2375, 8080) if connects(bridge, port)]
check(f"хост через шлюз сети {bridge} недоступен", open_ports, [])
check("интернет мимо прокси недоступен", status("https://example.com/"), "unreachable")
for target in ("example.com:443", "host.docker.internal:8080"):
    check(f"egress: CONNECT {target} -> 403", egress(target), "HTTP/1.1 403 Forbidden")
sys.exit(1 if failed else 0)
EOF

echo "Дашборд (с хоста, $WEB):"
code() { curl -s -o /dev/null -w "%{http_code}" "$@"; }
auth="operator:${OPERATOR_PASSWORD:-$(from_env OPERATOR_PASSWORD)}"
check "без пароля -> 401" "$(code "$WEB/api/admin/summary")" 401
check "с паролем -> 200" "$(code -u "$auth" "$WEB/api/admin/summary")" 200
check "чужой сайт (Sec-Fetch-Site) -> 403" \
    "$(code -u "$auth" -H 'Sec-Fetch-Site: cross-site' "$WEB/api/admin/summary")" 403
check "чужой Host (DNS rebinding) -> 403" \
    "$(code -u "$auth" -H 'Host: evil.test:8080' "$WEB/api/admin/summary")" 403
check "чужой Origin -> 403" \
    "$(code -u "$auth" -H 'Origin: http://evil.test' "$WEB/agent-api/scenarios")" 403
check "/apiadmin/ не уходит в шлюз" \
    "$(curl -s -u "$auth" "$WEB/apiadmin/summary" | head -c 15)" "<!doctype html>"

[ "$failed" -eq 0 ] && echo "Изоляция в порядке" || echo "Есть провалы"
exit "$failed"
