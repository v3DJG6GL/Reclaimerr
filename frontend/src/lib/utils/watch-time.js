/**
 * Pure watch-time formatting and merging helpers shared by library, candidate
 * and overview surfaces. Kept as JS so node:test can exercise the exact code
 * imported by Svelte components without a bundler.
 */

/** @typedef {import("../types/shared").WatchTimeSummary} WatchTimeSummary */
/** @typedef {import("../types/shared").WatchTimeProvider} WatchTimeProvider */
/** @typedef {import("../types/shared").WatchTimeCoverage} WatchTimeCoverage */
/** @typedef {import("../types/shared").ReclaimCandidateEntry} ReclaimCandidateEntry */
/** @typedef {{ id?: number, media_id?: number, media_type: string, season_id: number | null, episode_id: number | null, watch_time?: WatchTimeSummary | null }} WatchScopeEntry */

const REASON_PRIORITY = {
  unmapped: 4,
  no_provider: 3,
  sync_failed: 2,
  never_synced: 1,
};

/**
 * @param {number} seconds
 * @returns {string}
 */
export function formatWatchTime(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0m";
  if (seconds < 60) return "<1m";
  const totalMinutes = Math.round(seconds / 60);
  if (totalMinutes < 60) return `${totalMinutes}m`;
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  const hoursText = hours.toLocaleString("en-US");
  return minutes === 0
    ? `${hoursText}h`
    : `${hoursText}h ${String(minutes).padStart(2, "0")}m`;
}

/**
 * Exact h:mm:ss value for a tooltip. Kept apart from the compact label.
 * @param {number} seconds
 */
export function formatWatchTimeExact(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return hours > 0
    ? `${hours}h ${String(minutes).padStart(2, "0")}m ${String(secs).padStart(2, "0")}s`
    : `${minutes}m ${String(secs).padStart(2, "0")}s`;
}

/**
 * Spoken duration for screen readers; visible shorthand stays compact.
 * @param {number | null} seconds
 */
