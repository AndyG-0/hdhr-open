# Client-side DRM playback (OTA)

Some over-the-air broadcasts are DRM-protected. The HDHomeRun tuner does not
decrypt them: it hands an encrypted stream to the client, which must acquire a
license and decrypt inside its own platform CDM. Server-side ffmpeg
transcoding, HLS packaging, and DVR capture have no CDM and can only produce
undecryptable bytes, so DRM-aware clients bypass the backend's media pipeline
for these channels.

Instead, clients detect `is_drm` on the lineup and use the platform DRM stack
directly:

| Client | DRM stack | Schemes | Player |
| --- | --- | --- | --- |
| Android | MediaDrm via Media3 ExoPlayer | Widevine, PlayReady, ClearKey | `MediaItem.DrmConfiguration` (DASH / HLS) |
| Chrome / Edge / Firefox | EME | Widevine (Edge also PlayReady), ClearKey | Shaka Player (DASH / fMP4 HLS) |
| Safari | EME | FairPlay | Shaka Player (fMP4 HLS) |
| iOS / tvOS | FairPlay Streaming via `AVContentKeySession` | FairPlay | AVPlayer (HLS) |

On Android, a DRM channel plays in `PlaybackMode.DrmDirect`: quality and
audio-track switching (which need a server HLS session) are disabled, and
casting a DRM channel is refused because the Cast receiver has no license
configuration.

On iOS and tvOS, a DRM channel plays in `PlaybackMode.drmDirect`, with a
FairPlay `AVContentKeySession` attached to the asset before loading, in both
the single player and multi-view. The quality picker is hidden and audio-track
switching is disabled, because both need a server HLS session. AirPlay still
works, because AVFoundation sends FairPlay content to the receiver itself.
The backend bearer token is only sent when the manifest is on the backend's
own origin (scheme, host, and port).

In the web player, a DRM channel is played by Shaka Player (loaded on demand)
instead of mpegts.js, without starting a backend watch session. The quality
picker, Cast, AirPlay, and multi-view are hidden for the channel, and the
built-in DVR's record button is too (the official HDHomeRun DVR records the
encrypted stream itself, so recording stays available when it is the active
engine). Adding a DRM channel to multi-view shows a tile error instead of
taking a tuner, because multi-view tiles play through mpegts.js. Session
cookies are only attached to requests to the backend's own origin.

## Lineup DRM descriptor

`GET /api/tuner/lineup` and `GET /api/guide/channels` pass through an optional
`drm` object on each channel when the tuner's `lineup.json` advertises it. All
fields are optional; older firmware decodes to no `drm` key and existing clear
channels are unaffected.

```json
{
  "channel_number": "7.1",
  "is_drm": true,
  "drm": {
    "scheme": "widevine",
    "license_url": "https://...",
    "manifest_url": "http://.../manifest.mpd",
    "init_data": "<base64 PSSH>",
    "key_system": "com.widevine.alpha",
    "certificate": "<base64 DER FairPlay app cert>",
    "certificate_url": "https://.../cert.cer",
    "headers": { "X-Region": "US" }
  }
}
```

- `scheme` — `widevine`, `playready`, `fairplay`, or `clearkey`.
- `license_url` — license server URL (not required for ClearKey test streams).
- `manifest_url` — client-reachable DASH (`.mpd`) or fMP4 HLS (`.m3u8`) URL.
  Required: platform CDMs only decrypt CENC/CBCS from ISO BMFF segments, not
  from the tuner's raw MPEG-TS stream, so a DRM channel without a manifest is
  reported as unplayable rather than falling back to `?direct=true`.
- `certificate` / `certificate_url` — FairPlay Streaming application certificate
  used to generate the SPC; required for iOS/tvOS FairPlay playback.
- `headers` — extra headers for manifest, certificate, and license requests.
  The backend bearer token is only sent to the backend's own origin, never
  leaked to the tuner or an external license/CDN URL.

The descriptor keys are matched case-insensitively (`DRMScheme` / `DrmScheme` /
`drm_scheme`, etc.) because firmware field casing isn't guaranteed.

## Guide visibility and limitations

DRM channels are still auto-hidden from the guide by `upsert_channel()` unless
the user explicitly unhides them in channel settings (`hidden_is_manual = 1`).
That keeps the guide clean for clients whose browser/device lacks the required
CDM.

- The descriptor fields are what newer firmware is expected to advertise;
  tuners that report `DRM: 1` without a descriptor show a "no DRM details"
  error instead of attempting playback.
- FairPlay is not available on Android or in non-Safari browsers, and Apple
  devices (Safari, iOS, tvOS) can't play Widevine/PlayReady descriptors; such
  channels are reported as unsupported on that client. Firefox only plays Widevine where its CDM
  plugin is enabled.
- FairPlay (in Safari and on iOS/tvOS) also needs a `certificate` or
  `certificate_url`; a FairPlay descriptor without either is reported as
  unplayable.
- Because the server cannot decrypt DRM, server-side features (transcoding,
  HLS packaging, built-in DVR recording, thumbnails, captions) do not apply to
  DRM channels.
