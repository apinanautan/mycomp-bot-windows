# MyComp Tool Router (1.1.82 Preview)

## Design and compatibility

Based on the on-demand discovery pattern in Magpie's upstream
https://github.com/yetone/magpie/blob/main/internal/gateway/hub_ondemand.go
and its Library documentation. This is an independent implementation inside
the existing MyComp engine, not a Magpie installation or a second MCP server.
Additive MCP compatibility decision: retain the 19 original names and their
schemas, add find_tools and call_tool. Existing connector caches may require an
explicit authorized refresh after installation.

## Usage

1. Use find_tools(query="filesystem", intent="file.read") for registered schemas.
   Use a specific task query and intent when known. English and selected Thai
   aliases are discovery hints only. check_status=true performs at most two
   explicit status probes of matching optional adapters, never a write or install.
2. Use call_tool(name="filesystem", arguments={...}) or the original typed
   tool. The original SDK validation, queue, policy and execution remain
   authoritative. Do not automatically retry or fall back on uncertain writes.
3. Studio Hub is discovered automatically at a unique existing registered
   project root or the standard iClone Story Pipeline directory under an allowed
   root. Use studio={root,python} only for explicit alternatives; never guess
   when ambiguous. The original full shell policy, allowed-root and selected
   project binding checks still apply. A catalogue search invokes the existing
   workspace_tool_catalog.py; studio_scope={story,part} reads producer_next
   without claiming QA. Named studio.* calls retain the reviewed read-only
   routes. A normal task query in call_tool can select the original gated
   central_work_standard execute_batch for camera, pose and progress save.
   The model supplies actual story/part and, for key edits, exact scene/shot and
   typed native edits; the user does not need to memorize tool names.
   Default execution is structural dry-run, not native QA. execute=true
   requires authorized work, existing full shell permission, exact scope and
   the original worksheet/bridge checks. Save remains canonical save_progress;
   no render route. Missing live IDs or edit parameters must be obtained by
   the original read tools; relative pose still needs the existing live plan
   token when applicable. Never bypass an assigned Goal worker or lease.
   The router does not create a parallel goal, queue or approval authority.
4. Explicit production GUI calls can carry metadata.workspace={story,part,intent}.
   For iclone.save, iclone.camera, iclone.pose and iclone.placement, the engine
   stops raw GUI input and returns the original worksheet route. A batch GUI
   action is not treated as a dry-run merely because it has an unsupported
   dry_run field. Unscoped input remains compatible; the engine cannot infer
   the semantic meaning of arbitrary coordinates or intercept client-local tools.
5. Existing shared instructions and bundled skill list are returned with
   include_context=true. Existing project STATE/HANDOFF files remain memory
   authority; no private chat import, new memory DB or automatic state writes.
6. The existing workspace_tool_finished receipts are used only as bounded
   transport-result tiebreakers for a distinct authenticated OAuth registration.
   Old unkeyed history and shared/local channel history are not mixed into those
   counts. Receipt success is not QA. No automatic retry or policy learning.
7. All client types are supported as display claims, not trusted authorization.
   A shared tunnel cannot distinguish ChatGPT, Dot or Workspace Agent. Actual
   verified owner/type provisioning and multi-owner isolation are NOT implemented.
   Existing goal worker ownership remains unchanged. Subagent dispatch is
   unavailable until an explicitly authorized client delegation route is verified.


## Preview validation and known limits

This is an opt-in Preview, not a stable production qualification.
Windows regression: 285 selected, 268 passed, 17 platform skips,
0 failures/errors; 5 live desktop tests excluded. Includes the 10 router
tests, existing HTTP/OAuth, queue, policy and updater tests. The existing
Studio Tools batch validator accepted isolated camera, pose and progress-save
requests (dry-run, zero native executions) and rejected incorrect scene, shot
and camera-key inputs. Discovery also read the installed Studio catalogue and
plugin capability report without changing a scene. No actual iClone key edit,
save or playback QA in a disposable live project has been completed.

The router cannot intercept unforwarded user messages or client-local tools.
ChatGPT/Dot acceptance with the refreshed live catalogue remains unverified.
Subagent delegation and verified multi-owner isolation are not implemented.
A shared channel has unknown client type; display claims never confer access.
Keep the original worksheet, exact scope, single-writer rules and approvals.
Do not use Preview as production-ready until actual client and disposable-scene
acceptance checks pass. No automatic render, unverified retry or permission
expansion is authorized.
