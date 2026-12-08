# Dino Native iClone — v1.1.70 Preview

The optional `iclone_native` MCP tool has 20 fixed typed actions. It does not run Ai-iclone.exe, arbitrary Python, shell commands, paths, or eval. The old `ai_iclone` endpoint remains a retired compatibility notice in this preview.

## Install and test

1. Existing Windows Dino installation: extract the complete preview ZIP, run `Prepare MyComp Bot Preview.bat` and follow the printed launcher path. Preparation does not stop the old host or change its connection settings. After saving current work, exit the old host from the tray and launch the staged version. Exit the preview before starting the old version to roll back. Do not run both hosts simultaneously.
2. Optional iClone 8 add-on: run `Install iClone Native Bridge.bat` in the extracted preview folder. It detects standard, running and registered iClone 8 installations. From PowerShell, use `& ".\scripts\Install-iClone-Native-Bridge.ps1" -DiscoverOnly` to see candidates, or `-WhatIf` to preview the installation. If detection is ambiguous or iClone is installed elsewhere, pass `-OpenPlugin "D:\path\iClone 8\Bin64\OpenPlugin"` explicitly. Administrative permission may be necessary for Program Files; elevate only with owner approval. The installer never replaces iCloneStoryBridge or overwrites an existing different DinoNativeBridge.
3. Load the optional plug-in when iClone next starts safely. Its fixed Qt timer runs on the iClone main thread, respects the existing watcher busy guard, modal/progress dialogs and the Dino owner stop marker. Default mode is read-only. For a custom Dino engine data directory, use `-DataDirectory` explicitly.
4. In Dino, call `iclone_native(action="status")` first. If `available=false`, the bridge is not loaded; the other Dino tools remain usable. If available, `scene` or `list_objects` discover the session and exact names. Refresh the connector's tool catalog if needed.

## Action groups

- Read: status, scene, selection, timeline, list_objects, inspect, camera_info, light_info, materials, motion_info.
- Experimental writes: select_object, set_time, activate_camera, clone_camera (existing camera template), camera_set_lens, camera_aim, camera_switch_key, object_set_position, light_set_multiplier, motion_set_transition.

Use exact names, seconds and centimeters. Writes require elevated owner permission, local write enablement (`-EnableWrites` at initial add-on installation), `allow_write=true` and `expected_session` from a fresh read. Do not blindly retry an uncertain write; read back state first. Camera aim and positions use local transforms. Test experimental writes only on a disposable project. This release does not implement arbitrary scripts, destructive operations, file loading, saving or rendering.

## Compatibility and verification

Native reads passed 14/14 requests on real iClone 8. Native writes have simulated coverage, not live mutation certification. Machines without iClone do not need the add-on or RLPy. The preview requires Windows and the existing Dino Python 3.11+ dependencies. Other operating systems and untested processor architectures are not certified. Stable auto-updates do not select prereleases. No new public server or connection credentials are needed.
