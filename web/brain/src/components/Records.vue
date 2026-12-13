<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { confirmDestructive, toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'

// A note's records (its `records:` header): a chart of one numeric field, daily values as dots and
// the weekly average as a line, then the entries as a table, and the changes with an undo each.
const props = defineProps({ path: { type: String, required: true } })

const RANGES = [['30d', '30 d'], ['90d', '90 d'], ['1y', t('1 year', '1 año')], ['', t('All', 'Todo')]]
const range = ref('90d')
const data = ref(null)
const weeks = ref([])
const error = ref('')
const field = ref('')
const showChanges = ref(false)
const changes = ref([])

const numeric = computed(() => (data.value?.fields || []).filter(f => f.type === 'number' || f.type === 'integer'))
const entries = computed(() => data.value?.entries || [])

async function load() {
  error.value = ''
  const q = `note=${encodeURIComponent(props.path)}${range.value ? `&since=${range.value}` : ''}`
  try {
    const [list, grouped] = await Promise.all([
      get(`/records/entries?${q}&limit=500`),
      get(`/records/entries?${q}&group=week`),
    ])
    data.value = list
    weeks.value = grouped.groups || []
    if (!numeric.value.some(f => f.name === field.value)) field.value = numeric.value[0]?.name || ''
    if (showChanges.value) await loadChanges()
  } catch (e) {
    error.value = e.message
  }
}
async function loadChanges() {
  changes.value = await get(`/records/changes?note=${encodeURIComponent(props.path)}`)
}
watch(() => props.path, () => { data.value = null; showChanges.value = false; load() }, { immediate: true })
watch(range, load)
watch(showChanges, on => { if (on) loadChanges() })

// ── the chart ──
// Drawn at the plot's real width, so dots stay round and lines keep their weight.
const plotEl = ref(null)
const width = ref(640)
let ro = null
watch(plotEl, el => {
  ro?.disconnect()
  if (!el) return
  ro = new ResizeObserver(([e]) => { width.value = Math.max(240, Math.round(e.contentRect.width)) })
  ro.observe(el)
})
onBeforeUnmount(() => ro?.disconnect())
const H = 200
const PAD = { l: 44, r: 12, t: 12, b: 26 }
const day = s => new Date(`${s.slice(0, 10)}T12:00:00`).getTime()
const points = computed(() => {
  // One dot per day: that day's average, so two weigh-ins on a day don't stack.
  const byDay = new Map()
  for (const e of entries.value) {
    const v = e.data[field.value]
    if (typeof v !== 'number') continue
    const k = e.at.slice(0, 10)
    const d = byDay.get(k) || { sum: 0, n: 0 }
    d.sum += v; d.n += 1
    byDay.set(k, d)
  }
  return [...byDay].map(([k, d]) => ({ x: day(k), y: d.sum / d.n, label: k })).sort((a, b) => a.x - b.x)
})
const weekly = computed(() => weeks.value
  .filter(g => g.fields[field.value])
  .map(g => ({ x: (day(g.from) + day(g.to)) / 2, y: g.fields[field.value].avg, label: g.period })))
const scale = computed(() => {
  const all = [...points.value, ...weekly.value]
  if (!all.length) return null
  let x0 = Math.min(...all.map(p => p.x)), x1 = Math.max(...all.map(p => p.x))
  if (x0 === x1) { x0 -= 86400000 * 3; x1 += 86400000 * 3 }
  let y0 = Math.min(...all.map(p => p.y)), y1 = Math.max(...all.map(p => p.y))
  const pad = (y1 - y0) * 0.15 || Math.abs(y1) * 0.02 || 1
  y0 -= pad; y1 += pad
  const sx = x => PAD.l + ((x - x0) / (x1 - x0)) * (width.value - PAD.l - PAD.r)
  const sy = y => PAD.t + (1 - (y - y0) / (y1 - y0)) * (H - PAD.t - PAD.b)
  const ticks = [0, 1, 2, 3].map(i => y0 + ((y1 - y0) * i) / 3)
  const dates = [x0, (x0 + x1) / 2, x1]
  return { sx, sy, ticks, dates }
})
const linePath = computed(() => {
  const s = scale.value
  if (!s || weekly.value.length < 2) return ''
  return weekly.value.map((p, i) => `${i ? 'L' : 'M'}${s.sx(p.x).toFixed(1)},${s.sy(p.y).toFixed(1)}`).join(' ')
})
const fmt = v => (Math.round(v * 100) / 100).toLocaleString(undefined, { maximumFractionDigits: 2 })
const fmtDate = x => new Date(x).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })

