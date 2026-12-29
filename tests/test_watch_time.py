from __future__ import annotations

import asyncio
import csv
import io
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.api.routes.media import get_candidates, get_movies, get_series
from backend.database import Base
from backend.database.models import (
    Episode,
    Movie,
    MovieVersion,
    PlaybackHistoryAggregate,
    PlaybackHistoryEvent,
    ReclaimCandidate,
    Season,
    Series,
    SeriesServiceRef,
    ServiceConfig,
    User,
)
from backend.enums import MediaType, Service, UserRole
from backend.models.media import WatchTimeSummary
from backend.services.watch_time import (
    load_watch_time_context,
    load_watch_time_summaries,
    merge_series_scope_summaries,
    merge_watch_time_max,
)


def _admin() -> User:
    return User(
        username="admin", password_hash="x", role=UserRole.ADMIN, permissions=[]
    )


async def _engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine


async def _seed_plex_library(db: AsyncSession) -> dict[str, int]:
    plex = ServiceConfig(
        service_type=Service.PLEX,
        name="Plex",
        base_url="http://plex",
        api_key="x",
        enabled=True,
        is_main=True,
    )
    db.add(plex)
    await db.flush()
    tautulli = ServiceConfig(
        service_type=Service.TAUTULLI,
        name="Tautulli",
        base_url="http://tautulli",
        api_key="x",
        enabled=True,
        extra_settings={
            **(await _noop()),
            "plex_service_config_id": plex.id,
            "playback_history_sync": {
                "provider": "tautulli",
                "observed_service": "plex",
                "observed_config_id": plex.id,
                "available": True,
                "last_success_at": "2026-12-28T21:00:00",
                "last_attempt_at": "2026-12-28T21:05:00",
            },
        },
    )
    db.add(tautulli)

    recorded = Movie(title="Recorded", tmdb_id=1, year=2020, size=100, view_count=7)
    unplayed = Movie(title="Unplayed", tmdb_id=2, year=2021, size=100)
    recorded.added_at = datetime(2025, 1, 1, tzinfo=UTC)
    unplayed.added_at = datetime(2025, 1, 1, tzinfo=UTC)
    db.add_all([recorded, unplayed])
    await db.flush()
    recorded_v1 = MovieVersion(
        movie_id=recorded.id,
        service=Service.PLEX,
        service_item_id="m-recorded-1",
        service_media_id="media-recorded-1",
        library_id="movies",
        library_name="Movies",
        size=50,
    )
    recorded_v2 = MovieVersion(
        movie_id=recorded.id,
        service=Service.PLEX,
        service_item_id="m-recorded-2",
        service_media_id="media-recorded-2",
        library_id="movies",
        library_name="Movies",
        size=50,
    )
    unplayed_v = MovieVersion(
        movie_id=unplayed.id,
        service=Service.PLEX,
        service_item_id="m-unplayed",
        service_media_id="media-unplayed",
        library_id="movies",
        library_name="Movies",
        size=100,
    )
    db.add_all([recorded_v1, recorded_v2, unplayed_v])

    series = Series(title="Recorded Show", tmdb_id=11, year=2020, size=200)
    series.added_at = datetime(2025, 1, 1, tzinfo=UTC)
    db.add(series)
    await db.flush()
    ref = SeriesServiceRef(
        series_id=series.id,
        service=Service.PLEX,
        service_id="show-1",
        library_id="series",
        library_name="Series",
    )
    season1 = Season(series_id=series.id, season_number=1, size=100)
    db.add_all([ref, season1])
    await db.flush()
    episode1 = Episode(
        season_id=season1.id,
        episode_number=1,
        name="One",
        size=50,
        plex_rating_key="ep-1",
    )
    episode2 = Episode(
        season_id=season1.id,
        episode_number=2,
        name="Two",
        size=50,
        plex_rating_key="ep-2",
    )
    db.add_all([episode1, episode2])
    await db.flush()

    # Every version receives the fanned-out movie history. The UI must take max.
    for version in (recorded_v1, recorded_v2):
        db.add(
            PlaybackHistoryAggregate(
                target_scope="movie_version",
                target_id=version.id,
                media_type=MediaType.MOVIE,
                play_count=12,
                total_duration_seconds=5400,
                unique_user_count=2,
                usernames=["alice", "bob"],
                last_activity_at=datetime(2026, 12, 20, tzinfo=UTC),
            )
        )
    db.add_all(
        [
            PlaybackHistoryAggregate(
                target_scope="series",
                target_id=series.id,
                media_type=MediaType.SERIES,
                play_count=4,
                total_duration_seconds=7200,
                unique_user_count=2,
                usernames=["alice", "bob"],
            ),
            PlaybackHistoryAggregate(
                target_scope="season",
                target_id=season1.id,
                media_type=MediaType.SERIES,
                play_count=2,
                total_duration_seconds=3600,
                unique_user_count=1,
                usernames=["alice"],
            ),
            PlaybackHistoryAggregate(
                target_scope="episode",
                target_id=episode1.id,
                media_type=MediaType.SERIES,
                play_count=1,
                total_duration_seconds=1800,
                unique_user_count=1,
                usernames=["alice"],
            ),
        ]
    )
    db.add_all(
        [
            PlaybackHistoryEvent(
                source_service=Service.TAUTULLI,
                source_service_config_id=tautulli.id,
                source_event_key="e1",
                source_item_id="m-recorded-1",
                provider_media_type="movie",
                played_at=datetime(2026, 12, 20, tzinfo=UTC),
                duration_seconds=5400,
                observed_service=Service.PLEX,
                observed_service_config_id=plex.id,
                source_username="alice",
                movie_id=recorded.id,
            ),
            PlaybackHistoryEvent(
                source_service=Service.TAUTULLI,
                source_service_config_id=tautulli.id,
                source_event_key="e2",
                source_item_id="m-recorded-1",
                provider_media_type="movie",
                played_at=datetime(2026, 12, 19, tzinfo=UTC),
                duration_seconds=0,
                observed_service=Service.PLEX,
                observed_service_config_id=plex.id,
                source_username="bob",
                movie_id=recorded.id,
            ),
        ]
    )
    db.add_all(
        [
            ReclaimCandidate(
                media_type=MediaType.MOVIE,
                matched_rule_ids=[1],
                matched_criteria={},
                reason="rule",
                reason_data=[],
                movie_id=recorded.id,
                estimated_space_bytes=100,
            ),
            ReclaimCandidate(
                media_type=MediaType.MOVIE,
                matched_rule_ids=[1],
                matched_criteria={},
                reason="rule",
                reason_data=[],
                movie_id=unplayed.id,
                estimated_space_bytes=100,
            ),
        ]
    )
    await db.commit()
    return {
        "plex": plex.id,
        "recorded_movie": recorded.id,
        "unplayed_movie": unplayed.id,
        "series": series.id,
        "season": season1.id,
        "episode": episode1.id,
    }


