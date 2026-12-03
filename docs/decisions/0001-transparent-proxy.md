# 1. Transparent reverse proxy instead of implementing the MCP protocol

**Status:** accepted

**Context.** MCP's Streamable HTTP transport changed across spec revisions (sessions and
GET streams were removed in 2026-07-28). Upstream servers in the wild speak different revisions.

**Decision.** The gateway forwards HTTP unchanged and makes decisions in middleware, rather
than terminating and re-implementing the protocol.

**Consequences.** + Works across revisions and with streaming for free.
- The gateway can only enforce what it can observe in HTTP headers and bodies.
