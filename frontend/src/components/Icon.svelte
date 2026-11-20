<script lang="ts">
  // Small inline icon set (lucide-style strokes), so the app needs no icon font.
  let { name }: { name: 'play' | 'pause' | 'start' | 'loop' | 'magnet' | 'x' | 'folder' | 'download' } = $props()
</script>

<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
  {#if name === 'play'}<path d="M7 4v16l13-8z" />
  {:else if name === 'pause'}<path d="M7 4h3v16H7zM14 4h3v16h-3z" />
  {:else if name === 'start'}<path d="M6 5v14M19 5L9 12l10 7z" />
  {:else if name === 'loop'}<path d="M17 2l4 4-4 4" /><path d="M3 11v-1a4 4 0 0 1 4-4h14" /><path d="M7 22l-4-4 4-4" /><path d="M21 13v1a4 4 0 0 1-4 4H3" />
  {:else if name === 'magnet'}<path d="M6 3v8a6 6 0 0 0 12 0V3" /><path d="M6 7h4M14 7h4" />
  {:else if name === 'x'}<path d="M6 6l12 12M18 6L6 18" />
  {:else if name === 'folder'}<path d="M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z" />
  {:else if name === 'download'}<path d="M12 4v11M7 10l5 5 5-5M5 20h14" />
  {/if}
</svg>
