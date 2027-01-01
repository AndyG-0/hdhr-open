# Changelog

Release notes for every version are on
[GitHub Releases](https://github.com/AndyG-0/hdhr-open/releases). They're
generated from merged pull requests when a build is promoted (see
[Releasing](README.md#releasing)).

Docker images for each release are published to GHCR as
`ghcr.io/andyg-0/hdhropen-backend` and `ghcr.io/andyg-0/hdhropen-frontend`,
tagged with the version tag (`vX.Y.Z`; releases through `0.16.0` without the `v`), `stable` and `latest`. Every change merged
to `main` is also published as `edge` (and `sha-<12-char commit>`) — see
[Release channels](docs/updating.md#release-channels).
