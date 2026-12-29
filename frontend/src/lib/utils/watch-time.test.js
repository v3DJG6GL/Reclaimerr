import assert from "node:assert/strict";
import test from "node:test";

import {
  coverageFromSummaries,
  formatWatchTime,
  formatWatchTimeExact,
  mergeWatchTimeForEntries,
  mergeWatchTimeMax,
  mergeWatchTimeSum,
  spokenWatchTime,
  watchTimeSyncedLabel,
} from "./watch-time.js";

/**
 * @param {number | null} seconds
 * @param {number | null} plays
 * @param {"no_provider" | "never_synced" | "sync_failed" | "unmapped" | null} [reason]
 * @returns {import("../types/shared").WatchTimeSummary}
 */
const summary = (seconds, plays, reason = null) => ({
  seconds,
  recorded_plays: plays,
  state:
    seconds == null ? "unavailable" : seconds > 0 ? "recorded" : "unplayed",
  unavailable_reason: reason,
  providers:
    seconds == null
      ? []
      : [
          {
            key: "tautulli",
            label: "Tautulli",
            config_id: 1,
            synced_at: "2026-12-28T21:00:00Z",
            stale: false,
          },
        ],
  synced_at: seconds == null ? null : "2026-12-28T21:00:00Z",
  stale: false,
  sync_error: null,
});

test("compact watch time keeps comparable units and exact tooltip seconds", () => {
  assert.equal(formatWatchTime(0), "0m");
  assert.equal(formatWatchTime(7), "<1m");
  assert.equal(formatWatchTime(42 * 60), "42m");
  assert.equal(formatWatchTime(59 * 60 + 40), "1h");
  assert.equal(formatWatchTime(65 * 60), "1h 05m");
  assert.equal(formatWatchTime(134 * 3600 + 46 * 60 + 12), "134h 46m");
  assert.equal(formatWatchTime(1284 * 3600 + 6 * 60), "1,284h 06m");
  assert.equal(formatWatchTimeExact(134 * 3600 + 46 * 60 + 12), "134h 46m 12s");
});

test("spoken durations avoid ambiguous shorthand", () => {
  assert.equal(spokenWatchTime(0), "zero minutes of recorded watch time");
  assert.equal(
    spokenWatchTime(7),
    "less than one minute of recorded watch time",
  );
  assert.equal(
    spokenWatchTime(71 * 3600 + 24 * 60),
    "71 hours 24 minutes of recorded watch time",
  );
  assert.equal(spokenWatchTime(null), "Watch time not recorded");
});

test("movie versions take max; fanned out history is not added", () => {
  const merged = mergeWatchTimeMax([summary(5400, 12), summary(5400, 12)]);
  assert.equal(merged.seconds, 5400);
  assert.equal(merged.recorded_plays, 12);
});

test("series groups use a whole-series summary once, else non-overlapping scopes", () => {
  const shared = { media_type: "series", media_id: 1 };
  const whole = mergeWatchTimeForEntries([
    {
      ...shared,
      id: 1,
      season_id: null,
      episode_id: null,
      watch_time: summary(7200, 4),
    },
    {
      ...shared,
      id: 2,
      season_id: 1,
      episode_id: null,
      watch_time: summary(3600, 2),
    },
  ]);
  assert.equal(whole.seconds, 7200);
  const grouped = mergeWatchTimeForEntries([
    {
      ...shared,
      id: 2,
      season_id: 1,
      episode_id: null,
      watch_time: summary(3600, 2),
    },
    {
      ...shared,
      id: 3,
      season_id: 1,
      episode_id: 11,
      watch_time: summary(1800, 1),
    },
    {
      ...shared,
      id: 4,
      season_id: 2,
      episode_id: 21,
      watch_time: summary(600, 1),
    },
    {
      ...shared,
      id: 5,
      season_id: 2,
      episode_id: 22,
      watch_time: summary(900, 1),
    },
  ]);
  assert.equal(grouped.seconds, 5100);
  assert.equal(grouped.recorded_plays, 4);
});

test("unknown is never zero; zero is a real value", () => {
  assert.equal(mergeWatchTimeSum([summary(0, 0)]).state, "unplayed");
  assert.equal(
    mergeWatchTimeSum([summary(null, null, "no_provider")]).seconds,
    null,
  );
  assert.equal(
    mergeWatchTimeSum([summary(3600, 1), summary(null, null, "unmapped")])
      .unavailable_reason,
    "unmapped",
  );
  const coverage = coverageFromSummaries([
    summary(3600, 1),
    summary(0, 0),
    summary(null, null, "no_provider"),
    summary(null, null, "unmapped"),
  ]);
  assert.deepEqual(coverage, {
    recorded: 1,
    unplayed: 1,
    unavailable: 2,
    unavailable_reasons: { no_provider: 1, unmapped: 1 },
  });
});

test("sync labels are relative but never hide exact timestamp", () => {
  const now = Date.parse("2026-12-28T23:00:00Z");
  assert.equal(
    watchTimeSyncedLabel("2026-12-28T21:00:00Z", now),
    "synced 2h ago",
  );
  assert.equal(watchTimeSyncedLabel(null, now), "not synced");
});
