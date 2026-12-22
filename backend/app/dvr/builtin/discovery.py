"""Discovery: local, per-bucket (shows/movies/sports) recommendations for
upcoming guide airings.

Candidates are first collapsed to one per title (one per game for sports),
keeping its best airing, so a show with a dozen airings this week takes one
slot rather than twelve. Each is given a quality score: for movies and shows
their TMDB rating and popularity (`title_ratings`), for sports the league
(NFL first) and whether it is a live game rather than a show about one.

For each bucket, candidates are pulled from an ordered cascade of tiers
until that bucket's share of the result is filled or every tier runs dry:

1. `personalized` - the household's own completed-recordings history
   (`build_taste_profile`), scored against free-text `category` overlap -
   the same signal `poster_lookup.classify_category` and recording rules
   already key off.
2. `active_rule` - categories/titles the household has an *active* builtin
   recording rule for, even if nothing has completed recording yet
   (`build_rule_intent_profile`). A household that just set up a rule for a
   genre clearly cares about it before anything airs.
3. `favorite_team` (sports only) - upcoming games for the household's
   favorited sports teams, read from the cache `sports_autorecord`'s
   background sync already maintains (`sports_tracked_events`) rather than
   calling ESPN directly from this request path.
4. `top_pick` - well-rated movies, popular or acclaimed shows, and live
   games of the major leagues.
5. `network_pick` - new/first-run airings on a channel whose broadcast
   affiliate (NBC/CBS/ABC/FOX/CW) is known.
6. `new_and_notable` - new/first-run airings, no personalization at all.
7. `coming_up` - any other movie, or a show/game with some quality signal,
   best first. The last resort, so a bucket isn't left empty.

Within a tier, higher quality goes first. No channel gets more than
`_MAX_PER_CHANNEL` items of a bucket while other channels still have
candidates, and the final list avoids putting two items from the same
channel next to each other.

Every returned item is tagged with the `bucket` it was classified into and
the `source` tier that produced it, so clients can filter locally and show
"why this is here" without a second round-trip.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from app.config import resolve_guide_provider_priority
from app.dvr.builtin import title_ratings
from app.dvr.builtin.network_affiliates import is_major_network
from app.dvr.builtin.poster_lookup import classify_category, matchup_teams
from app.dvr.builtin.rule_expander import DEFAULT_LOOKAHEAD_SECONDS, _match_airing, normalize_title
from app.guide.airings import row_to_airing
from app.integrations.sports_names import sport_hint
from app.storage import db

# A completed recording from this many seconds ago counts for half as much
# as one made today, so the taste profile tracks what the household watches
# *now*, not what it watched once a year ago.
_HALF_LIFE_SECONDS = 60 * 24 * 3600  # 60 days

_MAX_RESULTS = 200
_BUCKETS = ("shows", "movies", "sports")

# A favorite team's cached upcoming game (`sports_tracked_events`) is
# matched to a guide candidate by channel + approximate start time, since
# the tracked-event row doesn't carry a guide_program_id of its own.
_FAVORITE_TEAM_MATCH_WINDOW_SECONDS = 30 * 60

# So one channel's block of movies or premieres can't fill a bucket. Lifted
# only once every channel is exhausted, so a small lineup still fills up.
_MAX_PER_CHANNEL = 3

_TIERS = (
    "personalized",
    "active_rule",
    "favorite_team",
    "top_pick",
    "network_pick",
    "new_and_notable",
    "coming_up",
)
_TIER_RANK = {tier: i for i, tier in enumerate(_TIERS)}

# Sports ranked by league. The first league of a listing's `sport_hint`
# decides; a listing no league is recognised in ranks last.
_LEAGUE_WEIGHTS = {
    "nfl": 100,
    "nba": 90,
    "mlb": 80,
    "nhl": 70,
    "college-football": 65,
    "mens-college-basketball": 60,
    "usa.1": 50,
    "eng.1": 50,
    "uefa.champions": 50,
    "wnba": 45,
    "esp.1": 40,
    "ger.1": 40,
    "ita.1": 40,
    "fra.1": 40,
    "mex.1": 40,
    "uefa.europa": 40,
    "usa.nwsl": 35,
    "womens-college-basketball": 35,
    "mens-college-hockey": 30,
}
_UNKNOWN_LEAGUE_WEIGHT = 10
# A game of at least this weight is a top pick.
_TOP_PICK_LEAGUE_WEIGHT = 40

Pick = tuple[str, str, float, dict[str, Any]]


@dataclass
class TasteProfile:
    has_data: bool
    category_weights: dict[str, float]
    bucket_weights: dict[str, float]
    recorded_titles: set[str]


def _tokenize_category(category: str | None) -> list[str]:
    if not category:
        return []
    return [normalize_title(t) for t in category.split(",") if t.strip()]


def _bucket_of(prog: dict[str, Any]) -> str:
    return classify_category(
        title=prog.get("title") or "", episode_title=prog.get("episode_title"), category=prog.get("category")
    )


def build_taste_profile(now: float | None = None) -> TasteProfile:
    now = now if now is not None else time.time()
    recordings = db.list_completed_recordings()

    category_weights: dict[str, float] = {}
    bucket_weights: dict[str, float] = {b: 0.0 for b in _BUCKETS}
    recorded_titles: set[str] = set()

    for r in recordings:
        age_seconds = max(0.0, now - (r.get("start_ts") or now))
        weight = 0.5 ** (age_seconds / _HALF_LIFE_SECONDS)

        for token in _tokenize_category(r.get("category")):
            category_weights[token] = category_weights.get(token, 0.0) + weight

        bucket_weights[_bucket_of(r)] = bucket_weights.get(_bucket_of(r), 0.0) + weight

        title = r.get("title")
        if title:
            recorded_titles.add(normalize_title(title))

    return TasteProfile(
        has_data=bool(recordings),
        category_weights=category_weights,
        bucket_weights=bucket_weights,
        recorded_titles=recorded_titles,
    )


def build_rule_intent_profile(now: float | None = None) -> TasteProfile:
    """A lighter-weight TasteProfile built from the household's *active*
    builtin recording rules rather than completed recordings - lets a bucket
    keep recommending things the household has clearly set out to record,
    even before anything has actually finished recording yet.

    `recording_rules` itself has no category column, so category signal
    only exists once a rule has expanded into at least one upcoming
    `scheduled_recordings` instance (those rows carry `category` from the
    matched guide program). A rule with no expansion yet still contributes
    a bucket signal classified from its title alone, at a lower weight,
    since there's no guide-derived category text to tokenize for it.
    """
    now = now if now is not None else time.time()
    scheduled = db.list_scheduled_recordings(status="scheduled")
    instances_by_rule: dict[str, list[dict[str, Any]]] = {}
    for s in scheduled:
        rule_id = s.get("rule_id")
        if rule_id:
            instances_by_rule.setdefault(rule_id, []).append(s)

    category_weights: dict[str, float] = {}
    bucket_weights: dict[str, float] = {b: 0.0 for b in _BUCKETS}
    has_data = False

    for rule in db.list_recording_rules(provider="builtin"):
        instances = instances_by_rule.get(rule["id"], [])
        if instances:
            has_data = True
            tokens: set[str] = set()
            for inst in instances:
                tokens.update(_tokenize_category(inst.get("category")))
            for token in tokens:
                category_weights[token] = category_weights.get(token, 0.0) + 1.0
            bucket_weights[_bucket_of(instances[0])] += 1.0
        else:
            has_data = True
            bucket = classify_category(title=rule.get("title") or "", episode_title=None, category=None)
            bucket_weights[bucket] += 0.5

    return TasteProfile(
        has_data=has_data, category_weights=category_weights, bucket_weights=bucket_weights, recorded_titles=set()
    )


def _gather_candidates(now: float) -> list[dict[str, Any]]:
    """Upcoming guide airings, deduped across providers, excluding anything
    an active builtin recording rule already covers - the same lookahead
    scan `rule_expander.expand_rules_sync` runs, minus the rule-matching
    scheduling step. The exact airing a rule covers should never be
    "discovered" again; `build_rule_intent_profile` only reuses the rule's
    *category signal*, applied to whatever candidates remain."""
    channels = db.list_channels(True)
    channels_by_id = {c["id"]: c for c in channels}
    all_channel_ids = list(channels_by_id.keys())
    if not all_channel_ids:
        return []

    raw_programs = db.list_guide_programs(all_channel_ids, now, now + DEFAULT_LOOKAHEAD_SECONDS)
    priority = resolve_guide_provider_priority()
    resolved_by_channel = db.resolve_guide_programs(channels, raw_programs, priority)

    active_rules = db.list_recording_rules(provider="builtin")

    candidates: list[dict[str, Any]] = []
    for channel_id, programs in resolved_by_channel.items():
        channel = channels_by_id[channel_id]
        for prog in programs:
            if prog["start_ts"] <= now:
                continue
            if any(_match_airing(rule, prog) for rule in active_rules):
                continue
            candidates.append(
                {**prog, "_channel_number": channel["channel_number"], "_affiliate": channel.get("affiliate")}
            )
    return candidates


def _score_candidate(prog: dict[str, Any], profile: TasteProfile) -> float:
    score = sum(profile.category_weights.get(token, 0.0) for token in _tokenize_category(prog.get("category")))
    if score <= 0:
        # classify_category defaults to "shows" for anything that isn't
        # clearly sports/movies, so most content would land in the same
        # bucket as most history - only use the bucket weight to rank
        # among candidates that already share a real category token,
        # never as the sole reason a candidate scores above zero.
        return 0.0
    return score + profile.bucket_weights.get(_bucket_of(prog), 0.0) * 0.25


def _candidate_key(prog: dict[str, Any]) -> tuple[Any, Any]:
    return (prog.get("channel_id"), prog.get("start_ts"))


def _title_key(prog: dict[str, Any], bucket: str) -> tuple[str, str]:
    """One card per show or movie; for sports one per game, since every NFL
    game is listed under the same title."""
    title = normalize_title(prog.get("title") or "")
    if bucket == "sports":
        return (title, normalize_title(prog.get("episode_title") or ""))
    return (title, "")


def _dedupe_by_title(progs: list[dict[str, Any]], bucket: str) -> list[dict[str, Any]]:
    """The best airing of each title: a new one first, then the soonest."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for prog in progs:
        key = _title_key(prog, bucket)
        current = best.get(key)
        if current is None or (not prog.get("is_new"), prog["start_ts"]) < (
            not current.get("is_new"),
            current["start_ts"],
        ):
            best[key] = prog
    return list(best.values())