async def _noop() -> dict[str, Any]:
    return {}


def test_movies_media_sort_and_summary_fields() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            await _seed_plex_library(db)
            desc = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            assert [m.title for m in desc.items] == ["Recorded", "Unplayed"]
            assert desc.items[0].watch_time is not None
            assert desc.items[0].watch_time.seconds == 5400  # max across 2 versions
            assert desc.items[0].watch_time.recorded_plays == 12
            assert [u.name for u in desc.items[0].playback_watchers.users] == [
                "alice",
                "bob",
            ]
            assert desc.items[1].watch_time.state == "unplayed"
            assert desc.items[1].watch_time.seconds == 0
            assert desc.watch_time_coverage.recorded == 1
            assert desc.watch_time_coverage.unplayed == 1
            asc = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="asc",
                search=None,
                candidates_only=False,
            )
            assert [m.title for m in asc.items] == ["Unplayed", "Recorded"]
        await engine.dispose()

    asyncio.run(run())


def test_series_media_sort_and_watchers() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            await _seed_plex_library(db)
            response = await get_series(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            assert len(response.items) == 1
            item = response.items[0]
            assert item.watch_time.seconds == 7200
            assert item.watch_time.recorded_plays == 4
            assert item.watch_time.providers[0].label == "Tautulli"
            assert item.playback_watchers is not None
            assert item.playback_watchers.user_count == 2
        await engine.dispose()

    asyncio.run(run())


def test_candidates_sort_and_coverage() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            await _seed_plex_library(db)
            desc = await get_candidates(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                media_type=None,
                rule_id=None,
            )
            assert [c.media_title for c in desc.items] == ["Recorded", "Unplayed"]
            assert desc.items[0].watch_time.seconds == 5400
            assert desc.watch_time_coverage.recorded == 1
            assert desc.watch_time_coverage.unplayed == 1
            asc = await get_candidates(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="asc",
                search=None,
                media_type=None,
                rule_id=None,
            )
            assert [c.media_title for c in asc.items] == ["Unplayed", "Recorded"]
        await engine.dispose()

    asyncio.run(run())


def test_no_provider_is_unavailable_and_sorts_last_both_ways() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            plex = ServiceConfig(
                service_type=Service.PLEX,
                name="Plex",
                base_url="http://plex",
                api_key="x",
                enabled=True,
                is_main=True,
            )
            db.add(plex)
            await db.flush()
            titles = ["Zulu", "Alpha"]
            for index, title in enumerate(titles, start=1):
                movie = Movie(title=title, tmdb_id=index, size=10)
                movie.added_at = datetime(2025, 1, 1, tzinfo=UTC)
                db.add(movie)
                await db.flush()
                db.add(
                    MovieVersion(
                        movie_id=movie.id,
                        service=Service.PLEX,
                        service_item_id=f"m{index}",
                        service_media_id=f"v{index}",
                        library_id="movies",
                        library_name="Movies",
                        size=10,
                    )
                )
                db.add(
                    ReclaimCandidate(
                        media_type=MediaType.MOVIE,
                        matched_rule_ids=[],
                        matched_criteria={},
                        reason="r",
                        reason_data=[],
                        movie_id=movie.id,
                        estimated_space_bytes=10,
                    )
                )
            await db.commit()
            desc = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            asc = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="asc",
                search=None,
                candidates_only=False,
            )
            assert [m.title for m in desc.items] == ["Alpha", "Zulu"]
            assert [m.title for m in asc.items] == ["Alpha", "Zulu"]
            assert desc.items[0].watch_time.state == "unavailable"
            assert desc.items[0].watch_time.unavailable_reason == "no_provider"
            assert desc.items[0].watch_time.seconds is None
            assert desc.watch_time_coverage.unavailable == 2
        await engine.dispose()

    asyncio.run(run())


