# TODO

## Sports auto-record

Follow-ups from #107.

- [ ] Remove a favorite's rules for games that haven't started when it is disabled, and every sports rule's when sports auto-record is turned off. Today only deleting a favorite or turning off the Top 25 does.
- [ ] Show the game (`DisplayTitle`) and guide status (`SportsGuideState`) on recording rules in the Apple and Android apps, as the web does.
- [ ] Add the cross-spawn advisory (GHSA-ghv9-86vm-4v8m) to the open alerts in `HANDOFF.md`. It's in `frontend/sca-exceptions.json` until eslint requires cross-spawn 7.1.0 or later.
