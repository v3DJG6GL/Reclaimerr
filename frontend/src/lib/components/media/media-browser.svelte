<script lang="ts">
  import { onMount, onDestroy, untrack } from "svelte";
  import { get_api } from "$lib/api";
  import { Input } from "$lib/components/ui/input/index.js";
  import * as Select from "$lib/components/ui/select/index.js";
  import { Switch } from "$lib/components/ui/switch/index.js";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import MediaGrid from "$lib/components/media/media-grid.svelte";
  import MediaDetailDialog from "$lib/components/media/media-detail-dialog.svelte";
  import DeleteRequestDialog from "$lib/components/media/delete-request-dialog.svelte";
  import ProtectionRequestDialog from "$lib/components/media/protection-request-dialog.svelte";
  import Search from "@lucide/svelte/icons/search";
  import {
    ProtectionRequestStatus,
    MediaType,
    type DeleteRequest,
    type ProtectionRequest,
    type MovieWithStatus,
    type SeriesWithStatus,
    type MediaItem,
    type PaginatedResponse,
  } from "$lib/types/shared";
  import { toast } from "svelte-sonner";
  import {
    createPerPageState,
    createFilterState,
    PER_PAGE_OPTIONS,
  } from "$lib/utils/pagination";

  const sortByOptions = [
    { value: "title", label: "Title" },
    { value: "year", label: "Year" },
    { value: "added_at", label: "Media Server Added" },
    { value: "arr_added_at", label: "Latest Arr File Added" },
    { value: "size", label: "Size" },
    { value: "vote_average", label: "Rating" },
    { value: "watch_time", label: "Watch time" },
  ];

  interface Props {
    mediaType: MediaType;
  }
  let { mediaType }: Props = $props();

  // mediaType is fixed at the call site (movies.svelte / series.svelte) and
  // never changes, so capturing it once with untrack is intentional.
  const _prefix = untrack(() =>
    mediaType === MediaType.Movie ? "movies" : "series",
  );
  const _perPageStore = createPerPageState(`${_prefix}_per_page`);
  let perPage = $state(_perPageStore.getInitial());

  const _sortByStore = createFilterState(`${_prefix}_sort_by`, "title");
  const _sortOrderStore = createFilterState(`${_prefix}_sort_order`, "asc");
  const _candidatesOnlyStore = createFilterState(
    `${_prefix}_candidates_only`,
    false,
  );

  let loading = $state(true);
  let error = $state("");
  let mediaData = $state<PaginatedResponse<
    MovieWithStatus | SeriesWithStatus
  > | null>(null);

  // filters and search
  let searchQuery = $state("");
  let sortBy = $state(_sortByStore.getInitial());
  let sortOrder = $state(_sortOrderStore.getInitial());
  let candidatesOnly = $state(_candidatesOnlyStore.getInitial());
  let currentPage = $state(1);

  // poster size control
  const POSTER_SIZE_KEY = "reclaimerr_poster_size";
  let posterSize = $state(
    parseInt(localStorage.getItem(POSTER_SIZE_KEY) ?? "150"),
  );
  $effect(() => {
    localStorage.setItem(POSTER_SIZE_KEY, posterSize.toString());
  });

  // dialogs
  let showDetailDialog = $state(false);
  let showExceptionDialog = $state(false);
  let showDeleteDialog = $state(false);
  let selectedMedia = $state<MediaItem | null>(null);

  // debounce timer for search
  let searchTimer: ReturnType<typeof setTimeout> | null = null;

  // abort control for API requests
  let abortController: AbortController | null = null;

  // keep track to see if component has mounted to avoid race conditions in
  // the $effect for sort filters
  let mounted = $state(false);

  let liveMessage = $state("");

  // computed values based on mediaType
  const isMovie = $derived(mediaType === MediaType.Movie);
  const watchTimeMode = $derived(sortBy === "watch_time");
  const coverage = $derived(mediaData?.watch_time_coverage ?? null);
  const maxWatchSeconds = $derived(
    Math.max(
      1,
      ...(mediaData?.items ?? []).map((item) => item.watch_time?.seconds ?? 0),
    ),
  );
  const mediaNoun = $derived(isMovie ? "movies" : "series");
  const coverageReadout = $derived.by(() => {
    if (!coverage) return "";
    const parts: string[] = [];
    if (coverage.unavailable > 0) {
      parts.push(
        `${coverage.unavailable} of ${coverage.recorded + coverage.unplayed + coverage.unavailable} ${mediaNoun} ${coverage.unavailable === 1 ? "has" : "have"} no recorded watch time and ${coverage.unavailable === 1 ? "sorts" : "sort"} last`,
      );
    }
    if (coverage.unplayed > 0) {
      parts.push(
        `${coverage.unplayed} ${coverage.unplayed === 1 ? "has" : "have"} no plays yet`,
      );
    }
    return parts.join(" · ");
  });
  const coverageFullyMissing = $derived(
    !!coverage &&
      coverage.recorded === 0 &&
      coverage.unplayed === 0 &&
      coverage.unavailable > 0,
  );
  const watchTimeRange = $derived.by(() => {
    const known = (mediaData?.items ?? [])
      .map((item) => item.watch_time?.seconds)
      .filter((value): value is number => value != null);
    if (known.length === 0) return "";
    const first = known[0];
    const last = known.at(-1) ?? first;
    if (first === last) return "";
    return `${formatDurationValue(first)} → ${formatDurationValue(last)}`;
  });
  function formatDurationValue(seconds: number): string {
    if (seconds <= 0) return "0m";
    const minutes = Math.round(seconds / 60);
    const hours = Math.floor(minutes / 60);
    const mins = minutes % 60;
    return hours === 0
      ? `${mins}m`
      : mins === 0
        ? `${hours}h`
        : `${hours}h ${String(mins).padStart(2, "0")}m`;
  }
  const apiEndpoint = $derived(
    isMovie ? "/api/media/movies" : "/api/media/series",
  );
  const title = $derived(isMovie ? "Movies" : "Series");
  const description = $derived(
    isMovie
      ? "Browse and manage your movie library"
      : "Browse and manage your TV series library",
  );
  const searchPlaceholder = $derived(
    isMovie ? "Search movies..." : "Search series...",
  );

  $effect(() => _sortByStore.save(sortBy));
  $effect(() => _sortOrderStore.save(sortOrder));
  $effect(() => _candidatesOnlyStore.save(candidatesOnly));

  // watch for changes in sortBy, sortOrder, candidatesOnly, and perPage to reload
  $effect(() => {
    sortBy;
    sortOrder;
    candidatesOnly;
    perPage;
    if (mounted) {
      loadMedia(1);
    }
  });

  // load media from API with filters and pagination
  const loadMedia = async (page: number = currentPage) => {
    if (abortController) abortController.abort();
    abortController = new AbortController();
    const signal = abortController.signal;

    loading = true;
    error = "";
    currentPage = page;

    try {
      const params = new URLSearchParams({
        page: page.toString(),
        per_page: perPage.toString(),
        sort_by: sortBy,
        sort_order: sortOrder,
      });

      if (searchQuery.trim()) {
        params.append("search", searchQuery.trim());
      }

      if (candidatesOnly) {
        params.append("candidates_only", "true");
      }

      const data = await get_api<
        PaginatedResponse<MovieWithStatus | SeriesWithStatus>
      >(`${apiEndpoint}?${params.toString()}`, signal);

      // only update state if this request was not aborted
      if (!signal.aborted) {
        mediaData = data;
        if (sortBy === "watch_time") {
          const cov = data.watch_time_coverage;
          const orderLabel =
            sortOrder === "desc"
              ? "most watch time first"
              : "least watch time first";
          liveMessage = cov
            ? `Sorted by watch time, ${orderLabel}. ${data.total} ${data.total === 1 ? (isMovie ? "movie" : "series") : mediaNoun}.${cov.unavailable ? ` ${cov.unavailable} not recorded, sorted last.` : ""}`
            : `Sorted by watch time, ${orderLabel}. ${data.total} results.`;
        }
      }
    } catch (err: any) {
      // ignore abort errors, they are expected
      if (err instanceof DOMException && err.name === "AbortError") return;
      // log and show other errors
      console.error(`Error loading ${title.toLowerCase()}:`, err);
      error = err.message;
      toast.error(`Failed to load ${title.toLowerCase()}: ${err.message}`);
    } finally {
      // only stop loading if this request was not aborted
      if (!signal.aborted) {
        loading = false;
      }
    }
  };

  // handle search input with debounce
  const handleSearch = (event: Event) => {
    const target = event.target as HTMLInputElement;
    searchQuery = target.value;

    // debounce search
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      currentPage = 1;
      loadMedia(1);
    }, 500);
  };

  // when user changes page
  const handlePageChange = (page: number) => {
    currentPage = page;
    loadMedia(page);
  };

  // when user clicks on a media card to view details
  const handleViewDetails = (media: MediaItem) => {
    selectedMedia = media;
    showDetailDialog = true;
  };

  // when user clicks "Request Exception" from either media card or detail dialog
  const handleRequestException = (media: MediaItem) => {
    selectedMedia = media;
    showExceptionDialog = true;
  };

  // when user clicks "Request Delete" from either media card or detail dialog
  const handleRequestDelete = (media: MediaItem) => {
    selectedMedia = media;
    showDeleteDialog = true;
  };

  // helper: update the matching item's status and selectedMedia consistently
  const upsertStatus = (
    media_id: number,
    patchFn: (oldStatus: any) => Partial<any>,
  ) => {
    if (!mediaData) return;

    mediaData = {
      ...mediaData,
      items: mediaData.items.map((item) =>
        item.id !== media_id
          ? item
          : { ...item, status: { ...item.status, ...patchFn(item.status) } },
      ),
    };

    if (selectedMedia && selectedMedia.id === media_id) {
      selectedMedia = {
        ...selectedMedia,
        status: { ...selectedMedia.status, ...patchFn(selectedMedia.status) },
      };
    }
  };

  // after successful exception request, update only the requested media card in local state
  const handleExceptionSuccess = (request: ProtectionRequest) => {
    const isWholeScope =
      request.media_type === MediaType.Movie
        ? request.movie_version_id == null
        : request.season_id == null && request.episode_id == null;
    if (!isWholeScope) return;

    const isPending = request.status === ProtectionRequestStatus.Pending;
    const isApproved = request.status === ProtectionRequestStatus.Approved;

    upsertStatus(request.media_id, (old) => ({
      has_pending_request: isPending,
      request_id: isPending ? request.id : null,
      request_status: request.status,
      request_reason: request.reason,
      is_protected: isApproved ? true : old.is_protected,
    }));
  };

  // after successful delete request, update only the requested media card in local state
  const handleDeleteSuccess = (request: DeleteRequest) => {
    const isWholeScope =
      request.media_type === MediaType.Movie
        ? request.movie_version_id == null
        : request.season_id == null && request.episode_id == null;
    if (!isWholeScope) return;

    upsertStatus(request.media_id, () => ({
      has_pending_delete_request: true,
      delete_request_id: request.id,
      delete_request_status: request.status,
      delete_request_reason: request.reason,
    }));
  };

  // initial load
  onMount(() => {
    mounted = true;
    loadMedia(currentPage);
  });

  // cleanup on unmount
  onDestroy(() => {
    if (searchTimer) clearTimeout(searchTimer);
    if (abortController) abortController.abort();
  });