def test_never_synced_and_stale_provider_states() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            jellyfin = ServiceConfig(
                service_type=Service.JELLYFIN,
                name="Jellyfin",
                base_url="http://jf",
                api_key="x",
                enabled=True,
                is_main=True,
            )
            db.add(jellyfin)
            await db.flush()
            movie = Movie(title="Film", tmdb_id=1, size=10)
            db.add(movie)
            await db.flush()
            db.add(
                MovieVersion(
                    movie_id=movie.id,
                    service=Service.JELLYFIN,
                    service_item_id="m1",
                    service_media_id="v1",
                    library_id="movies",
                    library_name="Movies",
                    size=10,
                )
            )
            await db.commit()
            ctx = await load_watch_time_context(db)
            summary = (
                await load_watch_time_summaries(db, [("movie_version", 1)], context=ctx)
            )[("movie_version", 1)]
            assert summary.state == "unavailable"
            assert summary.unavailable_reason == "never_synced"
        await engine.dispose()

    asyncio.run(run())


def test_tracearr_binding_sync_state_provides_watch_time() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            jellyfin = ServiceConfig(
                service_type=Service.JELLYFIN,
                name="Jellyfin",
                base_url="http://jf",
                api_key="x",
                enabled=True,
                is_main=True,
                extra_settings={"playback_history_provider": "tracearr"},
            )
            db.add(jellyfin)
            await db.flush()
            remote_id = "21e11e23-901f-4e6f-910c-8a79fb5cb557"
            sync_time = "2026-12-29T09:46:12.614871"
            db.add(
                ServiceConfig(
                    service_type=Service.TRACEARR,
                    name="Tracearr",
                    base_url="http://tracearr",
                    api_key="x",
                    enabled=True,
                    extra_settings={
                        "server_bindings": [
                            {
                                "service_config_id": jellyfin.id,
                                "server_type": "jellyfin",
                                "tracearr_server_id": remote_id,
                            }
                        ],
                        "playback_history_sync": {
                            "provider": "tracearr",
                            "bindings": {
                                remote_id: {
                                    "available": True,
                                    "last_attempt_at": sync_time,
                                    "last_success_at": sync_time,
                                    "last_error": None,
                                    "format_version": 5,
                                    "observed_service": "jellyfin",
                                    "service_config_id": jellyfin.id,
                                }
                            },
                        },
                    },
                )
            )
            movie = Movie(title="Recorded", tmdb_id=1, size=10)
            db.add(movie)
            await db.flush()
            version = MovieVersion(
                movie_id=movie.id,
                service=Service.JELLYFIN,
                service_item_id="m1",
                service_media_id="v1",
                library_id="movies",
                library_name="Movies",
                size=10,
            )
            db.add(version)
            await db.flush()
            db.add(
                PlaybackHistoryAggregate(
                    target_scope="movie_version",
                    target_id=version.id,
                    media_type=MediaType.MOVIE,
                    play_count=3,
                    total_duration_seconds=5400,
                )
            )
            await db.commit()

            response = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            item = response.items[0]
            assert item.watch_time is not None
            assert item.watch_time.state == "recorded"
            assert item.watch_time.seconds == 5400
            assert item.watch_time.recorded_plays == 3
            assert item.watch_time.unavailable_reason is None
            assert item.watch_time.providers[0].key == "tracearr"
            assert item.watch_time.providers[0].label == "Tracearr"
            assert item.watch_time.synced_at is not None
            assert item.watch_time.synced_at.startswith("2026-12-29T09:46:12")
            assert response.watch_time_coverage.recorded == 1
            assert response.watch_time_coverage.unavailable == 0
        await engine.dispose()

    asyncio.run(run())