def _league_weight(prog: dict[str, Any]) -> int:
    hint = sport_hint(prog.get("title"), prog.get("episode_title"), prog.get("category"))
    if hint.sport is None or not hint.leagues:
        return _UNKNOWN_LEAGUE_WEIGHT
    return _LEAGUE_WEIGHTS.get(hint.leagues[0], _UNKNOWN_LEAGUE_WEIGHT)


def _is_live_game(prog: dict[str, Any]) -> bool:
    return matchup_teams(prog.get("episode_title"), prog.get("category")) is not None


def _annotate_quality(progs: list[dict[str, Any]], bucket: str, ratings: dict[tuple[str, str], Any]) -> None:
    """Set `_quality` (higher is better) and `_top` (a top pick) on each candidate."""
    for prog in progs:
        if bucket == "sports":
            if _is_live_game(prog):
                weight = _league_weight(prog)
                prog["_quality"] = float(weight) + (3.0 if prog.get("is_new") else 0.0)
                prog["_top"] = weight >= _TOP_PICK_LEAGUE_WEIGHT
            else:
                # Talk shows, highlights and replays of a sport rank below any game.
                prog["_quality"] = 1.0 if prog.get("is_new") else 0.0
                prog["_top"] = False
            continue
        kind = "movie" if bucket == "movies" else "tv"
        rating = ratings.get(title_ratings.rating_key(kind, prog.get("title")))
        if bucket == "movies":
            prog["_quality"] = title_ratings.movie_quality(rating)
            prog["_top"] = title_ratings.is_top_movie(rating)
        else:
            quality = title_ratings.show_quality(rating)
            if prog.get("is_new"):
                quality += 5.0
            if is_major_network(prog.get("_affiliate")):
                quality += 3.0
            prog["_quality"] = quality
            prog["_top"] = title_ratings.is_top_show(rating)


