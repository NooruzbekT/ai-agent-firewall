# syntax=docker/dockerfile:1

FROM node:22.24.0-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine
RUN rm -f /etc/nginx/conf.d/default.conf
COPY --chmod=755 docker/nginx/05-operator-password.sh /docker-entrypoint.d/
# Ключи в образ не попадают: шаблон раскрывается при старте контейнера из его окружения.
COPY docker/nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
