<script lang="ts">
  interface Props {
    seconds: number | null | undefined;
    maxSeconds: number;
    variant?: "caption" | "cell";
    class?: string;
  }

  let {
    seconds,
    maxSeconds,
    variant = "caption",
    class: className = "",
  }: Props = $props();

  const unknown = $derived(seconds == null);
  const zero = $derived(seconds != null && seconds <= 0);
  const percent = $derived(
    unknown || zero
      ? 0
      : Math.max(
          1.2,
          Math.min(100, ((seconds ?? 0) / Math.max(1, maxSeconds)) * 100),
        ),
  );
</script>

<div
  class="watch-ledger watch-ledger--{variant} {unknown
    ? 'is-unknown'
    : ''} {zero ? 'is-zero' : ''} {className}"
  aria-hidden="true"
>
  {#if !unknown && !zero}
    <i style="width:{percent.toFixed(2)}%"></i>
  {:else if zero}
    <i></i>
  {/if}
</div>