def _by_quality(prog: dict[str, Any]) -> tuple[float, float]:
    return (-prog.get("_quality", 0.0), prog["start_ts"])


class _Selector:
    """Takes picks for one bucket, keeping each airing to one pick and each
    channel to its share."""

    def __init__(self, picks: list[Pick], chosen_keys: set[tuple[Any, Any]]):
        self.picks = picks
        self.chosen_keys = chosen_keys
        self.per_channel: dict[tuple[str, Any], int] = {}
        self.max_per_channel: int | None = _MAX_PER_CHANNEL

    def available(self, prog: dict[str, Any], bucket: str) -> bool:
        if _candidate_key(prog) in self.chosen_keys:
            return False
        if self.max_per_channel is None:
            return True
        return self.per_channel.get((bucket, prog.get("channel_id")), 0) < self.max_per_channel

    def take(self, prog: dict[str, Any], bucket: str, source: str, score: float = 0.0) -> None:
        self.chosen_keys.add(_candidate_key(prog))
        channel = (bucket, prog.get("channel_id"))
        self.per_channel[channel] = self.per_channel.get(channel, 0) + 1
        self.picks.append((bucket, source, score, prog))

    def take_ranked(self, ordered: list[dict[str, Any]], bucket: str, source: str, limit: int) -> int:
        taken = 0
        for prog in ordered:
            if taken >= limit:
                break
            if self.available(prog, bucket):
                self.take(prog, bucket, source)
                taken += 1
        return taken


