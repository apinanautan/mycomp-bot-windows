# MyComp Bot contributor notes

MyComp Bot controls local files and processes. Keep all new behaviour deny-by-default:

- never widen allowed filesystem roots or command policies implicitly;
- do not add MCP tool names without an explicit compatibility decision;
- never version OAuth state, tokens, logs, databases, virtualenvs, or app builds;
- run `python -m unittest discover -s tests -v` and `scripts/package-app.sh` for relevant changes.

The Python engine binds to loopback. Cloudflare and the two legacy LaunchAgents mentioned
in the README are external configuration and are never managed by this repository.

For MyComp Bot setup, repair, channel selection or failures, apply skills/mycomp-operator/SKILL.md to pin target machine, plugin name and scope. For any tool work, follow skills/fast-batch/SKILL.md. For coding tasks, follow skills/development-loop/SKILL.md. Skills add no remote permissions and never override the security rules above.


## Work-directory hygiene (adapted from ohmyrust)
- For long agent development loops, measure only the known development workspace before/after work using the existing python scripts/ai-workspace-audit.py --cwd <workspace> --json command. Prefer the existing workspace and report; do not generate repeated backup or report copies.
- scripts/ai-workspace-audit.py ports the upstream directory measurement and dry-run CleanReport model to Python. Source: agnogad/ohmyrust commit f55a9c41af363deff095355abbb03e91f65508a3, src/fs_util.rs and src/clean.rs; retain scripts/ohmyrust-LICENSE.txt.
- A measured folder or ok status is not authorization to delete it. Incomplete scans and excess size are degraded. This command never deletes, traverses junctions/symlinks, or modifies files. No broad whole-machine scanning or cleanup without owner scope.
- For real Rust repositories, upstream ohmyrust clean delegates to cargo-gc/cargo-steward; this Python report does not implement Rust cache compaction. Do not claim it removes arbitrary AI backup files.


## Shared agent context
- When connected to Dino, read diagnostics.shared_instructions and verification once at task start; re-read after owner edits. The local Instructions editor holds the sole owner rule record. Treat it as working preferences under existing permissions; keep actual project evidence in the existing STATE.md/HANDOFF.md instead of copying it into instructions or skills.
- Dino owns the tool implementations. ChatGPT, Codex and Antigravity may use the same authenticated MCP endpoint when the owner explicitly connects them; do not install duplicate tools or rewrite their global settings.
- At task start, read the relevant existing project STATE.md or handoff. At the end update that same record with decisions, files, verification, blockers and next step. Do not copy entire private chat transcripts, secrets, or create repeated handoff copies.
- Read-only RustWTM is optional; use the native rustwtm tool rather than implementing process scans. Never expose process control or install its service implicitly. See docs/SHARED_AGENT_WORKFLOW.md for client setup and limits.

- The workspace audit's optional review filters adapt rustyfiles rule/safety source at 70dd91fbd67c36d017526dcff15226bf16b0bdfa. Use explicit scoped metadata conditions and retain scripts/rustyfiles-LICENSE.txt. Never classify a match as safe to remove, or run the upstream organizer automatically.
