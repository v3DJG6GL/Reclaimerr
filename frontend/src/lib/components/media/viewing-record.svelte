<script lang="ts">
  import WatchTimeReadout from "$lib/components/media/watch-time-readout.svelte";
  import type {
    CandidatePlaybackWatchers,
    WatchTimeSummary,
  } from "$lib/types/shared";
  import { formatDateToLocaleString } from "$lib/utils/date";
  import {
    watchTimeProviderLabel,
    watchTimeSyncedLabel,
  } from "$lib/utils/watch-time";
  import Check from "@lucide/svelte/icons/check";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import HelpCircle from "@lucide/svelte/icons/circle-help";
  import Settings2 from "@lucide/svelte/icons/settings-2";

  interface Props {
    summary: WatchTimeSummary | null | undefined;
    viewCount: number;
    lastViewedAt: string | null;
    watchers?: CandidatePlaybackWatchers | null;
    /** Media-server service keys for precise setup copy: plex, jellyfin, emby. */
    serviceTypes?: string[];
  }

  let {
    summary,
    viewCount,
    lastViewedAt,
    watchers,
    serviceTypes = [],
  }: Props = $props();

  const unavailable = $derived(!summary || summary.state === "unavailable");
  const seconds = $derived(summary?.seconds ?? null);
  const providers = $derived(summary?.providers ?? []);
  const recorded = $derived(!unavailable && (seconds ?? 0) > 0);
  const zero = $derived(!unavailable && (seconds ?? 0) <= 0);
  const ceilingHours = $derived(
    Math.max(12, Math.ceil((seconds ?? 0) / 3600 / 12) * 12),
  );
  const fillPercent = $derived(
    ceilingHours > 0
      ? Math.min(100, ((seconds ?? 0) / (ceilingHours * 3600)) * 100)
      : 0,
  );
  const axisStep = $derived(Math.ceil(ceilingHours / 6));
  const axisLabels = $derived(
    Array.from({ length: 7 }, (_, index) => `${index * axisStep}h`),
  );
  const syncLabel = $derived(watchTimeSyncedLabel(summary?.synced_at ?? null));
  const providerLine = $derived(watchTimeProviderLabel(summary));

  const hasPlex = $derived(serviceTypes.includes("plex"));
  const hasNative = $derived(
    serviceTypes.some(
      (service) => service === "jellyfin" || service === "emby",
    ),
  );
  const setupHint = $derived.by(() => {
    if (hasPlex && hasNative)
      return "Tautulli or Tracearr (Plex), or Playback Reporting (Jellyfin/Emby)";
    if (hasPlex) return "Tautulli or Tracearr";
    if (hasNative) return "Playback Reporting";
    return "your media server's playback history";
  });

  const unavailableTitle = $derived.by(() => {
    switch (summary?.unavailable_reason) {
      case "never_synced":
        return "History provider not synced yet";
      case "sync_failed":
        return "History sync failed";
      case "unmapped":
        return "Viewing history is not matched";
      default:
        return "No playback history";
    }
  });

  const MAX_CHIPS = 5;
  const users = $derived(watchers?.users ?? []);
  const shownUsers = $derived(users.slice(0, MAX_CHIPS));
  const hiddenUsers = $derived(users.slice(MAX_CHIPS));
  const unnamedCount = $derived(
    Math.max(0, (watchers?.user_count ?? 0) - users.length),
  );
  const hiddenTitle = $derived(
    hiddenUsers
      .map((user) =>
        user.play_count == null
          ? user.name
          : `${user.name} (${user.play_count})`,
      )
      .join(", "),
  );

  function initials(name: string): string {
    const words = name.trim().split(/\s+/).filter(Boolean);
    const letters =
      words.length > 1 ? [words[0][0], words.at(-1)?.[0]] : [name[0]];
    return letters.filter(Boolean).join("").toUpperCase().slice(0, 2) || "?";
  }

  function chipTitle(index: number): string | undefined {
    const user = shownUsers[index];
    if (!user) return undefined;
    const last = user.last_activity_at
      ? `Last played ${formatDateToLocaleString(user.last_activity_at)}`
      : null;
    const count =
      user.play_count == null
        ? "Marked watched on the media server"
        : `${user.play_count} recorded ${user.play_count === 1 ? "play" : "plays"}`;
    return last ? `${count} · ${last}` : count;
  }
</script>

<section
  class="viewing-record {unavailable ? 'is-empty' : ''}"
  aria-label="Viewing record"
