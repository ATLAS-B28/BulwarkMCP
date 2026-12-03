# mcp-gateway

A small Go reverse proxy that sits between LLM agents and MCP servers.
(Work in progress: auth, rate limiting, and injection scanning are next.)

## Run
    GATEWAY_UPSTREAM=http://localhost:3001 make run

## Test
    make test        # includes the race detector

## Config (env)
| Var | Default | Meaning |
|---|---|---|
| GATEWAY_UPSTREAM | required | Upstream base URL |
| GATEWAY_ADDR | :8080 | Listen address |
| GATEWAY_SHUTDOWN_TIMEOUT | 10s | Grace period for in-flight requests |
| GATEWAY_LOG_LEVEL | info | debug, info, warn, error |
