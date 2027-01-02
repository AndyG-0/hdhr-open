# DVR Guide

HDHR Open supports a flexible, dual-engine DVR architecture allowing you to record live broadcast television either through HDHR Open's **Built-in DVR** or through SiliconDust's **Official HDHomeRun DVR Service**.

---

## Dual-Engine DVR Architecture

HDHR Open integrates two distinct recording backends:

1. **HDHR Open Built-in DVR (Self-Hosted)**:
   - Records directly to your local server storage.
   - Supports title matching, custom start/end padding, episode retention limits, and keyword/regex rules.
   - Does **not** require an active SiliconDust DVR subscription.
   - Can record any program or time slot from any guide source (XMLTV, Schedules Direct, or HDHomeRun Cloud).

2. **HDHomeRun Official DVR (SiliconDust Service)**:
   - Coordinated via SiliconDust's cloud API (`api.hdhomerun.com`) and recorded by your local HDHomeRun record engine device or NAS.
   - Recurring (series) rules require an active SiliconDust DVR subscription. See [Free HDHomeRun Accounts](#free-hdhomerun-accounts) for what works without one.
   - Relies on SiliconDust's proprietary cloud catalog to track airings and deduplicate episodes across broadcasts.

---

## Free HDHomeRun Accounts

HDHR Open works out how your SiliconDust account behaves from the HDHomeRun Cloud guide: a free account only gets a short guide window, while a paid DVR subscription gets a longer one.

| Recording type | Paid DVR subscription | Free account |
|---|---|---|
| Single airing (with a SiliconDust Series ID) | HDHomeRun DVR | HDHomeRun DVR |
| Recurring series rule | HDHomeRun DVR (native series rule) | Built-in DVR, or the opt-in workaround below |

When the account is free and you create a recurring rule:

- If you **explicitly pick the HDHomeRun DVR**, the request is rejected with a message explaining that recurring recordings there need a SiliconDust DVR subscription.
- If the server is chosen by **priority order**, HDHomeRun is skipped and the rule goes to the next engine, usually the Built-in DVR. The rule gets a `Built-in (Fallback)` badge. If an admin later enables the workaround, or the account becomes paid, the rule moves over automatically after the next guide refresh.

### Free-Account Series Workaround (Admin Opt-In)

**Settings → Recording → Free HDHomeRun Account Series Workaround** is off by default. When it's on, HDHR Open keeps a "series watch" for each recurring rule on the HDHomeRun DVR and, every hour, adds a one-time HDHomeRun DVR rule for each upcoming airing it finds in the guide.

!!! warning "Unofficial"
    This workaround isn't supported or endorsed by SiliconDust and may stop working at any time. If you rely on HDHomeRun series recording, consider a [SiliconDust DVR subscription](https://www.silicondust.com/dvr-service/).

Turning the setting off again **pauses** existing series watches: they stay in your rule list with a `Paused` badge, but no new airings are scheduled. One-time rules that were already added stay on the HDHomeRun DVR. Turning it back on resumes them.

---

## Guide Sources & Series ID Requirements

SiliconDust's cloud DVR engine strictly requires a proprietary SiliconDust **Series ID** (e.g., `SH012345670000`, `EP...`, or `MV...`) for every recording rule created. Without a Series ID, SiliconDust's cloud API rejects rule creation with `HTTP 400 Bad Request`.

Depending on your configured guide provider priority (e.g. XMLTV vs. HDHomeRun Cloud):

- **HDHomeRun Cloud Guide**: Provides native SiliconDust `SeriesID` identifiers for all airings — up to ~14 days with a paid DVR subscription, or ~3 days on a free account.
- **XMLTV Feeds**: Provide extended scheduling (often 7 to 14 days) and custom channel lineups, but standard XMLTV XML feeds do not contain SiliconDust `SeriesID` identifiers.
- **Schedules Direct**: Provides Gracenote program IDs (`TMS ID`).

---

## Cross-Provider Metadata Enrichment

To provide the best of both worlds, HDHR Open features an automatic **Cross-Provider Metadata Enrichment** pipeline:

1. When multiple guide sources are configured (for example, XMLTV for extended schedules alongside HDHomeRun Cloud), HDHR Open cross-references airings.
2. If an XMLTV airing lacks an external program ID, the system checks for a corresponding broadcast in HDHomeRun Cloud on the same channel within a 60-second window and matching normalized title.
3. If a match is found, HDHR Open safely enriches the XMLTV airing with:
   - SiliconDust `SeriesID` (`external_program_id`)
   - High-resolution poster/artwork (`image_url`)
   - Program synopsis / description
   - Season and episode numbering
4. This enables scheduling with the Official HDHomeRun DVR directly from XMLTV guide listings without manual intervention.

---

## Automatic Fallback to Built-in DVR

When a program cannot be matched to a SiliconDust Series ID (for example, airings beyond HDHomeRun Cloud's guide window, local community programming, or guide feed mismatches), HDHR Open ensures your recording is never lost:

### 1. Smart UI Defaults
- When opening the **Recording Options Dialog** for an airing without a Series ID, the server selection automatically defaults to **HDHR Open Built-in DVR**.
- If you select the HDHomeRun DVR server for an airing lacking a Series ID, an informational hint appears:
  > *"HDHomeRun DVR requires a SiliconDust Series ID. If no match is found, this recording will automatically use the Built-in DVR."*

### 2. User Confirmation Dialog & "Don't ask again"
- When you attempt to schedule an airing that lies beyond the HDHomeRun guide window or lacks a SiliconDust Series ID while the Official HDHomeRun DVR is active (via the **Recording Options Dialog** or quick actions in the **Guide Grid**):
  - A confirmation dialog appears:
    > *"Schedule on Built-in DVR? '[Program Title]' is beyond the HDHomeRun guide window or lacks a SiliconDust Series ID. It will be scheduled using the Built-in DVR instead."*
  - The dialog includes a **"Don't ask again"** checkbox. Checking this stores your preference in your browser's local storage (`localStorage`), allowing future fallbacks to schedule seamlessly on the Built-in DVR without interrupting you.

### 3. Backend Fallback & Error Recovery
- When a recording request targets the HDHomeRun DVR:
  1. The backend first inspects the guide program cache to resolve a matching SiliconDust Series ID.
  2. If no Series ID exists, or if SiliconDust's cloud API rejects the rule (e.g., due to an unrecognized program or HTTP 400), the backend automatically falls back to creating the rule on the **Built-in DVR**.
  3. The reason for fallback is permanently recorded with the rule (e.g. `"Airing lacks a SiliconDust Series ID in the guide; fell back to Built-in DVR."`).

### 4. User Notifications & Badging
- **Notification Banner**: Upon creating a rule that triggered fallback, an informational alert banner is displayed:
  > *"Scheduled on Built-in DVR: '[Program Title]' lacks a SiliconDust Series ID for HDHomeRun DVR."*
- **Rule Badge**: In the **Scheduled Recordings** view, the rule is clearly tagged with a `Built-in (Fallback)` badge. Hovering or inspecting the rule displays the exact fallback reason.

---

## Movies, Shows & Games

What the guide, the player and the recording options offer depends on the program:

| Program | One recording | Recurring recording |
|---|---|---|
| Show | **Record Episode** | **Record Series** |
| Movie | **Record Movie** | None |
| Game between two teams | **Record Game** | **Record All** games under that title, or **Record [team]…** |

- **Movies**: A movie's Series ID names that one film, so a series rule would record every showing of it. A rule made earlier stays in your list and can still be edited or canceled.
- **Games**: A league's games share one title, so **Record All NFL Football** records every NFL game the rule's channel scope allows.
- **One team**: **Record [team]…** opens the recording options with the team's name as the keyword and the channel set to any. It is a series rule limited by that keyword, and always records on the built-in DVR. Keywords match any part of the text, so `Arizona` also matches `Arizona State`.
- **Repeat matchups**: The built-in DVR treats the same two teams on another day as a new game. The same game on two channels on one day is recorded once.
- **Other sports programs**, such as a golf magazine show, are recorded like any show.

---

## Managing Scheduled Rules & Safe Cancellation

- **Server Filter Bar**: In the Recordings page (`/recordings`), use the server filter chips (**All Servers**, **Built-in DVR**, **HDHomeRun DVR**) to inspect rules and captures per engine.
- **Editing Rules**: You can modify start padding, end padding, retention counts, and channel targets for any rule at any time using the ⚙️ **Recording Options** button.
- **Skipping One Airing**: **Upcoming airings** on the Recordings page lists what the built-in DVR's rules are going to record. **Skip this airing**, there or in the guide's menu, leaves that one out and keeps the rule; **Record after all** brings it back. Editing the rule doesn't undo it. A skipped episode that airs again later is recorded then. In the mobile and TV apps the list is under the recording rules.
- **Protecting a Recording**: **Protect** (🔒) on a finished built-in recording keeps it from being deleted automatically, whether by a rule's retention count, when the disk runs low, or by **Remove duplicates**. A protected episode doesn't count towards its rule's retention count. You can still delete it yourself with **Delete**. In the mobile and TV apps the control is on the recording's details.
- **Safe Cancellation with Confirmation**:
  - To prevent accidental deletion of series rules when you simply intended to close the dialog or discard unsaved changes, the cancellation action is explicitly labeled **"Cancel Recording"** in red and separated from the dialog's **"Close"** and **"Update Recording"** buttons.
  - Clicking **"Cancel Recording"** (from the Recording Options dialog, the guide grid context menu, or the scheduled recordings list) opens a confirmation modal:
    > *"Cancel Recording Rule? Are you sure you want to cancel the recording rule for '[Program Title]'? Upcoming airings will not be recorded."*
  - You can safely choose **[Keep Recording]** to dismiss or **[Cancel Recording]** to confirm deletion.

---

## Recording File Names (Built-in DVR)

Built-in recordings are written to `RECORDINGS_DIR` (the recordings volume in Docker) as:

```
{Title}_{Teams or episode title}_{YYYY-MM-DD}_{recording id}.ts
```

- **Title** is the program title, capped at 50 characters.
- **Teams or episode title**: for matchups such as `Michigan at Ohio State` or `Lakers vs. Warriors`, both team names are used (`Michigan_Ohio_State`). Other episode titles are used as-is. Capped at 60 characters. Omitted when the guide has no episode title.
- **Date** is the air date in the server's configured `TIMEZONE`.
- **Recording id** is the first 8 characters of the internal id, which keeps names unique.

Example: `College_Football_Michigan_Ohio_State_2026-10-04_ab12cd34.ts`

Characters other than letters, digits, and underscores are replaced with `_`. Recordings made before this format keep their original names.

A live-watch capture that is later promoted to a scheduled recording keeps the name it was started with.

---

## Commercial Detection

HDHR Open runs [comskip](https://github.com/erikkaashoek/Comskip) against completed recordings to find commercial breaks. Playback then offers skip-ahead over those breaks. The comskip build is included in the Docker image.

- **Global default** (Settings → Recording → Commercial detection):
  - *Always detect commercials*
  - *Never detect commercials*
  - *Let each recording decide*
- **Per recording** (recording options → Commercial Detection): *Use global default*, *Always detect commercials*, or *Never detect commercials*. *Always* and *Never* override the global default for Built-in DVR rules; *Use global default* falls back to it. HDHomeRun DVR rules always follow the global default.
- **Auto-skip** is an opt-in player setting, stored per browser. When it is on, the player jumps past each detected break and shows a short notice.
- Detection runs after a recording finishes. A failed run is retried a limited number of times.
- Built-in recordings are processed directly. HDHomeRun DVR recordings need a local mount, described below.

### Local Access to HDHomeRun DVR Recordings

The HDHomeRun DVR engine stores its recordings on its own storage. HDHR Open can only run comskip on them if that storage is also mounted on the HDHR Open host.

1. Mount the HDHomeRun storage on the host (NFS or SMB for a NAS, or a bind mount on bare metal).
2. **Docker:** set `HDHOMERUN_RECORDINGS_PATH` in `.env` to the host mount, then restart the stack. The mount appears in the container at `/app/hdhomerun-recordings` and must be read-write, since comskip writes each `.edl` next to its recording.
3. In Settings → Tuners → HDHomeRun, set **Recordings path (local mount)** to the path HDHR Open sees: `/app/hdhomerun-recordings` in Docker, or the host path on bare metal. Then press **Test recordings mount**: it confirms the folder is readable and writable and that the DVR's recordings resolve to files under it.

Leave the field blank to skip commercial detection for HDHomeRun DVR recordings.