def test_tracearr_binding_failure_keeps_stored_total_stale() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            jellyfin = ServiceConfig(
                service_type=Service.JELLYFIN,
                name="Jellyfin",
                base_url="http://jf",
                api_key="x",
                enabled=True,
                is_main=True,
                extra_settings={"playback_history_provider": "tracearr"},
            )
            db.add(jellyfin)
            await db.flush()
            remote_id = "21e11e23-901f-4e6f-910c-8a79fb5cb557"
            db.add(
                ServiceConfig(
                    service_type=Service.TRACEARR,
                    name="Tracearr",
                    base_url="http://tracearr",
                    api_key="x",
                    enabled=True,
                    extra_settings={
                        "server_bindings": [
                            {
                                "service_config_id": jellyfin.id,
                                "server_type": "jellyfin",
                                "tracearr_server_id": remote_id,
                            }
                        ],
                        "playback_history_sync": {
                            "provider": "tracearr",
                            "bindings": {
                                remote_id: {
                                    "available": False,
                                    "last_attempt_at": "2026-12-29T10:00:00",
                                    "last_success_at": "2026-12-28T21:00:00",
                                    "last_error": "HTTP 503 from Tracearr",
                                    "observed_service": "jellyfin",
                                    "service_config_id": jellyfin.id,
                                }
                            },
                        },
                    },
                )
            )
            movie = Movie(title="Recorded", tmdb_id=1, size=10)
            db.add(movie)
            await db.flush()
            version = MovieVersion(
                movie_id=movie.id,
                service=Service.JELLYFIN,
                service_item_id="m1",
                service_media_id="v1",
                library_id="movies",
                library_name="Movies",
                size=10,
            )
            db.add(version)
            await db.flush()
            db.add(
                PlaybackHistoryAggregate(
                    target_scope="movie_version",
                    target_id=version.id,
                    media_type=MediaType.MOVIE,
                    play_count=1,
                    total_duration_seconds=1800,
                )
            )
            await db.commit()

            response = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            item = response.items[0]
            assert item.watch_time is not None
            assert item.watch_time.seconds == 1800
            assert item.watch_time.stale is True
            assert item.watch_time.sync_error == "HTTP 503 from Tracearr"
            assert item.watch_time.providers[0].stale is True
        await engine.dispose()

    asyncio.run(run())


