#!/usr/bin/env sh
# Проверки изоляции стенда `docker compose up`; запускать из корня репозитория.
set -u

# Оболочка главнее .env, как при подстановке в docker-compose.yml. Разбор значения — как в demo.py.
from_env() {
    sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" .env 2>/dev/null | tail -n 1 | tr -d '\r' |
        sed -e 's/^"\([^"]*\)".*/\1/' -e t -e "s/^'\([^']*\)'.*/\1/" -e t \
            -e 's/ #.*//' -e 's/[[:space:]]*$//'
}
port="${WEB_PORT:-$(from_env WEB_PORT)}"
port="${port:-8080}"
WEB="http://127.0.0.1:$port"
failed=0

agent=$(docker compose ps -q agent)
edge_addr=$(docker compose exec -T web printenv EDGE_ADDR | tr -d '\r')
if [ -z "$agent" ] || [ -z "$edge_addr" ]; then
    echo "Стенд не запущен: docker compose ps -a" >&2
    exit 1
fi
# Мимо http_proxy: в запросе пароль оператора.
web() { curl -s --noproxy '*' "$@"; }
code() { web -o /dev/null -w "%{http_code}" "$@"; }
auth="operator:${OPERATOR_PASSWORD:-$(from_env OPERATOR_PASSWORD)}"
if [ "$(code -u "$auth" "$WEB/")" = 401 ]; then
    echo "$WEB: HTTP 401 — неверный OPERATOR_PASSWORD" >&2
    exit 1
fi
project=$(docker inspect "$agent" -f '{{index .Config.Labels "com.docker.compose.project"}}')
subnet=$(docker network inspect "${project}_agents" -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}')

check() {
    if [ "$2" = "$3" ]; then
        echo "  ok    $1"
    else
        echo "  FAIL  $1: expected $3, got $2"
        failed=1
    fi
}

echo "Сети (по данным Docker):"
check "агент подключён только к сети agents" \
    "$(docker inspect "$agent" -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}')" \
    "${project}_agents "
for net in vault agents; do
    check "сеть $net внутренняя, мост без IP" \
        "$(docker network inspect "${project}_$net" \
            -f '{{.Internal}} {{index .Options "com.docker.network.bridge.inhibit_ipv4"}}')" \
        "true true"
done
check "дашборд опубликован только на 127.0.0.1" "$(docker compose port web 8080)" "127.0.0.1:$port"

echo "Агент (изнутри контейнера agent):"
docker compose exec -T -e EDGE_ADDR="$edge_addr" -e SUBNET="$subnet" agent python - <<'EOF' || failed=1
import ipaddress, os, socket, sys, urllib.error, urllib.request

from aff.agent.bootstrap.settings import AgentSettings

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


def status(url, method="GET"):
    request = urllib.request.Request(url, method=method)
    try:
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5).status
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


def tunnel(target):
    with socket.create_connection(("egress", 3128), timeout=5) as conn:
        conn.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        return conn.recv(64).split(b"\r\n")[0].decode()


for host in ("bank-mock", "crm-mock", "host.docker.internal"):
    check(f"{host} не резолвится", resolves(host), False)
# Белый список, а не поиск по именам: так видна любая лишняя переменная.
allowed = {name.upper() for name in AgentSettings.model_fields} | {
    "PATH", "HOME", "HOSTNAME", "LANG", "TERM", "GPG_KEY", "EDGE_ADDR", "SUBNET",
    "PYTHON_VERSION", "PYTHON_SHA256", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED",
}
check("в окружении только настройки агента", sorted(set(os.environ) - allowed), [])
check("ключа LLM у агента нет", os.environ["LLM_API_KEY"] in ("", "set-in-egress"), True)
check("шлюз /admin без ключа -> 401", status("http://gateway:8000/admin/summary"), 401)
check("метрики шлюза без ключа -> 401", status("http://gateway:8000/metrics"), 401)
check("дашборд в сети edge недоступен", status(f"http://{os.environ['EDGE_ADDR']}:8080/"), "unreachable")
check("дашборд в сети agents закрыт", connects("web", 8080), False)
# С первого адреса подсети отвечали бы сервисы хоста на 0.0.0.0, будь у моста IP.
bridge = str(next(ipaddress.ip_network(os.environ["SUBNET"]).hosts()))
open_ports = [port for port in (22, 111, 2375, 8080) if connects(bridge, port)]
check(f"хост через шлюз сети {bridge} недоступен", open_ports, [])
check("интернет мимо egress недоступен", status("https://example.com/"), "unreachable")
check("egress: другой путь API -> 404", status("http://egress:3128/files", "POST"), 404)
for target in ("example.com:443", "host.docker.internal:8080"):
    answer = tunnel(target)
    check(f"egress: CONNECT {target} отклонён", answer if answer.split(" ")[1][:1] == "2" else "", "")
sys.exit(1 if failed else 0)
EOF

echo "Дашборд (с хоста, $WEB):"
check "с паролем -> 200" "$(code -u "$auth" "$WEB/api/admin/summary")" 200
# Имя с пробелом шлюз отклонил бы (422): 200 — дошло имя от nginx.
check "имя оператора из запроса заменено" \
    "$(code -u "$auth" -H 'X-Operator-Name: not me' "$WEB/api/admin/summary")" 200
for path in /api/admin/summary /api/metrics /agent-api/scenarios; do
    check "$path без пароля -> 401" "$(code "$WEB$path")" 401
    check "$path, чужой сайт (Sec-Fetch-Site) -> 403" \
        "$(code -u "$auth" -H 'Sec-Fetch-Site: cross-site' "$WEB$path")" 403
    check "$path, чужой Origin -> 403" \
        "$(code -u "$auth" -H 'Origin: http://evil.test' "$WEB$path")" 403
    check "$path, чужой Host (DNS rebinding) -> 403" \
        "$(code -u "$auth" -H "Host: evil.test:$port" "$WEB$path")" 403
done
for path in /apiadmin/summary /agent-apiscenarios; do
    check "$path не проксируется" \
        "$(web -u "$auth" "$WEB$path" | head -c 15)" "<!doctype html>"
done
# Лишний слэш: FastAPI агента отвечает настоящим 307 с Location.
check "редирект агента не доходит до браузера" \
    "$(web -o /dev/null -w '%{http_code} %{redirect_url}' -u "$auth" "$WEB/agent-api/scenarios/")" "307 "
check "документация агента закрыта" "$(code -u "$auth" "$WEB/agent-api/docs")" 404

[ "$failed" -eq 0 ] && echo "Изоляция в порядке" || echo "Есть провалы"
exit "$failed"