const hover = ref(null)
function onMove(e) {
  const s = scale.value
  if (!s || !points.value.length) return
  const box = e.currentTarget.getBoundingClientRect()
  const x = e.clientX - box.left
  let best = null
  for (const p of points.value) if (!best || Math.abs(s.sx(p.x) - x) < Math.abs(s.sx(best.x) - x)) best = p
  const wk = weekly.value.reduce((b, w) => (!b || Math.abs(w.x - best.x) < Math.abs(b.x - best.x) ? w : b), null)
  const cx = s.sx(best.x)
  hover.value = { ...best, cx, cy: s.sy(best.y), week: wk, left: cx, flip: cx > width.value * 0.6 }
}

// ── the table ──
const show = (f, v) => (v == null ? '' : typeof v === 'boolean' ? (v ? t('yes', 'sí') : t('no', 'no')) : f.type === 'number' ? fmt(v) : String(v))
const when = at => {
  const d = new Date(at)
  return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' }) + ' · ' + at.slice(11, 16)
}
async function remove(e) {
  if (!(await confirmDestructive(t('Delete this entry?', '¿Eliminar este registro?'), t('It stays in the changes: you can undo it there.', 'Queda en los cambios: puedes deshacerlo ahí.')))) return
  try {
    await send('DELETE', `/records/${e.id}`)
    toast(t('Deleted', 'Eliminado'))
    await load()
  } catch (err) { toast(err.message, 'warning') }
}
async function undo(c) {
  try {
    await send('POST', `/records/changes/${c.id}/undo`)
    toast(t('Undone', 'Deshecho'))
    await load()
    await loadChanges()
  } catch (err) { toast(err.message, 'warning') }
}
const ACTION = { add: ['Added', 'Añadido'], edit: ['Corrected', 'Corregido'], delete: ['Deleted', 'Eliminado'], undo: ['Undone', 'Deshecho'] }
const brief = s => (s ? Object.entries(s.data).map(([k, v]) => `${k} ${v}`).join(', ') : '—')
</script>

