<script lang="ts">
  // A number you change by dragging left/right (like a DAW tempo field).
  // Double-click resets; the mouse wheel nudges by one step.
  let {
    value, min, max, step = 1, pxPerStep = 4, format = (v: number) => String(v),
    onchange, onreset, title = '',
  }: {
    value: number; min: number; max: number; step?: number; pxPerStep?: number
    format?: (v: number) => string; onchange: (v: number) => void; onreset?: () => void; title?: string
  } = $props()

  const clamp = (v: number) => Math.max(min, Math.min(max, Math.round(v / step) * step))

  function down(e: PointerEvent) {
    const el = e.currentTarget as HTMLElement
    el.setPointerCapture(e.pointerId)
    const x0 = e.clientX
    const v0 = value
    let last = v0
    const move = (ev: PointerEvent) => {
      const v = clamp(v0 + Math.round((ev.clientX - x0) / pxPerStep) * step)
      if (v !== last) { last = v; onchange(v) }
    }
    const up = () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up) }
    el.addEventListener('pointermove', move)
    el.addEventListener('pointerup', up)
  }

  function wheel(e: WheelEvent) {
    e.preventDefault()
    onchange(clamp(value + (e.deltaY < 0 ? step : -step)))
  }
</script>

<span class="drag mono" role="slider" tabindex="0" aria-valuemin={min} aria-valuemax={max} aria-valuenow={value} {title}
  onpointerdown={down} ondblclick={() => onreset?.()} onwheel={wheel}
  onkeydown={(e) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); onchange(clamp(value + step)) }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') { e.preventDefault(); e.stopPropagation(); onchange(clamp(value - step)) }
  }}>{format(value)}</span>

<style>
  .drag {
    display: inline-block;
    min-width: 50px;
    padding: 3px 6px;
    text-align: center;
    color: #fff;
    background: var(--bg-2);
    border-radius: 4px;
    cursor: ew-resize;
    touch-action: none;
  }
  .drag:hover { background: var(--bg-4); }
  .drag:focus-visible { outline: 1px solid var(--accent); }
</style>