export function spokenWatchTime(seconds) {
  if (seconds == null) return "Watch time not recorded";
  if (seconds <= 0) return "zero minutes of recorded watch time";
  if (seconds < 60) return "less than one minute of recorded watch time";
  const totalMinutes = Math.round(seconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  const parts = [];
  if (hours) parts.push(`${hours} hour${hours === 1 ? "" : "s"}`);
  if (minutes) parts.push(`${minutes} minute${minutes === 1 ? "" : "s"}`);
  return `${parts.join(" ")} of recorded watch time`;
}

/** @param {string | null | undefined} value */
function isoEpoch(value) {
  if (!value) return null;
  const epoch = Date.parse(value);
  return Number.isNaN(epoch) ? null : epoch;
}

/** @param {string | null} left @param {string | null} right */
function earliestIso(left, right) {
  const a = isoEpoch(left);
  const b = isoEpoch(right);
  if (a == null) return right;
  if (b == null) return left;
  return a <= b ? left : right;
}

/**
 * @param {WatchTimeProvider[]} providers
 */
function combineProviders(providers) {
  /** @type {Map<string, WatchTimeProvider>} */
  const byKey = new Map();
  for (const provider of providers) {
    byKey.set(`${provider.key}:${provider.config_id}`, provider);
  }
  return [...byKey.values()].sort(
    (left, right) =>
      left.label.localeCompare(right.label, "en", { sensitivity: "base" }) ||
      left.config_id - right.config_id,
  );
}

/**
 * @param {string} reason
 * @param {string | null} syncError
 * @returns {WatchTimeSummary}
 */
export function unavailableWatchTime(reason = "unmapped", syncError = null) {
  return {
    seconds: null,
    recorded_plays: null,
    state: "unavailable",
    unavailable_reason: /** @type {WatchTimeSummary["unavailable_reason"]} */ (
      reason
    ),
    providers: [],
    synced_at: null,
    stale: false,
    sync_error: syncError,
  };
}

/**
 * @param {Array<WatchTimeSummary | null | undefined>} values
 * @returns {WatchTimeSummary}
 */
function unavailableFrom(values) {
  const unavailable = values
    .filter((value) => value != null && value.state === "unavailable")
    .map((value) => /** @type {WatchTimeSummary} */ (value));
  if (unavailable.length === 0) return unavailableWatchTime("unmapped");
  const strongest = unavailable.reduce((best, current) => {
    const bestRank =
      REASON_PRIORITY[best.unavailable_reason ?? "unmapped"] ?? 0;
    const currentRank =
      REASON_PRIORITY[current.unavailable_reason ?? "unmapped"] ?? 0;
    return currentRank > bestRank ? current : best;
  });
  return unavailableWatchTime(
    strongest.unavailable_reason ?? "unmapped",
    strongest.sync_error,
  );
}

/**
 * Merge summaries covering the same plays: movie versions share one history,
 * so take the maximum (the aggregate is fanned out to every version).
 * @param {Array<WatchTimeSummary | null | undefined>} values
 * @returns {WatchTimeSummary}
 */
export function mergeWatchTimeMax(values) {
  const present = values.filter(
    /** @returns {value is WatchTimeSummary} */ (value) =>
      value != null && value.state !== "unavailable",
  );
  if (present.length === 0) {
    return values.length > 0
      ? unavailableFrom(values)
      : unavailableWatchTime("unmapped");
  }
  const seconds = Math.max(...present.map((value) => value.seconds ?? 0));
  const plays = Math.max(...present.map((value) => value.recorded_plays ?? 0));
  const providers = combineProviders(
    present.flatMap((value) => value.providers),
  );
  const stale = present.some((value) => value.stale);
  return {
    seconds,
    recorded_plays: plays,
    state: seconds > 0 ? "recorded" : "unplayed",
    unavailable_reason: null,
    providers,
    synced_at: present.reduce(
      (earliest, value) => earliestIso(earliest, value.synced_at),
      /** @type {string | null} */ (null),
    ),
    stale,
    sync_error: present.find((value) => value.sync_error)?.sync_error ?? null,
  };
}

/**
 * Merge ranges whose histories do not overlap (seasons/episodes): sum each
 * scope once. One unavailable member makes the total unavailable.
 * @param {Array<WatchTimeSummary | null | undefined>} values
 * @returns {WatchTimeSummary}
 */
export function mergeWatchTimeSum(values) {
  if (values.length === 0) return unavailableWatchTime("unmapped");
  if (values.some((value) => value == null || value.state === "unavailable")) {
    return unavailableFrom(values);
  }
  const present = /** @type {WatchTimeSummary[]} */ (values);
  const seconds = present.reduce(
    (total, value) => total + (value.seconds ?? 0),
    0,
  );
  const plays = present.reduce(
    (total, value) => total + (value.recorded_plays ?? 0),
    0,
  );
  const providers = combineProviders(
    present.flatMap((value) => value.providers),
  );
  return {
    seconds,
    recorded_plays: plays,
    state: seconds > 0 ? "recorded" : "unplayed",
    unavailable_reason: null,
    providers,
    synced_at: present.reduce(
      (earliest, value) => earliestIso(earliest, value.synced_at),
      /** @type {string | null} */ (null),
    ),
    stale: present.some((value) => value.stale),
    sync_error: present.find((value) => value.sync_error)?.sync_error ?? null,
  };
}

/**
 * Entries whose candidate plays do not overlap inside one series group.
 * Mirrors the historical watcher merge rule in view-utils.ts.
 * @param {WatchScopeEntry[]} entries
 */
export function nonOverlappingSeriesEntries(entries) {
  const whole = entries.find(
    (entry) => entry.season_id == null && entry.episode_id == null,
  );
  if (whole) return [whole];
  const seasonIds = new Set(
    entries
      .filter((entry) => entry.episode_id == null && entry.season_id != null)
      .map((entry) => entry.season_id),
  );
  return entries.filter(
    (entry) => entry.episode_id == null || !seasonIds.has(entry.season_id),
  );
}

/**
 * Merge API watch-time summaries for a displayed candidate row/group.
 * A whole-series candidate wins; otherwise seasons cover their episodes.
 * Movie versions share their movie's history and take the max.
 * @param {WatchScopeEntry[]} entries
 * @returns {WatchTimeSummary}
 */
export function mergeWatchTimeForEntries(entries) {
  if (entries.length === 0) return unavailableWatchTime("unmapped");
  const isSeries = entries.some((entry) => entry.media_type === "series");
  if (!isSeries) {
    return mergeWatchTimeMax(entries.map((entry) => entry.watch_time));
  }
  const whole = entries.find(
    (entry) => entry.season_id == null && entry.episode_id == null,
  );
  if (whole) return whole.watch_time ?? unavailableWatchTime("unmapped");
  const chosen = nonOverlappingSeriesEntries(entries);
  return mergeWatchTimeSum(chosen.map((entry) => entry.watch_time));
}

/**
 * @param {Iterable<WatchTimeSummary>} summaries
 * @returns {WatchTimeCoverage}
 */
export function coverageFromSummaries(summaries) {
  /** @type {WatchTimeCoverage} */
  const coverage = {
    recorded: 0,
    unplayed: 0,
    unavailable: 0,
    unavailable_reasons: {},
  };
  for (const summary of summaries) {
    if (summary.state === "recorded") coverage.recorded += 1;
    else if (summary.state === "unplayed") coverage.unplayed += 1;
    else {
      coverage.unavailable += 1;
      const reason = summary.unavailable_reason ?? "unmapped";
      coverage.unavailable_reasons[reason] =
        (coverage.unavailable_reasons[reason] ?? 0) + 1;
    }
  }
  return coverage;
}

/**
 * Relative freshness label for provider chips/pills. Exact timestamp stays in
 * the title attribute so the short label never hides the fact.
 * @param {string | null} iso
 * @param {number} [now]
 */
export function watchTimeSyncedLabel(iso, now = Date.now()) {
  const epoch = isoEpoch(iso);
  if (epoch == null) return "not synced";
  const minutes = Math.max(0, Math.round((now - epoch) / 60_000));
  if (minutes < 2) return "synced just now";
  if (minutes < 60) return `synced ${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `synced ${hours}h ago`;
  const days = Math.round(hours / 24);
  return `synced ${days}d ago`;
}

/**
 * @param {WatchTimeSummary | null | undefined} summary
 */
export function watchTimeProviderLabel(summary) {
  return (summary?.providers ?? [])
    .map((provider) => provider.label)
    .join(", ");
}

/**
 * @param {WatchTimeSummary} summary
 */
export function watchTimeCanOpenProvider(summary) {
  return summary.state !== "unavailable" && summary.providers.length > 0;
}