def _take_scored(
    candidates: list[dict[str, Any]],
    profile: TasteProfile,
    source: str,
    bucket: str,
    selector: _Selector,
    limit: int,
) -> int:
    if limit <= 0:
        return 0
    scored: list[tuple[float, dict[str, Any]]] = []
    for prog in candidates:
        score = _score_candidate(prog, profile)
        if score > 0:
            scored.append((score, prog))
    # Near-equal taste scores (the same categories) are told apart by quality.
    scored.sort(key=lambda pair: (-round(pair[0], 1), *_by_quality(pair[1])))

    taken = 0
    for score, prog in scored:
        if taken >= limit:
            break
        if selector.available(prog, bucket):
            selector.take(prog, bucket, source, score)
            taken += 1
    return taken


def _take_favorite_team(candidates: list[dict[str, Any]], selector: _Selector, limit: int) -> int:
    """A favorite team's games always make it in, whatever their channel."""
    if limit <= 0:
        return 0
    tracked = db.list_tracked_events()
    if not tracked:
        return 0
    network_map = {row["network_name"]: row["channel_id"] for row in db.list_network_channel_map()}

    by_channel: dict[str, list[dict[str, Any]]] = {}
    for prog in candidates:
        channel_id = prog.get("channel_id")
        if channel_id is None:
            continue
        by_channel.setdefault(channel_id, []).append(prog)

    taken = 0
    for event in sorted(tracked, key=lambda e: e["start_ts"]):
        if taken >= limit:
            break
        channel_id = network_map.get(event.get("network_name"))
        if channel_id is None:
            continue
        for prog in by_channel.get(channel_id, []):
            if _candidate_key(prog) in selector.chosen_keys:
                continue
            if abs(prog["start_ts"] - event["start_ts"]) <= _FAVORITE_TEAM_MATCH_WINDOW_SECONDS:
                selector.take(prog, "sports", "favorite_team")
                taken += 1
                break
    return taken


def _take_top_pick(candidates: list[dict[str, Any]], bucket: str, selector: _Selector, limit: int) -> int:
    if limit <= 0:
        return 0
    ranked = sorted((c for c in candidates if c.get("_top")), key=_by_quality)
    return selector.take_ranked(ranked, bucket, "top_pick", limit)


def _take_network_pick(candidates: list[dict[str, Any]], bucket: str, selector: _Selector, limit: int) -> int:
    if limit <= 0:
        return 0
    ranked = sorted(
        (c for c in candidates if c.get("is_new") and is_major_network(c.get("_affiliate"))), key=_by_quality
    )
    return selector.take_ranked(ranked, bucket, "network_pick", limit)


def _take_new_and_notable(candidates: list[dict[str, Any]], bucket: str, selector: _Selector, limit: int) -> int:
    if limit <= 0:
        return 0
    ranked = sorted((c for c in candidates if c.get("is_new")), key=_by_quality)
    return selector.take_ranked(ranked, bucket, "new_and_notable", limit)


def _take_coming_up(candidates: list[dict[str, Any]], bucket: str, selector: _Selector, limit: int) -> int:
    if limit <= 0:
        return 0
    # Any movie airing is worth suggesting; a show rerun or sports talk with
    # nothing else going for it is not.
    pool = candidates if bucket == "movies" else [c for c in candidates if c.get("_quality", 0.0) > 0]
    return selector.take_ranked(sorted(pool, key=_by_quality), bucket, "coming_up", limit)