</script>

<div class="p-2.5 md:p-8">
  <div class="max-w-7xl mx-auto space-y-4">
    <!-- header -->
    <div>
      <h1 class="text-3xl font-bold text-foreground">{title}</h1>
      <p class="text-muted-foreground">{description}</p>
    </div>

    <!-- filters and search -->
    <div class="mb-6 flex flex-col gap-2">
      <div class="flex flex-col sm:flex-row gap-2">
        <!-- search -->
        <div class="relative flex-1">
          <Search
            class="absolute left-3 top-1/2 transform -translate-y-1/2 w-4 h-4 text-muted-foreground"
          />
          <Input
            type="text"
            placeholder={searchPlaceholder}
            value={searchQuery}
            oninput={handleSearch}
            class="pl-10 bg-card text-card-foreground placeholder:text-muted-foreground"
          />
        </div>

        <!-- sort by -->
        <div class="flex flex-1 flex-row gap-2">
          <Select.Root
            type="single"
            value={sortBy}
            onValueChange={(value) => {
              sortBy = value;
              if (value === "watch_time") sortOrder = "desc";
            }}
          >
            <Select.Trigger class="flex-10 bg-card text-card-foreground">
              {sortByOptions.find((opt) => opt.value === sortBy)?.label}
            </Select.Trigger>
            <Select.Content class="bg-card">
              {#each sortByOptions as option}
                <Select.Item
                  value={option.value}
                  label={option.label}
                  class="text-card-foreground"
                >
                  {option.label}
                </Select.Item>
              {/each}
            </Select.Content>
          </Select.Root>

          <!-- sort order: concrete labels when the field is Watch time -->
          <Select.Root type="single" bind:value={sortOrder}>
            <Select.Trigger class="flex-10 bg-card text-card-foreground">
              {watchTimeMode
                ? sortOrder === "desc"
                  ? "Most watch time"
                  : "Least watch time"
                : sortOrder === "asc"
                  ? "Ascending"
                  : "Descending"}
            </Select.Trigger>
            <Select.Content class="bg-card">
              <Select.Item
                value="asc"
                label={watchTimeMode ? "Least watch time" : "Ascending"}
                class="text-card-foreground"
              >
                {watchTimeMode ? "Least watch time" : "Ascending"}
              </Select.Item>
              <Select.Item
                value="desc"
                label={watchTimeMode ? "Most watch time" : "Descending"}
                class="text-card-foreground"
              >
                {watchTimeMode ? "Most watch time" : "Descending"}
              </Select.Item>
            </Select.Content>
          </Select.Root>
        </div>
      </div>

      <!-- candidates filter + poster size -->
      <div class="flex flex-col sm:flex-row sm:items-center gap-3">
        <label class="flex items-center gap-2">
          <Switch bind:checked={candidatesOnly} />
          <span class="text-sm text-muted-foreground">
            Reclaim candidates only
          </span>
        </label>

        <!-- per page + poster size -->
        <div class="flex items-center gap-3 sm:contents">
          <!-- per page -->
          <Select.Root
            type="single"
            value={perPage.toString()}
            onValueChange={(v) => {
              const n = parseInt(v);
              perPage = n;
              _perPageStore.save(n);
            }}
          >
            <Select.Trigger class="w-28 bg-card text-card-foreground">
              {perPage} / page
            </Select.Trigger>
            <Select.Content class="bg-card">
              {#each PER_PAGE_OPTIONS as option}
                <Select.Item
                  value={option.toString()}
                  label={option.toString()}
                  class="text-card-foreground"
                >
                  {option}
                </Select.Item>
              {/each}
            </Select.Content>
          </Select.Root>

          <label class="flex items-center gap-2 sm:ml-auto">
            <LayoutGrid class="size-4 text-muted-foreground shrink-0" />
            <input
              type="range"
              min="100"
              max="300"
              step="10"
              bind:value={posterSize}
              class="w-24 accent-primary"
            />
          </label>
        </div>
      </div>
    </div>

    {#if watchTimeMode && !loading && !error}
      <div class="watch-sort-state" data-testid="watch-time-coverage">
        <div class="watch-sort-state__left">
          <span class="watch-sort-state__dot" aria-hidden="true"></span>
          {#if coverageFullyMissing}
            <span>
              <strong>No {mediaNoun} have recorded watch time yet.</strong>
              Watch time comes from imported playback history.
              <a class="watch-sort-state__link" href="#/settings">
                Set up playback history
              </a>
            </span>
          {:else}
            <span>
              {coverageReadout}
              {#if coverage && coverage.recorded > 0}
                &nbsp;·&nbsp; <a
                  class="watch-sort-state__link"
                  href="#/settings"
                >
                  Set up playback history
                </a>{/if}
            </span>
          {/if}
        </div>
        <div class="watch-sort-state__read">
          {sortOrder === "desc" ? "↓" : "↑"}
          <span>
            {sortOrder === "desc"
              ? "Most watch time first"
              : "Least watch time first"}
          </span>
          {#if watchTimeRange && !coverageFullyMissing}
            <span class="watch-sort-state__range">{watchTimeRange}</span>
          {/if}
        </div>
      </div>
    {/if}
    <p class="sr-only" aria-live="polite" aria-atomic="true">{liveMessage}</p>

    <!-- media grid -->
    <MediaGrid
      data={mediaData}
      {mediaType}
      {loading}
      {error}
      {posterSize}
      {watchTimeMode}
      {maxWatchSeconds}
      onViewDetails={handleViewDetails}
      onRequestException={handleRequestException}
      onRequestDelete={handleRequestDelete}
      onPageChange={handlePageChange}
    />
  </div>
</div>

<!-- dialogs -->
<MediaDetailDialog
  bind:open={showDetailDialog}
  media={selectedMedia}
  {mediaType}
  onRequestException={handleRequestException}
  onRequestDelete={handleRequestDelete}
/>

<ProtectionRequestDialog
  bind:open={showExceptionDialog}
  media={selectedMedia}
  {mediaType}
  onSuccess={handleExceptionSuccess}
/>

<DeleteRequestDialog
  bind:open={showDeleteDialog}
  media={selectedMedia}
  {mediaType}
  onSuccess={handleDeleteSuccess}
/>
