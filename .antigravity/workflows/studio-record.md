---
description: Arm Recordly.app and capture a clean Antigravity Studio live orchestration session (/studio-record)
---

# /studio-record

1. Call `studio_record_control(action="status")` to verify `/Applications/Recordly.app` is installed and running.
2. Position signed-in Google Chrome cleanly (16:9, bookmarks hidden, zero unrelated tabs).
3. Call `studio_record_control(action="open")` to bring Recordly forward, then `studio_record_control(action="toggle")` (or click Start via `macos-computer-use` MCP) to start recording.
4. Run the desired `/studio-run` chapter cleanly on screen.
5. Call `studio_record_control(action="toggle")` when the chapter completes and verify the saved capture on disk.
