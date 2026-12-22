"""Support for per-PR preview copies of the app (see .preview/ at the repo root).

Nothing here runs in a normal install. `fake_hdhomerun` is a stand-in tuner and guide feed, started only by
.preview/compose.yaml, and `seed` refuses to run unless the preview stack set `PREVIEW_PROFILE`.
"""
