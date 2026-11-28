# Roadmap

What's planned for HDHR Open beyond its current features. This is a snapshot
of intent, not a schedule, and priorities shift with feedback. If something
here matters to you, or you'd like something that isn't listed, post in
[Discussions → Ideas](https://github.com/AndyG-0/hdhr-open/discussions/categories/ideas).

The scope stays the same: **HDHomeRun guide, playback, and recording.**
Features outside that scope are unlikely to be accepted.

## Native app distribution

The iOS, tvOS, and Android apps work today, but you have to build them from
source.

- **Android:** publish a signed release APK with each GitHub Release. The
  workflow (`.github/workflows/android-release.yml`) exists, but no release
  keystore has been set up yet.
- **iOS / tvOS:** add ad-hoc or TestFlight builds once a paid Apple
  Developer account is in place. Until then the apps are sideloaded with
  Xcode (see [`apple/README.md`](apple/README.md#sideloading)).

## Paid SiliconDust accounts

Native series rules for paid HDHomeRun DVR subscriptions are supported, but
the maintainer doesn't have a paid account. Reports and fixes from
subscribers are especially welcome.

## Not planned

- Getting around SiliconDust account or subscription requirements. The
  free-account series workaround is an unofficial, admin opt-in convenience
  and is off by default.