def _spread_channels(picks: list[Pick], lookahead: int = 6) -> list[Pick]:
    """Reorder so two picks in a row come from different channels wherever a
    pick a few places further down allows it, keeping the ranking otherwise."""
    remaining = list(picks)
    ordered: list[Pick] = []
    last_channel: Any = object()
    while remaining:
        index = next(
            (i for i, pick in enumerate(remaining[:lookahead]) if pick[3].get("channel_id") != last_channel),
            0,
        )
        pick = remaining.pop(index)
        ordered.append(pick)
        last_channel = pick[3].get("channel_id")
    return ordered


def _rank_key(pick: Pick) -> tuple[int, float, float, float]:
    _bucket, source, score, prog = pick
    return (_TIER_RANK.get(source, len(_TIERS)), -score, -prog.get("_quality", 0.0), prog["start_ts"])


def _to_discovery_item(prog: dict[str, Any], bucket: str, source: str) -> dict[str, Any]:
    item = row_to_airing(prog, prog["_channel_number"])
    item["bucket"] = bucket
    item["source"] = source
    return item


def get_discovery_recommendations(limit: int = _MAX_RESULTS) -> dict[str, Any]:
    now = time.time()
    profile = build_taste_profile(now)
    rule_profile = build_rule_intent_profile(now)
    candidates = _gather_candidates(now)

    by_bucket: dict[str, list[dict[str, Any]]] = {b: [] for b in _BUCKETS}
    for prog in candidates:
        if normalize_title(prog.get("title") or "") in profile.recorded_titles:
            continue
        by_bucket[_bucket_of(prog)].append(prog)

    ratings = title_ratings.cached_ratings(prog for progs in by_bucket.values() for prog in progs)
    for bucket in _BUCKETS:
        by_bucket[bucket] = _dedupe_by_title(by_bucket[bucket], bucket)
        _annotate_quality(by_bucket[bucket], bucket, ratings)

    picks: list[Pick] = []
    selector = _Selector(picks, set())

    def _fill_bucket(bucket: str, cap: int) -> int:
        pool = by_bucket[bucket]
        remaining = cap
        remaining -= _take_scored(pool, profile, "personalized", bucket, selector, remaining)
        remaining -= _take_scored(pool, rule_profile, "active_rule", bucket, selector, remaining)
        if bucket == "sports":
            remaining -= _take_favorite_team(pool, selector, remaining)
        remaining -= _take_top_pick(pool, bucket, selector, remaining)
        remaining -= _take_network_pick(pool, bucket, selector, remaining)
        remaining -= _take_new_and_notable(pool, bucket, selector, remaining)
        remaining -= _take_coming_up(pool, bucket, selector, remaining)
        return cap - remaining

    def _distribute() -> None:
        # Every bucket gets an equal base share of `limit` first; any share a
        # bucket can't use (it ran out of candidates across all tiers) gets
        # redistributed, a round at a time, to buckets that are still
        # producing picks - until `limit` is reached or no bucket has
        # anything left to give.
        active_buckets = list(_BUCKETS)
        round_cap = max(1, (limit - len(picks)) // len(_BUCKETS))
        while active_buckets and len(picks) < limit:
            still_active: list[str] = []
            for bucket in active_buckets:
                if _fill_bucket(bucket, min(round_cap, limit - len(picks))) > 0:
                    still_active.append(bucket)
                if len(picks) >= limit:
                    break
            active_buckets = still_active
            leftover = limit - len(picks)
            if leftover <= 0 or not active_buckets:
                break
            round_cap = max(1, leftover // len(active_buckets))

    _distribute()
    if len(picks) < limit:
        # Every channel has had its share: let the rest in rather than come
        # back short on a small lineup.
        selector.max_per_channel = None
        _distribute()

    ranked_by_bucket = {
        bucket: _spread_channels(sorted((p for p in picks if p[0] == bucket), key=_rank_key)) for bucket in _BUCKETS
    }
    # Interleave the buckets so a mixed view starts with the best of each.
    ordered: list[Pick] = []
    for i in range(max((len(v) for v in ranked_by_bucket.values()), default=0)):
        for bucket in _BUCKETS:
            if i < len(ranked_by_bucket[bucket]):
                ordered.append(ranked_by_bucket[bucket][i])
    items = [_to_discovery_item(prog, bucket, source) for bucket, source, _, prog in ordered[:limit]]
    return {"has_profile": profile.has_data, "items": items}