def test_merge_rules_do_not_double_count() -> None:
    def summary(seconds: int, plays: int, label: str = "Tautulli") -> WatchTimeSummary:
        return WatchTimeSummary(
            seconds=seconds,
            recorded_plays=plays,
            state="recorded" if seconds > 0 else "unplayed",
            providers=[{"key": "tautulli", "label": label, "config_id": 1}],
        )

    assert merge_watch_time_max([summary(100, 2), summary(100, 2)]).seconds == 100
    # Whole series covers its seasons and episodes once.
    whole = merge_series_scope_summaries(
        [
            ("series", None, summary(200, 4)),
            ("season", 1, summary(200, 4)),
            ("episode", 1, summary(100, 2)),
        ]
    )
    assert whole.seconds == 200 and whole.recorded_plays == 4
    # Without a whole-series row, seasons cover their episodes, orphans count.
    grouped = merge_series_scope_summaries(
        [
            ("season", 1, summary(100, 2)),
            ("episode", 1, summary(100, 2)),
            ("episode", 1, summary(50, 1)),
            ("episode", 9, summary(25, 1)),
        ]
    )
    assert grouped.seconds == 125 and grouped.recorded_plays == 3


def test_stale_provider_keeps_stored_total_and_reports_failure() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            await _seed_plex_library(db)
            tautulli = (
                await db.scalars(
                    select(ServiceConfig).where(
                        ServiceConfig.service_type == Service.TAUTULLI
                    )
                )
            ).one()
            state = dict(tautulli.extra_settings or {})
            sync = dict(state["playback_history_sync"])
            sync["available"] = False
            sync["last_error"] = "HTTP 503 from Tautulli"
            state["playback_history_sync"] = sync
            tautulli.extra_settings = state
            await db.commit()
            response = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=25,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            recorded = next(m for m in response.items if m.title == "Recorded")
            assert recorded.watch_time.stale is True
            assert recorded.watch_time.seconds == 5400
            assert recorded.watch_time.sync_error == "HTTP 503 from Tautulli"
            assert recorded.watch_time.providers[0].stale is True
        await engine.dispose()

    asyncio.run(run())


def test_failed_first_sync_is_unavailable_with_reason() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            plex = ServiceConfig(
                service_type=Service.PLEX,
                name="Plex",
                base_url="http://plex",
                api_key="x",
                enabled=True,
                is_main=True,
            )
            db.add(plex)
            await db.flush()
            db.add(
                ServiceConfig(
                    service_type=Service.TAUTULLI,
                    name="Tautulli",
                    base_url="http://tautulli",
                    api_key="x",
                    enabled=True,
                    extra_settings={
                        "plex_service_config_id": plex.id,
                        "playback_history_sync": {
                            "provider": "tautulli",
                            "observed_service": "plex",
                            "observed_config_id": plex.id,
                            "available": False,
                            "last_attempt_at": "2026-12-28T21:05:00",
                            "last_error": "Could not connect",
                        },
                    },
                )
            )
            movie = Movie(title="Film", tmdb_id=1, size=10)
            db.add(movie)
            await db.flush()
            version = MovieVersion(
                movie_id=movie.id,
                service=Service.PLEX,
                service_item_id="m1",
                service_media_id="v1",
                library_id="movies",
                library_name="Movies",
                size=10,
            )
            db.add(version)
            await db.commit()
            ctx = await load_watch_time_context(db)
            summary = (
                await load_watch_time_summaries(
                    db, [("movie_version", version.id)], context=ctx
                )
            )[("movie_version", version.id)]
            assert summary.state == "unavailable"
            assert summary.unavailable_reason == "sync_failed"
            assert summary.sync_error == "Could not connect"
        await engine.dispose()

    asyncio.run(run())


