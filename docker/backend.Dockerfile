# syntax=docker/dockerfile:1
# Один образ на все Python-сервисы Compose: сервис выбирает command в docker-compose.yml.

FROM python:3.13.18-slim-trixie AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
COPY backend/requirements.lock /tmp/requirements.lock
# Только колёса с хэшами из lock-файла. Сам пакет не собирается: сборщик (hatchling) ставился бы
# без хэшей, поэтому код лежит исходниками и подключается через PYTHONPATH.
RUN /opt/venv/bin/pip install --require-hashes --only-binary=:all: -r /tmp/requirements.lock

FROM python:3.13.18-slim-trixie
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/backend/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN groupadd --system --gid 10001 aff \
    && useradd --system --uid 10001 --gid aff --no-create-home --shell /usr/sbin/nologin aff
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app/backend
COPY backend/config ./config
COPY backend/src ./src
COPY scripts/dev.py scripts/egress_proxy.py /app/scripts/
# Корень в контейнере только для чтения: байткод — при сборке. Каталог data/ принадлежит aff,
# и именованный том при первом монтировании наследует владельца.
RUN python -m compileall -q src /app/scripts \
    && mkdir data && chown aff:aff data
USER aff
