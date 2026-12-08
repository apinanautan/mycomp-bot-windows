# Dino Native iClone — v1.1.70 Preview

The optional `iclone_native` MCP tool has 22 fixed typed actions. It does not run Ai-iclone.exe, arbitrary Python, shell commands, paths, or eval. The old `ai_iclone` endpoint remains a retired compatibility notice. Only the twelve read-only actions are enabled in this stable release.

## Install and test

1. Existing Windows Dino installation: use the ordinary Update MyComp Bot button. Save current work and finish active jobs first. The updater stages a separate managed version, preserves settings, and restarts Dino. Do not run both hosts simultaneously.
2. Optional iClone 8 add-on: run `Install iClone Native Bridge.bat` in the installed Dino version folder. It detects standard, running and registered iClone 8 installations. From PowerShell, use `& ".\scripts\Install-iClone-Native-Bridge.ps1" -DiscoverOnly` to see candidates, or `-WhatIf` to preview the installation. If detection is ambiguous or iClone is installed elsewhere, pass `-OpenPlugin "D:\path\iClone 8\Bin64\OpenPlugin"` explicitly. Administrative permission may be necessary for Program Files; elevate only with owner approval. The installer never replaces iCloneStoryBridge or overwrites an existing different DinoNativeBridge.
3. Load the optional plug-in when iClone next starts safely. Its fixed Qt timer runs on the iClone main thread, respects the existing watcher busy guard, modal/progress dialogs and the Dino owner stop marker. Stable mode is read-only. For a custom Dino engine data directory, use `-DataDirectory` explicitly.
4. In Dino, call `iclone_native(action="status")` first. If `available=false`, the bridge is not loaded; the other Dino tools remain usable. If available, `scene` or `list_objects` discover the session and exact names. Refresh the connector's tool catalog if needed.

## Action groups

- Read: status, scene, selection, timeline, list_objects, inspect, camera_info, light_info, materials, motion_info, animation_keys, motion_layer_keys.
- Scene-changing action names remain in the API for compatibility, but every write is rejected, even with elevated/full permissions and a write-enabled older bridge. The stable OpenPlugin starts read-only; -EnableWrites is rejected by its installer.

Use exact names, seconds and centimeters. Native writes remain disabled until disposable-scene live validation is complete. This release does not implement arbitrary scripts, destructive operations, file loading, saving or rendering.

## Compatibility and verification

Native reads passed 14/14 requests on real iClone 8. Native writes have simulated coverage, not live mutation certification. Machines without iClone do not need the add-on or RLPy. The stable release requires Windows and the existing Dino Python 3.11+ dependencies. Other operating systems and untested processor architectures are not certified. Stable auto-updates do not select prereleases. No new public server or connection credentials are needed.


## Animation inspection
Use animation_keys for a paginated actual object transform track (up to 50 keys per page) and up to 32 explicit project frame samples, without changing the playhead. Use motion_info for reported clip duration, reported last key time and clip-zero scene mapping. Use motion_layer_keys for the root bone's Layer controller for one body clip. A missing layer is not evidence that the actor is unanimated. Object transforms and motion layer keys are not the final evaluated skeleton pose. An older bridge may lack these actions; check status before calling. Native writes stay disabled.

The two new animation read actions are experimental: simulated regression checks pass, but live verification in a matching bridge was blocked by the active iClone session. The MCP status response lists supported_read_actions and unavailable_read_actions for the actual loaded bridge; disabled_write_actions is separate. Use only supported actions. Existing bridge files are not overwritten by an engine update.

Official references: https://wiki.reallusion.com/IC_8_Python_API:Dealing_With_Custom_FPS ; https://wiki.reallusion.com/IC8_Python_API:RLPy_RTransformControl ; https://wiki.reallusion.com/IC8_Python_API:RLPy_RIClip ; https://wiki.reallusion.com/IC_8_Python_API:End_Effector_Animation .

## Read-only bridge upgrade and motion readback
The installer adds an explicit installer -Upgrade mode for recognized released read-only bridge source pairs. It preserves the existing config and extra files, rejects edited or write-enabled installs, and refuses an actual upgrade while iClone is running. -WhatIf is a non-mutating plan. Motion metadata adds reported speed, loop count and start offset when available. Position/aim writes in internal tests now reject mismatched readback; Stable native writes remain disabled. These changes do not establish visual motion quality or live mutation certification.

For an older recognized read-only installation, first close iClone safely after saving the project. From the installed Dino version folder, run the existing installer with -Upgrade -WhatIf; review its plan, then use -Upgrade without WhatIf. Unknown/custom modules and write-enabled configs are refused. Fresh installs do not need -Upgrade. The actual production bridge must be verified after loading; simulated coverage does not establish motion quality.