<template>
  <section class="records">
    <div class="r-head">
      <h2>{{ t('Records', 'Registros') }}</h2>
      <span v-if="data" class="footnote tertiary">{{ data.total }}</span>
      <div class="segmented">
        <button v-for="[v, label] in RANGES" :key="v" type="button" :class="{ on: range === v }" @click="range = v">{{ label }}</button>
      </div>
    </div>
    <p v-if="error" class="callout danger">{{ error }}</p>
    <p v-else-if="!data" class="tertiary"><Spinner :size="16" /></p>
    <template v-else>
      <p class="footnote secondary fields">{{ data.fields.map(f => `${f.name}: ${f.spec}`).join(' · ') }}</p>

      <div v-if="numeric.length && points.length" class="chart-card">
        <div class="chart-top">
          <div v-if="numeric.length > 1" class="pick">
            <button v-for="f in numeric" :key="f.name" type="button" class="chip" :class="{ on: field === f.name }" @click="field = f.name">{{ f.name }}</button>
          </div>
          <span v-else class="footnote secondary">{{ field }}</span>
          <span class="legend footnote secondary">
            <i class="lg-dot" />{{ t('daily', 'diario') }}
            <i class="lg-line" />{{ t('weekly average', 'media semanal') }}
          </span>
        </div>
        <div ref="plotEl" class="plot" @mousemove="onMove" @mouseleave="hover = null">
          <svg :viewBox="`0 0 ${width} ${H}`" :width="width" :height="H" role="img" :aria-label="`${field}: ${points.length} ${t('days', 'días')}`">
            <g class="grid">
              <line v-for="(y, i) in scale.ticks" :key="i" :x1="PAD.l" :x2="width - PAD.r" :y1="scale.sy(y)" :y2="scale.sy(y)" />
            </g>
            <line v-if="hover" class="cross" :x1="hover.cx" :x2="hover.cx" :y1="PAD.t" :y2="H - PAD.b" />
            <path v-if="linePath" :d="linePath" class="avg" />
            <circle v-for="p in points" :key="p.label" :cx="scale.sx(p.x)" :cy="scale.sy(p.y)" r="3" class="dot" />
            <circle v-if="hover" :cx="hover.cx" :cy="hover.cy" r="5" class="dot hot" />
          </svg>
          <span v-for="(y, i) in scale.ticks" :key="'y' + i" class="y-label" :style="{ top: `${(scale.sy(y) / H) * 100}%` }">{{ fmt(y) }}</span>
          <span v-for="(x, i) in scale.dates" :key="'x' + i" class="x-label" :class="['l', 'c', 'r'][i]" :style="{ left: `${scale.sx(x)}px` }">{{ fmtDate(x) }}</span>
          <div v-if="hover" class="tip" :class="{ flip: hover.flip }" :style="{ left: `${hover.left}px` }">
            <strong>{{ fmt(hover.y) }}</strong> {{ field }}
            <span>{{ fmtDate(hover.x) }}</span>
            <span v-if="hover.week">{{ t('week', 'semana') }} {{ fmt(hover.week.y) }}</span>
          </div>
        </div>
      </div>

      <p v-if="!entries.length" class="footnote secondary">{{ t('No entries in this range yet. Alfred and the other AIs add them with `log`.', 'Aún no hay registros en este rango. Alfred y las demás IA los añaden con `log`.') }}</p>
      <div v-else class="table-wrap">
        <table>
          <thead><tr><th>{{ t('When', 'Cuándo') }}</th><th v-for="f in data.fields" :key="f.name">{{ f.name }}</th><th>{{ t('By', 'Por') }}</th><th /></tr></thead>
          <tbody>
            <tr v-for="e in entries" :key="e.id">
              <td class="when">{{ when(e.at) }}</td>
              <td v-for="f in data.fields" :key="f.name" :class="{ num: f.type === 'number' || f.type === 'integer' }">{{ show(f, e.data[f.name]) }}</td>
              <td class="by">{{ e.by }}<span v-if="e.updated" class="tertiary"> · {{ t('corrected', 'corregido') }}</span></td>
              <td><button type="button" class="icon-btn del" :title="t('Delete', 'Eliminar')" @click="remove(e)"><Icon name="trash" :size="14" /></button></td>
            </tr>
          </tbody>
        </table>
      </div>

      <button type="button" class="btn btn-glass small changes-btn" @click="showChanges = !showChanges">
        <Icon name="history" :size="15" />{{ showChanges ? t('Hide changes', 'Ocultar cambios') : t('Changes', 'Cambios') }}
      </button>
      <ul v-if="showChanges" class="changes">
        <li v-for="c in changes" :key="c.id">
          <div class="c-main">
            <span class="c-title">{{ t(...ACTION[c.action]) }} · {{ c.by }}</span>
            <span class="footnote secondary">{{ brief(c.before) }} → {{ brief(c.after) }}</span>
          </div>
          <span class="footnote tertiary">{{ ago(c.ts * 1000) }}</span>
          <button type="button" class="btn btn-bordered small" @click="undo(c)">{{ t('Undo', 'Deshacer') }}</button>
        </li>
        <li v-if="!changes.length" class="footnote tertiary">{{ t('No changes yet', 'Aún no hay cambios') }}</li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.records { margin-top: 30px; padding-top: 16px; border-top: 0.5px solid var(--separator); display: flex; flex-direction: column; gap: 12px; }
