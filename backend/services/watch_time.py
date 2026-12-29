"""Recorded playback duration for display surfaces.

The rule engine evaluates playback coverage against fresh provider state. A
library or candidate page must stay a database read: it shows the persisted
totals and names when they were last synced, without calling a provider. Null
means no covered provider could answer; zero is a measured, unplayed value.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from backend.core.utils.datetime_utils import to_utc_isoformat
from backend.database.models import (
    Movie,
    MovieVersion,
    PlaybackHistoryAggregate,
    Series,
    ServiceConfig,
)
from backend.enums import MediaType
from backend.models.media import (
    WatchTimeCoverage,
    WatchTimeProvider,
    WatchTimeSummary,
    WatchTimeUnavailableReason,
)
from backend.services.media_identity import load_media_identity_ownership
from backend.services.playback_history import (
    PlaybackTargetKey,
    _parse_datetime,
    _parse_int,
    _state_from,
)
from backend.services.playback_selection import (
    HistorySource,
    resolve_history_sources,
)
from backend.services.selected_playback_history import load_target_server_coverage

_SQLITE_ID_CHUNK = 400
_STALE_FAILURE = "sync_failed"


def _chunks(values: Sequence[int], size: int) -> Iterable[Sequence[int]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


_REASON_PRIORITY: dict[str, int] = {
    "unmapped": 4,
    "no_provider": 3,
    _STALE_FAILURE: 2,
    "never_synced": 1,
}


@dataclass(frozen=True, slots=True)
class _ServerAvailability:
    state: Literal["covered", "no_provider", "never_synced", "sync_failed"]
    provider: WatchTimeProvider | None = None
    synced_at: datetime | None = None
    sync_error: str | None = None


@dataclass(slots=True)
class WatchTimeContext:
    """Per-request provider facts and target-to-server coverage."""

    coverage: dict[PlaybackTargetKey, set[int]]
    servers: dict[int, _ServerAvailability]
    covered_movie_ids: set[int]
    covered_series_ids: set[int]


def _provider_base_label(source: HistorySource) -> str:
    if source.provider_key == "playback_reporting":
        return f"{source.server_service.value.title()} Playback Reporting"
    return {
        "tautulli": "Tautulli",
        "tracearr": "Tracearr",
        "silo": "Silo",
    }.get(
        source.provider_key or "",
        source.provider.value if source.provider else "History",
    )


def _source_state(source: HistorySource, state: dict[str, object]) -> dict[str, object]:
    """Return the sync state belonging to this selected source.

    Tautulli and Playback Reporting keep one top-level state on their config.
    A Tracearr config fronts several media servers through bindings, so each
    server's sync facts live under its remote server id instead.
    """

    if source.provider is None:
        return {}
    state_provider = str(state.get("provider") or "").strip().lower()
    if state_provider and state_provider != source.provider.value:
        # A state left from a previously selected provider is not this source.
        return {}
    if source.remote_server_id is not None:
        bindings = state.get("bindings")
        if isinstance(bindings, dict):
            binding = bindings.get(source.remote_server_id)
            if not isinstance(binding, dict):
                return {}
            binding_observed = (
                str(binding.get("observed_service") or "").strip().lower()
            )
            if binding_observed and binding_observed != source.server_service.value:
                return {}
            binding_config_id = _parse_int(binding.get("service_config_id"))
            if binding_config_id is not None and binding_config_id != source.server_id:
                return {}
            return dict(binding)
    observed_config_id = _parse_int(state.get("observed_config_id"))
    if observed_config_id is not None and observed_config_id != source.server_id:
        return {}
    return state


def _config_availability(
    source: HistorySource, config: ServiceConfig | None
) -> _ServerAvailability:
    if source.error is not None or source.provider is None or config is None:
        return _ServerAvailability("no_provider")
    state = _source_state(source, _state_from(config))
    last_success = _parse_datetime(state.get("last_success_at"))
    last_attempt = _parse_datetime(state.get("last_attempt_at"))
    available = state.get("available") is True
    raw_error = str(state.get("last_error") or "").strip() or None
    if last_success is not None:
        stale = not available
        provider = WatchTimeProvider(
            key=source.provider_key or source.provider.value,
            label=(config.name.strip() or _provider_base_label(source)),
            config_id=config.id,
            synced_at=to_utc_isoformat(last_success),
            stale=stale,
        )
        return _ServerAvailability(
            "covered",
            provider=provider,
            synced_at=last_success,
            sync_error=raw_error if stale else None,
        )
    if last_attempt is not None or raw_error:
        return _ServerAvailability(
            "sync_failed",
            synced_at=last_success,
            sync_error=raw_error or "The last playback history sync failed",
        )
    return _ServerAvailability("never_synced")


async def load_watch_time_context(db: AsyncSession) -> WatchTimeContext:
    """Read selected providers, persisted sync facts and target server maps."""

    configs = list((await db.scalars(select(ServiceConfig))).all())
    sources = resolve_history_sources(configs)
    configs_by_id = {config.id: config for config in configs}
    coverage, _source_maps = await load_target_server_coverage(
        db, sources, ownership=await load_media_identity_ownership(db)
    )
    servers = {
        server_id: _config_availability(
            source, configs_by_id.get(source.provider_config_id or -1)
        )
        for server_id, source in sources.items()
    }

    covered_versions: set[int] = set()
    covered_series: set[int] = set()
    for key, server_ids in coverage.items():
        if not any(
            servers.get(server_id, _ServerAvailability("no_provider")).state
            == "covered"
            for server_id in server_ids
        ):
            continue
        scope, target_id = key
        if scope == "movie_version":
            covered_versions.add(target_id)
        elif scope == "series":
            covered_series.add(target_id)
    covered_movies: set[int] = set()
    for chunk in _chunks(sorted(covered_versions), _SQLITE_ID_CHUNK):
        for movie_id in (
            await db.scalars(
                select(MovieVersion.movie_id).where(MovieVersion.id.in_(chunk))
            )
        ).all():
            if movie_id is not None:
                covered_movies.add(movie_id)
    return WatchTimeContext(
        coverage=coverage,
        servers=servers,
        covered_movie_ids=covered_movies,
        covered_series_ids=covered_series,
    )


def _provider_list(
    server_ids: Iterable[int], context: WatchTimeContext
) -> tuple[list[WatchTimeProvider], datetime | None, bool, str | None]:
    providers: dict[tuple[str, int], WatchTimeProvider] = {}
    synced: list[datetime] = []
    stale = False
    sync_error: str | None = None
    for server_id in server_ids:
        info = context.servers.get(server_id)
        if info is None or info.state != "covered" or info.provider is None:
            continue
        providers[(info.provider.key, info.provider.config_id)] = info.provider
        if info.synced_at is not None:
            synced.append(info.synced_at)
        stale = stale or info.provider.stale
        if info.sync_error and sync_error is None:
            sync_error = info.sync_error
    return (
        sorted(providers.values(), key=lambda p: (p.label.casefold(), p.config_id)),
        min(synced, default=None),
        stale,
        sync_error,
    )


def _unavailable(
    reason: WatchTimeUnavailableReason, sync_error: str | None = None
) -> WatchTimeSummary:
    return WatchTimeSummary(
        seconds=None,
        recorded_plays=None,
        state="unavailable",
        unavailable_reason=reason,
        sync_error=sync_error,
    )


def _unavailable_for_target(
    key: PlaybackTargetKey, context: WatchTimeContext
) -> WatchTimeSummary:
    server_ids = context.coverage.get(key)
    if not server_ids:
        return _unavailable("unmapped")
    infos = [context.servers.get(server_id) for server_id in server_ids]
    states = [info.state for info in infos if info is not None]
    if not states:
        return _unavailable("no_provider")
    # A server with a selected provider that has never succeeded is more
    # actionable than one with no provider at all.
    if "sync_failed" in states:
        error = next(
            (info.sync_error for info in infos if info and info.state == "sync_failed"),
            None,
        )
        return _unavailable("sync_failed", error)
    if "never_synced" in states:
        return _unavailable("never_synced")
    return _unavailable("no_provider")


async def load_watch_time_summaries(
    db: AsyncSession,
    targets: Iterable[PlaybackTargetKey],
    *,
    context: WatchTimeContext | None = None,
) -> dict[PlaybackTargetKey, WatchTimeSummary]:
    """Return one display summary for every requested target."""

    ctx = context or await load_watch_time_context(db)
    keys = set(targets)
    if not keys:
        return {}
    ids_by_scope: dict[str, set[int]] = {}
    for scope, target_id in keys:
        ids_by_scope.setdefault(scope, set()).add(target_id)
    rows_by_key: dict[PlaybackTargetKey, PlaybackHistoryAggregate] = {}
    for scope, ids in ids_by_scope.items():
        for chunk in _chunks(sorted(ids), _SQLITE_ID_CHUNK):
            rows = (
                await db.scalars(
                    select(PlaybackHistoryAggregate).where(
                        PlaybackHistoryAggregate.target_scope == scope,
                        PlaybackHistoryAggregate.target_id.in_(chunk),
                    )
                )
            ).all()
            for row in rows:
                rows_by_key[(row.target_scope, row.target_id)] = row
    result: dict[PlaybackTargetKey, WatchTimeSummary] = {}
    for key in keys:
        server_ids = ctx.coverage.get(key, set())
        covered_servers = [
            server_id
            for server_id in server_ids
            if ctx.servers.get(server_id) is not None
            and ctx.servers[server_id].state == "covered"
        ]
        if not covered_servers:
            result[key] = _unavailable_for_target(key, ctx)
            continue
        providers, synced_at, stale, sync_error = _provider_list(covered_servers, ctx)
        row = rows_by_key.get(key)
        seconds = max(0, int(row.total_duration_seconds or 0)) if row else 0
        plays = max(0, int(row.play_count or 0)) if row else 0
        result[key] = WatchTimeSummary(
            seconds=seconds,
            recorded_plays=plays,
            state="recorded" if seconds > 0 else "unplayed",
            unavailable_reason=None,
            providers=providers,
            synced_at=to_utc_isoformat(synced_at) if synced_at else None,
            stale=stale,
            sync_error=sync_error,
        )
    return result


def _merge_provider_lists(
    summaries: Sequence[WatchTimeSummary],
) -> tuple[list[WatchTimeProvider], str | None, bool, str | None]:
    providers: dict[tuple[str, int], WatchTimeProvider] = {}
    synced: list[datetime] = []
    stale = False
    error: str | None = None
    for summary in summaries:
        for provider in summary.providers:
            providers[(provider.key, provider.config_id)] = provider
        parsed = _parse_datetime(summary.synced_at)
        if parsed is not None:
            synced.append(parsed)
        stale = stale or summary.stale
        if summary.sync_error and error is None:
            error = summary.sync_error
    return (
        sorted(providers.values(), key=lambda p: (p.label.casefold(), p.config_id)),
        to_utc_isoformat(min(synced)) if synced else None,
        stale,
        error,
    )


def _merge_unavailable(summaries: Sequence[WatchTimeSummary]) -> WatchTimeSummary:
    candidates = [s for s in summaries if s.state == "unavailable"]
    reason = cast(
        WatchTimeUnavailableReason,
        max(
            (s.unavailable_reason or "unmapped" for s in candidates),
            key=lambda r: _REASON_PRIORITY.get(r, 0),
            default="unmapped",
        ),
    )
    error = next(
        (s.sync_error for s in candidates if s.unavailable_reason == reason), None
    )
    return _unavailable(reason, error)


def merge_watch_time_max(summaries: Sequence[WatchTimeSummary]) -> WatchTimeSummary:
    """Merge copies sharing one play history (movie versions). Take max."""

    values = [s for s in summaries if s.state != "unavailable"]
    if not values:
        return _merge_unavailable(summaries) if summaries else _unavailable("unmapped")
    seconds = max(int(s.seconds or 0) for s in values)
    plays = max(int(s.recorded_plays or 0) for s in values)
    providers, synced_at, stale, error = _merge_provider_lists(values)
    return WatchTimeSummary(
        seconds=seconds,
        recorded_plays=plays,
        state="recorded" if seconds > 0 else "unplayed",
        providers=providers,
        synced_at=synced_at,
        stale=stale,
        sync_error=error,
    )


def merge_watch_time_sum(summaries: Sequence[WatchTimeSummary]) -> WatchTimeSummary:
    """Merge non-overlapping scopes (seasons/episodes). Sum once each."""

    if not summaries:
        return _unavailable("unmapped")
    if any(s.state == "unavailable" for s in summaries):
        return _merge_unavailable(summaries)
    seconds = sum(int(s.seconds or 0) for s in summaries)
    plays = sum(int(s.recorded_plays or 0) for s in summaries)
    providers, synced_at, stale, error = _merge_provider_lists(summaries)
    return WatchTimeSummary(
        seconds=seconds,
        recorded_plays=plays,
        state="recorded" if seconds > 0 else "unplayed",
        providers=providers,
        synced_at=synced_at,
        stale=stale,
        sync_error=error,
    )


def merge_series_scope_summaries(
    entries: Sequence[tuple[str, int | None, WatchTimeSummary]],
) -> WatchTimeSummary:
    """Merge a displayed series group using the same non-overlap rule as UI.

    ``entries`` items are ``(scope, season_id, summary)`` where scope is
    ``series``, ``season`` or ``episode``. A whole-series row covers everything
    below it; otherwise seasons cover their own episodes and orphan episodes
    count individually.
    """

    whole = next(
        (summary for scope, _season, summary in entries if scope == "series"), None
    )
    if whole is not None:
        return whole
    season_ids = {
        season_id for scope, season_id, _summary in entries if scope == "season"
    }
    chosen = [
        summary
        for scope, season_id, summary in entries
        if scope == "season" or (scope == "episode" and season_id not in season_ids)
    ]
    return merge_watch_time_sum(summaries=chosen)


def coverage_from_summaries(
    summaries: Iterable[WatchTimeSummary],
) -> WatchTimeCoverage:
    coverage = WatchTimeCoverage(unavailable_reasons={})
    for summary in summaries:
        if summary.state == "recorded":
            coverage.recorded += 1
        elif summary.state == "unplayed":
            coverage.unplayed += 1
        else:
            coverage.unavailable += 1
            reason = summary.unavailable_reason or "unmapped"
            coverage.unavailable_reasons[reason] = (
                coverage.unavailable_reasons.get(reason, 0) + 1
            )
    return coverage


def watch_time_order_expression(
    context: WatchTimeContext, media_type: MediaType
) -> tuple[Any, ColumnElement[int], ColumnElement[int | None]]:
    """Return (aggregate subquery, join key, value expression) for a list query.

    Values are exact seconds; unavailable scopes produce SQL NULL so the route
    can order them last in both directions.
    """

    if media_type is MediaType.MOVIE:
        aggregate = (
            select(
                MovieVersion.movie_id.label("media_id"),
                func.max(PlaybackHistoryAggregate.total_duration_seconds).label(
                    "seconds"
                ),
            )
            .select_from(PlaybackHistoryAggregate)
            .join(
                MovieVersion,
                and_(
                    PlaybackHistoryAggregate.target_scope == "movie_version",
                    PlaybackHistoryAggregate.target_id == MovieVersion.id,
                ),
            )
            .group_by(MovieVersion.movie_id)
            .subquery()
        )
        known = Movie.id.in_(context.covered_movie_ids)
        value = func.coalesce(aggregate.c.seconds, 0)
        return aggregate, aggregate.c.media_id, case((known, value), else_=None)

    aggregate = (
        select(
            PlaybackHistoryAggregate.target_id.label("media_id"),
            PlaybackHistoryAggregate.total_duration_seconds.label("seconds"),
        )
        .where(PlaybackHistoryAggregate.target_scope == "series")
        .subquery()
    )
    known = Series.id.in_(context.covered_series_ids)
    value = func.coalesce(aggregate.c.seconds, 0)
    return aggregate, aggregate.c.media_id, case((known, value), else_=None)
