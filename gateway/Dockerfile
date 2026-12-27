# syntax=docker/dockerfile:1
# Imagen del API Gateway Caddy v2 con el módulo oficial caddy-ratelimit (BE-5.3, #47).
FROM caddy:2.9.1-builder-alpine AS builder

RUN xcaddy build \
    --with github.com/mholt/caddy-ratelimit@v0.1.0

FROM caddy:2.9.1-alpine

COPY --from=builder /usr/bin/caddy /usr/bin/caddy
