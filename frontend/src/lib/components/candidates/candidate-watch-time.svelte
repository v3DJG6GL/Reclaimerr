<script lang="ts">
  import WatchTimeReadout from "$lib/components/media/watch-time-readout.svelte";
  import WatchLedger from "$lib/components/media/watch-ledger.svelte";
  import type { WatchTimeSummary } from "$lib/types/shared";
  import { watchTimeProviderLabel } from "$lib/utils/watch-time";

  interface Props {
    summary: WatchTimeSummary | null | undefined;
    maxWatchSeconds: number;
    /** Native media-server views, shown only when history is unavailable. */
    viewCount?: number | null;
    compact?: boolean;
    class?: string;
  }

  let {
    summary,
    maxWatchSeconds,
    viewCount = null,
    compact = false,
    class: className = "",
  }: Props = $props();

  const unavailable = $derived(!summary || summary.state === "unavailable");
  const seconds = $derived(unavailable ? null : (summary?.seconds ?? 0));
  const providers = $derived(watchTimeProviderLabel(summary));
  const reasonLabel = $derived.by(() => {
    switch (summary?.unavailable_reason) {
      case "never_synced":
        return "History not synced yet";
      case "sync_failed":
        return "History sync failed";
      case "unmapped":
        return "History not matched";
      default:
        return "No history provider";
    }
  });
  const subLabel = $derived(
    unavailable
      ? `${reasonLabel}${viewCount != null ? ` · ${viewCount} server ${viewCount === 1 ? "view" : "views"}` : ""}`
      : `${summary?.recorded_plays ?? 0} ${(summary?.recorded_plays ?? 0) === 1 ? "play" : "plays"} · ${providers}`,
  );
</script>

<div class="watch-cell {className}">
  <div class="watch-cell__head">
    <WatchTimeReadout
      {summary}
      variant={compact ? "compact" : "cell"}
      unknownLabel="Not recorded"
    />
  </div>
  <div class="watch-cell__sub">
    {#if !unavailable}
      <i
        class="watch-cell__dot {summary?.stale ? 'is-stale' : ''}"
        title={summary?.stale
          ? (summary.sync_error ?? "Showing stored history; last sync failed")
          : "History provider available"}
      ></i>
    {/if}
    <strong>{subLabel}</strong>
  </div>
  <WatchLedger {seconds} maxSeconds={maxWatchSeconds} variant="cell" />
</div>