def test_watch_time_paginates_after_sorting_with_zero_before_unknown() -> None:
    async def run() -> None:
        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            plex = ServiceConfig(
                service_type=Service.PLEX,
                name="Plex",
                base_url="http://plex",
                api_key="x",
                enabled=True,
                is_main=True,
            )
            db.add(plex)
            await db.flush()
            db.add(
                ServiceConfig(
                    service_type=Service.TAUTULLI,
                    name="Tautulli",
                    base_url="http://tautulli",
                    api_key="x",
                    enabled=True,
                    extra_settings={
                        "plex_service_config_id": plex.id,
                        "playback_history_sync": {
                            "provider": "tautulli",
                            "observed_service": "plex",
                            "observed_config_id": plex.id,
                            "available": True,
                            "last_success_at": "2026-12-28T21:00:00",
                        },
                    },
                )
            )
            data = [
                ("Bravo", 7200),
                ("Alpha", 0),
                ("Echo", 60),
                ("Delta", 7200),
                ("Foxtrot", 3600),
                ("Charlie", 1800),
            ]
            for index, (title, seconds) in enumerate(data, start=1):
                movie = Movie(title=title, tmdb_id=index, size=10)
                db.add(movie)
                await db.flush()
                version = MovieVersion(
                    movie_id=movie.id,
                    service=Service.PLEX,
                    service_item_id=f"item-{index}",
                    service_media_id=f"media-{index}",
                    library_id="movies",
                    library_name="Movies",
                    size=10,
                )
                db.add(version)
                await db.flush()
                if seconds > 0:
                    db.add(
                        PlaybackHistoryAggregate(
                            target_scope="movie_version",
                            target_id=version.id,
                            media_type=MediaType.MOVIE,
                            play_count=1,
                            total_duration_seconds=seconds,
                        )
                    )
            await db.commit()

            desc1 = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=2,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            desc2 = await get_movies(
                _admin(),
                db,
                page=2,
                per_page=2,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            desc3 = await get_movies(
                _admin(),
                db,
                page=3,
                per_page=2,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                candidates_only=False,
            )
            # Ties on seconds fall back to title; zero is known and follows
            # positives; no unavailable values exist in this dataset.
            assert [m.title for m in desc1.items] == ["Bravo", "Delta"]
            assert [m.title for m in desc2.items] == ["Foxtrot", "Charlie"]
            assert [m.title for m in desc3.items] == ["Echo", "Alpha"]
            assert desc1.total == 6 and desc1.total_pages == 3

            asc = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=10,
                sort_by="watch_time",
                sort_order="asc",
                search=None,
                candidates_only=False,
            )
            assert [m.title for m in asc.items] == [
                "Alpha",
                "Echo",
                "Charlie",
                "Foxtrot",
                "Bravo",
                "Delta",
            ]

            search = await get_movies(
                _admin(),
                db,
                page=1,
                per_page=2,
                sort_by="watch_time",
                sort_order="desc",
                search="a",
                candidates_only=False,
            )
            assert search.total == 4  # Bravo, Alpha, Delta, Charlie contain a
            assert [m.title for m in search.items] == ["Bravo", "Delta"]
        await engine.dispose()

    asyncio.run(run())


def test_candidate_csv_appends_exact_watch_time_columns() -> None:
    async def run() -> None:
        from backend.api.routes.media import export_candidates

        engine = await _engine()
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with maker() as db:
            await _seed_plex_library(db)
            response = await export_candidates(
                _admin(),
                db,
                sort_by="watch_time",
                sort_order="desc",
                search=None,
                media_type=None,
                rule_id=None,
            )
            body = bytes(response.body).decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(body)))
            assert list(rows[0])[-5:] == [
                "Watch time (seconds)",
                "Watch time (h:mm)",
                "Watch time state",
                "Watch time source",
                "Recorded plays",
            ]
            by_title = {row["Title"]: row for row in rows}
            assert (
                by_title["Recorded"]["Watch time (seconds)"],
                by_title["Recorded"]["Watch time (h:mm)"],
                by_title["Recorded"]["Watch time state"],
                by_title["Recorded"]["Recorded plays"],
            ) == ("5400", "1h 30m", "recorded", "12")
            assert (
                by_title["Unplayed"]["Watch time (seconds)"],
                by_title["Unplayed"]["Watch time (h:mm)"],
                by_title["Unplayed"]["Watch time state"],
                by_title["Unplayed"]["Recorded plays"],
            ) == ("0", "0m", "unplayed", "0")
        await engine.dispose()

    asyncio.run(run())