>
  <div class="vr-head">
    <div class="vr-label">
      Viewing record
      <span
        class="vr-help"
        role="img"
        aria-label="Watch time is total playback recorded by imported history across all viewers. Partial plays count. Server watch count and recorded plays are separate facts."
        title="Watch time is total playback recorded by imported history across all viewers. Partial plays count. Server watch count and recorded plays are separate facts."
      >
        <HelpCircle class="size-3.5" aria-hidden="true" />
      </span>
    </div>
    {#if unavailable}
      <span class="vr-source is-muted">
        <i class="vr-dot dashed"></i>{unavailableTitle}
      </span>
    {:else}
      <span
        class="vr-source {summary?.stale ? 'is-stale' : ''}"
        title={summary?.sync_error ?? undefined}
      >
        <i class="vr-dot {summary?.stale ? 'warn' : ''}"></i>
        {providerLine} · {syncLabel}
        {#if summary?.sync_error}<span class="vr-sync-note">
            last sync failed
          </span>{/if}
        <ExternalLink class="size-3" aria-hidden="true" />
      </span>
    {/if}
  </div>

  <div class="vr-main">
    <div class="vr-big">
      <WatchTimeReadout {summary} variant="hero" unknownLabel="Not recorded" />
      <span class="vr-unit">
        {#if unavailable}
          watch time not tracked for this {hasNative && !hasPlex
            ? "server"
            : "copy"}
        {:else if zero}
          no plays recorded · all viewers
        {:else}
          total watch time · all viewers
        {/if}
      </span>
    </div>
    <div class="vr-metrics">
      <div class="vr-metric">
        <span class="vr-metric-key">Watch count</span>
        <span class="vr-metric-value">
          {viewCount}
          {viewCount === 1 ? "view" : "views"}
          <small>media server</small>
        </span>
      </div>
      {#if !unavailable}
        <div class="vr-metric">
          <span class="vr-metric-key">Recorded plays</span>
          <span class="vr-metric-value mono">
            {summary?.recorded_plays ?? 0}
            <small>sessions</small>
          </span>
        </div>
      {/if}
      <div class="vr-metric">
        <span class="vr-metric-key">Last viewed</span>
        <span class="vr-metric-value">
          {lastViewedAt ? formatDateToLocaleString(lastViewedAt) : "Never"}
        </span>
      </div>
    </div>
  </div>

  {#if unavailable}
    <div class="vr-empty-copy">
      {#if summary?.unavailable_reason === "never_synced"}
        <p>
          <strong>{providerLine || "Playback history"}</strong> is selected for
          this server, but its first sync has not completed. Run
          <strong>Refresh Playback Data</strong> in Settings.
        </p>
      {:else if summary?.unavailable_reason === "sync_failed"}
        <p>
          The last history sync failed{summary.sync_error
            ? `: ${summary.sync_error}`
            : "."}
          Media-server watch state still reports {viewCount}
          {viewCount === 1 ? "view" : "views"}.
        </p>
      {:else if summary?.unavailable_reason === "unmapped"}
        <p>
          A history provider recorded activity on this server, but this title
          has no matched history. Run <strong>Sync Media</strong> or open Diagnostics.
        </p>
      {:else}
        <p>
          Watch time is recorded by imported playback history. Connect
          <strong>{setupHint}</strong> for this server, and Reclaimerr will total
          time watched across all viewers.
        </p>
      {/if}
      <a class="vr-setup" href="#/settings">
        <Settings2 class="size-3.5" aria-hidden="true" />
        Set up playback history
      </a>
    </div>
  {:else}
    <div class="vr-ruler-wrap">
      <div class="vr-ruler">
        <span class="vr-ruler-fill" style="width:{fillPercent.toFixed(2)}%"
        ></span>
      </div>
      <div class="vr-ruler-axis" aria-hidden="true">
        {#each axisLabels as label, index (index)}
          <span>{label}</span>
        {/each}
      </div>
    </div>
  {/if}

  <div class="vr-watchers">
    <span class="vr-watchers-label">Watched by</span>
    <div class="vr-watcher-list">
      {#each shownUsers as user, index (user.name)}
        <span class="watcher-chip" title={chipTitle(index)}>
          <span class="watcher-avatar" aria-hidden="true">
            {initials(user.name)}
          </span>
          <span class="watcher-name">{user.name}</span>
          {#if user.play_count != null && user.play_count > 0}
            <span class="watcher-count">
              {user.play_count}<span class="sr-only"> recorded plays</span>
            </span>
          {:else}
            <Check class="size-3 text-[var(--watch)]" aria-hidden="true" />
            <span class="sr-only">marked watched on the media server</span>
          {/if}
        </span>
      {/each}
      {#if hiddenUsers.length > 0}
        <span class="watcher-chip is-more" title={hiddenTitle}>
          +{hiddenUsers.length} more
        </span>
      {/if}
      {#if unnamedCount > 0}
        <span
          class="watcher-chip is-more"
          title="Plays recorded without a username"
        >
          +{unnamedCount} unnamed
        </span>
      {/if}
      {#if shownUsers.length === 0 && unnamedCount === 0}
        <span class="vr-no-watchers">
          {unavailable
            ? "No named watchers in current media-server state"
            : "No named viewers in recorded history"}
        </span>
      {/if}
    </div>
    {#if watchers && watchers.play_count > 0 && !unavailable}
      <span class="vr-watchers-meta">
        {watchers.play_count}
        {watchers.play_count === 1 ? "play" : "plays"}
        {#if watchers.user_count > 0}
          · {watchers.user_count}
          {watchers.user_count === 1 ? "viewer" : "viewers"}
        {/if}
      </span>
    {/if}
  </div>

  {#if !unavailable}
    <div class="vr-foot">
      <span>
        Across all viewers. Partial plays count toward recorded time; rewatches
        add to it.
      </span>
    </div>
  {/if}
</section>
