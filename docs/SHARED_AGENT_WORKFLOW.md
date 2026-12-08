# Shared Dino MCP for ChatGPT, Codex and Antigravity

## One server, not three copies

Dino is the owner of the MCP tools and their access policy. Keep optional binaries in the existing Dino data directory. The RustWTM integration uses its original v0.41.5 wtm.exe over private stdio, with only four read-only operations and status. The installer extracts only the verified CLI from the pinned upstream release. No governor service, GUI installation, process control, AI provider setup or global agent configuration is required. The ohmyrust-derived workspace audit remains a read-only local script in this repo. Do not copy these tools into other agent installations.

Optional RustWTM setup from an extracted, reviewed Dino build: in PowerShell run `& ".\scripts\Install-RustWTM.ps1" -WhatIf` first, then the same command without WhatIf to install the verified CLI into the Dino user's data directory. It does not start or replace the running Dino host. The new RustWTM tool requires the matching updated Dino engine; check rustwtm(action="status") first. Network-rate and historical service-only data are unavailable without the upstream service; no service is installed by this integration.

## Connect clients (owner opt-in)

Use the existing authenticated Dino HTTPS MCP endpoint displayed by the app, typically the existing Tailscale endpoint, NOT the OpenAI-only Tunnel secret. Keep authentication, allowed roots, and the owner's permission policy unchanged. Give each client its own OAuth session and never copy an OAuth access/refresh token or secret between clients. The existing OAuth service accepts approved callback URLs and loopback callbacks; a client-specific non-loopback redirect must be explicitly approved by the owner in Dino Settings. Do not add wildcard callbacks or turn authentication off to make a client work.

- ChatGPT: use its existing Dino connector. Refresh tool catalog after a real engine upgrade.
- Codex: use the official Codex MCP configuration, e.g. `codex mcp add dino --url <existing-Dino-HTTPS-MCP-URL>`, then authenticate through its own MCP login flow and verify `codex mcp list`. Use the callback URI supplied by that actual client. Documentation: https://developers.openai.com/learn/docs-mcp .
- Antigravity: choose MCP Servers > Manage MCP Servers > View raw config (or the workspace MCP configuration). Add only a dino entry with `serverUrl` set to the existing authenticated endpoint, preserving all other entries. Prefer workspace scope for this project. Authenticate via the client; only approve the exact redirect it requests after checking it. Documentation: https://antigravity.google/docs/ide/mcp .

Do not blindly run the clients' setup commands or rewrite their global configuration. The owner can opt in independently. A real successful tools/list and safe read through that particular client are required before reporting the integration verified. Cross-client OAuth has not yet been live-tested for this candidate.

## Shared work context, not shared chat history

Use the existing project AGENTS.md and its existing STATE.md as the authoritative record. For the current Dino development work, STATE.md in the development directory is the status record; the existing MyComp Bot Handoff/HANDOFF.md belongs to the current production task and must not be overwritten with a different task. At task start, read the relevant file using the existing approved filesystem access. At completion, update the same file with goal, decisions, changed files, tests, active blocker and next step. Do not duplicate transcripts, credentials, logs or backups. Only one agent should modify the same project/scene at a time; independent read-only checks are safe. Agent switching should mean reading one current status, not automatically importing private chat contents.
