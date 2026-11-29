# Third-Party Notices

HDHR Open's own source code is MIT-licensed (see [`LICENSE`](LICENSE)). The
**backend Docker image** (`ghcr.io/andyg-0/hdhropen-backend`) also bundles
the separately licensed programs below. They run as separate executables or
shared libraries. Their licenses do not change the license of HDHR Open's
code, but anyone redistributing the image must follow them.

Inside the image, the license texts are in `/usr/share/doc/hdhr-open/third-party/`.
Debian packages keep their own notices in `/usr/share/doc/<package>/copyright`.

| Component | Version / source | License | How it's used |
|---|---|---|---|
| [Comskip](https://github.com/erikkaashoek/Comskip) | commit `55b0bcd018ddb9dacfad79addc48df55c1411073` (V0.83), **modified** (see below) | GPL-2.0 | Commercial detection on finished recordings (`/usr/local/bin/comskip`) |
| [CCExtractor](https://github.com/CCExtractor/ccextractor) | tag `v0.96.6`, `BUILD_TYPE=minimal` | GPL-2.0 | Live closed-caption extraction (`/usr/local/bin/ccextractor`) |
| [GPAC](https://github.com/gpac/gpac) | tag `v2.4.0`, library only | LGPL-2.1 | Shared library linked by CCExtractor (`/usr/local/lib/libgpac.so*`) |
| [FFmpeg](https://ffmpeg.org/) | Debian bookworm `ffmpeg` package | GPL (per Debian's build options; see `/usr/share/doc/ffmpeg/copyright`) | Transcoding, thumbnails, recording remux |
| [jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg) | `jellyfin-ffmpeg7` from repo.jellyfin.org, **amd64 images only** | GPL (see the package's copyright notice) | Replaces `ffmpeg`/`ffprobe` on amd64 to add NVENC support |
| Debian bookworm packages | `python:3.15-slim-bookworm` base image, VA-API drivers, runtime libraries | Various | Base OS and runtime libraries |

## Source code

- **Comskip, CCExtractor, GPAC:** built from the exact upstream revisions
  listed above. [`backend/Dockerfile`](backend/Dockerfile) holds the full
  build recipe, and the upstream repositories hold the source.
- **FFmpeg and other Debian packages:** source is available from
  [Debian](https://sources.debian.org/) for the bookworm release
  (`apt-get source <package>`).
- **jellyfin-ffmpeg:** source is available from
  [jellyfin/jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg) at
  the release matching the installed package version
  (`dpkg -s jellyfin-ffmpeg7` inside the image).

If you need the corresponding source for a published image and can't get it
from these links, open an issue and it will be provided.

## Modifications to Comskip

Newer FFmpeg releases removed `AVCodecContext.ticks_per_frame`. The build
patches `mpeg2dec.c` to call a small compatibility macro instead:

- [`backend/docker/comskip-ffmpeg-ticks-compat.h`](backend/docker/comskip-ffmpeg-ticks-compat.h)
  is added to the source tree.
- `sed` edits in `backend/Dockerfile` remove one `ticks_per_frame`
  assignment, replace the remaining reads with `COMSKIP_TICKS(...)`, and
  include the header.

The header ships in the image next to Comskip's license.

## Data and service credits

- **TMDB:** this product uses the TMDB API but is not endorsed or certified
  by [TMDB](https://www.themoviedb.org/). Used only when an admin adds a TMDB
  API key.
- **TheSportsDB:** sports artwork lookups use
  [TheSportsDB](https://www.thesportsdb.com/).
- **SiliconDust:** HDHomeRun device, guide, and DVR APIs are SiliconDust
  services, used through your own devices and account. HDHR Open is not
  affiliated with or endorsed by SiliconDust USA, Inc. HDHomeRun is a
  registered trademark of SiliconDust USA, Inc.
