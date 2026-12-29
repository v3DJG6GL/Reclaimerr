<script lang="ts">
  import type { WatchTimeSummary } from "$lib/types/shared";
  import {
    formatWatchTime,
    formatWatchTimeExact,
    spokenWatchTime,
  } from "$lib/utils/watch-time";

  interface Props {
    summary: WatchTimeSummary | null | undefined;
    variant?: "caption" | "cell" | "hero" | "compact" | "empty";
    unknownLabel?: string;
    class?: string;
  }

  let {
    summary,
    variant = "caption",
    unknownLabel = "Not recorded",
    class: className = "",
  }: Props = $props();

  const unavailable = $derived(!summary || summary.state === "unavailable");
  const label = $derived(
    unavailable ? unknownLabel : formatWatchTime(summary?.seconds ?? 0),
  );
  // Split the trailing unit so h/m can use the brighter token without
  // affecting screen-reader output or copy/paste of the figure.
  const parts = $derived.by(() => {
    const match = label.match(/^(.*?)([hm])$/);
    return match
      ? { value: match[1], unit: match[2] }
      : { value: label, unit: "" };
  });
  const exactTitle = $derived(
    unavailable || summary?.seconds == null
      ? undefined
      : `Exactly ${formatWatchTimeExact(summary.seconds)}${summary.stale ? " · last sync failed; showing stored history" : ""}`,
  );
</script>

<span
  class="watch-readout watch-readout--{variant} {unavailable
    ? 'is-unavailable'
    : ''} {className}"
  title={exactTitle}
>
  <span class="sr-only">
    {spokenWatchTime(unavailable ? null : (summary?.seconds ?? 0))}
  </span>
  <span aria-hidden="true" class="watch-readout__value">
    {parts.value}{#if parts.unit}<span class="watch-readout__unit">
        {parts.unit}
      </span>{/if}
  </span>
</span>