.r-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.r-head h2 { font-size: 21px; font-weight: 700; }
.segmented { margin-left: auto; display: flex; padding: 2px; border-radius: 9px; background: var(--fill-3); }
.segmented button { height: 26px; padding: 0 10px; border-radius: 7px; font-size: 13px; color: var(--label); }
.segmented button.on { background: var(--bg-elevated); box-shadow: 0 1px 3px rgba(0, 0, 0, 0.12); font-weight: 600; }
.fields { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 12px; }
.chart-card { padding: 12px 14px 8px; border-radius: 16px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); }
.chart-top { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.pick { display: flex; gap: 6px; flex-wrap: wrap; }
.chip { padding: 3px 10px; border-radius: 999px; background: var(--fill-3); font-size: 12.5px; color: var(--label); }
.chip.on { background: var(--accent); color: #fff; }
.legend { margin-left: auto; display: flex; align-items: center; gap: 6px; }
.lg-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--label-3); }
.lg-line { width: 16px; height: 2px; border-radius: 1px; background: var(--accent); margin-left: 6px; }
.plot { position: relative; height: 200px; margin: 0 0 18px; }
.plot svg { width: 100%; height: 100%; display: block; overflow: visible; }
.grid line { stroke: var(--separator); stroke-width: 0.5; vector-effect: non-scaling-stroke; }
.cross { stroke: var(--label-3); stroke-width: 1; vector-effect: non-scaling-stroke; }
.avg { fill: none; stroke: var(--accent); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke; }
.dot { fill: var(--label-3); stroke: var(--cell); stroke-width: 1; vector-effect: non-scaling-stroke; }
.dot.hot { fill: var(--accent); stroke-width: 2; }
.y-label { position: absolute; left: 0; transform: translateY(-50%); font-size: 11px; color: var(--label-2); font-variant-numeric: tabular-nums; }
.x-label { position: absolute; bottom: -18px; font-size: 11px; color: var(--label-2); white-space: nowrap; }
.x-label.c { transform: translateX(-50%); }
.x-label.r { transform: translateX(-100%); }
.tip { position: absolute; top: 6px; transform: translateX(10px); display: flex; flex-direction: column; gap: 1px; padding: 6px 10px; border-radius: 10px; font-size: 12px; color: var(--label); white-space: nowrap; pointer-events: none;
  background: var(--glass-strong, var(--bg-elevated)); backdrop-filter: blur(20px) saturate(180%); -webkit-backdrop-filter: blur(20px) saturate(180%); box-shadow: 0 8px 28px rgba(0, 0, 0, 0.1), 0 1px 3px rgba(0, 0, 0, 0.06); }
.tip.flip { transform: translateX(calc(-100% - 10px)); }
.tip strong { font-size: 14px; }
.tip span { color: var(--label-2); }
.table-wrap { overflow-x: auto; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); max-height: 420px; overflow-y: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
th { position: sticky; top: 0; background: var(--cell); font-weight: 600; color: var(--label-2); text-align: left; font-size: 12px; }
th, td { padding: 7px 10px; border-bottom: 0.5px solid var(--separator); white-space: nowrap; }
tr:last-child td { border-bottom: 0; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
td.when { color: var(--label-2); }
td.by { font-size: 12.5px; color: var(--label-2); }
.del { width: 26px; height: 26px; color: var(--label-3); }
.del:hover { color: var(--red); }
.changes-btn { align-self: flex-start; height: 32px; padding: 0 13px; font-size: 14px; gap: 6px; }
.btn.small { height: 30px; padding: 0 12px; font-size: 13px; }
.changes { list-style: none; margin: 0; padding: 0; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.changes li { display: flex; align-items: center; gap: 10px; padding: 9px 12px; }
.changes li + li { border-top: 0.5px solid var(--separator); }
.c-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.c-title { font-size: 14px; font-weight: 500; }
@media (max-width: 820px) { .segmented { margin-left: 0; } .legend { margin-left: 0; } }
</style>
