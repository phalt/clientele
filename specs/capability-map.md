# Capability Map: Typed streaming (SSE and WebSockets)

Four independently testable capabilities, specified and built separately. Module ids are stable; specs are named `SPEC-<module id>.md`.

| Module id | Responsibility | Repo | Depends on |
|---|---|---|---|
| `sse-runtime` | Byte-chunk backend stream contract, core line splitter, vendored SSE decoder, `SSE()` API, `Stream`/`AsyncStream`, testing helpers, docs | phalt/clientele | None |
| `cicerone-oas32` | Typed `itemSchema` on `MediaType`, `contentMediaType`/`contentSchema` on `Schema`, sequential media types; Clientele moves off the `cicerone==0.3.0` pin. Part of Cicerone 1.0. Not needed for `sse-generator` | phalt/cicerone | None |
| `sse-generator` | `itemSchema` to typed streams in generated clients: server-sent events and JSON Lines, `x-speakeasy-sse-sentinel` | phalt/clientele | `sse-runtime` |
| `websocket-runtime` | `@client.websocket`, `WebSocket`/`AsyncWebSocket`, backend contract for WebSockets, testing helpers, docs | phalt/clientele | `sse-runtime` |

Build order: `sse-runtime`, then `sse-generator`.

Specs:

- [SPEC-sse-runtime.md](SPEC-sse-runtime.md): drafted 20 October 2026
- `SPEC-cicerone-oas32.md`: not written; lives in phalt/cicerone
- [SPEC-sse-generator.md](SPEC-sse-generator.md): approved 29 December 2026, for 4.1.0
- [SPEC-websocket-runtime.md](SPEC-websocket-runtime.md): approved 26 December 2026

WebSockets were out of scope for the SSE work. They have their own spec, `websocket-runtime`.
