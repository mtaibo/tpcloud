<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { cssColor, SENSITIVITY, tintOf } from '../colors.js'
import { openNote, route } from '../router.js'

// The brain as a living graph: folders are rings that open into what they hold and close back,
// notes are the dots inside, and the curves are the links between notes (bundled between
// whatever is visible: a closed folder carries the links of everything in it). The layout runs
// in a worker and settles by itself, so opening a folder never freezes the page.

const box = ref(null)
const loading = ref(true)
const error = ref('')
const query = ref('')
const selected = shallowRef(null)
const preview = shallowRef(null)
const tip = reactive({ show: false, x: 0, y: 0, title: '', text: '', kind: '' })
const data = shallowRef({ nodes: [], edges: [] })
const expanded = reactive(new Set())
const stats = reactive({ nodes: 0, links: 0 })

let Sigma, Graph, FA2Layout, inferSettings, CurveProgram, BorderProgram
let renderer = null
let graph = null
let layout = null
let layoutTimer = null
let hovered = null
let neighbourSet = null

const notes = computed(() => data.value.nodes.filter(n => n.kind === 'note'))
const byId = computed(() => new Map(data.value.nodes.map(n => [n.id, n])))
const folders = computed(() => new Map(data.value.nodes.filter(n => n.kind === 'folder').map(n => [n.id.slice(0, -1), n])))
const counts = computed(() => {
  const c = new Map()
  for (const n of notes.value) for (const a of ancestors(n.id)) c.set(a, (c.get(a) || 0) + 1)
  return c
})
const degree = computed(() => {
  const d = new Map()
  for (const e of data.value.edges) {
    d.set(e.source, (d.get(e.source) || 0) + 1)
    d.set(e.target, (d.get(e.target) || 0) + 1)
  }
  return d
})
const legend = computed(() => {
  const seen = new Map()
  for (const n of notes.value) {
    const b = n.id.includes('/') ? n.id.split('/')[0] : ''
    if (b) seen.set(b, { tint: tintOf(n.id), count: (seen.get(b)?.count || 0) + 1 })
  }
  return [...seen.entries()].sort().map(([id, v]) => ({ id, ...v }))
})
const suggestions = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return []
  return notes.value.filter(n => n.title.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)).slice(0, 8)
})

// A note's label drops what its folder already says («Sistemas Operativos: P3» → «P3»).
const short = text => {
  const tail = text.includes(': ') ? text.split(': ').slice(1).join(': ') : text
  return tail.length > 30 ? `${tail.slice(0, 28).trimEnd()}…` : tail
}

function ancestors(path) {
  const parts = path.split('/')
  const out = []
  for (let i = 1; i < parts.length; i++) out.push(parts.slice(0, i).join('/'))
  return out
}
const parentOf = f => ancestors(`${f}/x`).filter(a => a !== f).pop()

// What stands for a note right now: the outermost closed folder around it, or the note itself.
function rep(path) {
  for (const a of ancestors(path)) if (!expanded.has(a)) return `${a}/`
  return path
}

function folderVisible(f) {
  return ancestors(`${f}/x`).filter(a => a !== f).every(a => expanded.has(a))
}

function rgba(hex, alpha) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim())
  if (!m) return hex
  const n = parseInt(m[1], 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}
const tintFor = id => cssColor(tintOf(id.endsWith('/') ? `${id}x` : id))

// What should be on screen: nodes with their looks, and edges between them.
function wanted() {
  const nodes = new Map()
  const edges = new Map()
  const label = cssColor('label')
  for (const [f] of folders.value) {
    if (!folderVisible(f)) continue
    const open = expanded.has(f)
    const n = counts.value.get(f) || 0
    const tint = tintFor(`${f}/`)
    nodes.set(`${f}/`, {
      kind: 'folder', open, type: 'border',
      label: open ? f.split('/').pop() : `${f.split('/').pop()} · ${n}`,
      size: open ? 9 : 9 + Math.sqrt(n) * 2.8,
      color: open ? rgba(tint, 0.25) : tint,
      borderColor: open ? tint : rgba(label, 0.85),
      borderSize: open ? 0.35 : 0.12,
      // Closed folders and the top branches always say what they are; open ones deeper down
      // only when there's room.
      forceLabel: !open || !f.includes('/'),
      near: parentOf(f) ? `${parentOf(f)}/` : '_index.md',
    })
  }
  for (const n of notes.value) {
    if (rep(n.id) !== n.id) continue
    const root = n.id === '_index.md'
    const tint = root ? cssColor('purple') : tintFor(n.id)
    nodes.set(n.id, {
      kind: 'note', type: 'border',
      label: root ? t('Brain', 'Cerebro') : short(n.title),
      size: root ? 18 : 3 + Math.min(9, Math.sqrt(n.words || 0) / 7 + Math.sqrt(degree.value.get(n.id) || 0) * 1.2),
      color: tint,
      borderColor: root ? 'rgba(255, 255, 255, 0.9)' : rgba(tint, 0.35),
      borderSize: root ? 0.18 : 0.3,
      forceLabel: root,
      near: n.folder ? `${n.folder}/` : '_index.md',
    })
  }
  const add = (a, b, attrs) => {
    const key = a < b ? `${a}|${b}` : `${b}|${a}`
    const old = edges.get(key)
    if (old) {
      old.weight += 1
      old.size = Math.min(5, 0.8 + Math.log2(old.weight + 1))
    } else edges.set(key, { source: a, target: b, weight: 1, ...attrs })
  }
  for (const [id, n] of nodes) {
    const parent = n.kind === 'folder' ? parentOf(id.slice(0, -1)) : ancestors(id).pop()
    if (parent && expanded.has(parent) && nodes.has(`${parent}/`)) {
      add(`${parent}/`, id, { kind: 'tree', size: 1, color: rgba(tintFor(id), 0.3), type: 'line' })
    } else if (!parent && id !== '_index.md' && nodes.has('_index.md')) {
      add('_index.md', id, { kind: 'tree', size: 1.6, color: rgba(tintFor(id), 0.5), type: 'curved' })
    }
  }
  for (const e of data.value.edges) {
    const a = rep(e.source)
    const b = rep(e.target)
    if (a === b || !nodes.has(a) || !nodes.has(b)) continue
    add(a, b, { kind: 'link', size: 0.8, color: rgba(tintFor(a), 0.45), type: 'curved', curvature: 0.25 })
  }
  return { nodes, edges }
}

// Bring the graph in step with what should be on screen, keeping where things already are.
function sync() {
  const { nodes, edges } = wanted()
  graph.forEachNode(id => { if (!nodes.has(id)) graph.dropNode(id) })
  for (const [id, attrs] of nodes) {
    const { near, ...rest } = attrs
    if (graph.hasNode(id)) graph.mergeNodeAttributes(id, rest)
    else {
      const from = graph.hasNode(near) ? graph.getNodeAttributes(near) : { x: 0, y: 0 }
      const angle = Math.random() * Math.PI * 2
      const r = 1 + Math.random() * 3
      graph.addNode(id, { ...rest, x: from.x + Math.cos(angle) * r, y: from.y + Math.sin(angle) * r })
    }
  }
  const keep = new Set(edges.keys())
  graph.forEachEdge((key, _attrs, s, d) => {
    if (!keep.has(s < d ? `${s}|${d}` : `${d}|${s}`)) graph.dropEdge(key)
  })
  for (const e of edges.values()) {
    const { source, target, ...rest } = e
    if (graph.hasEdge(source, target)) graph.mergeEdgeAttributes(source, target, rest)
    else graph.addEdge(source, target, rest)
  }
  stats.nodes = graph.order
  stats.links = graph.size
  settle()
}

// Let the layout move things into place for a moment, in the worker.
function settle(ms = 3200) {
  if (!layout) {
    const settings = inferSettings(graph)
    layout = new FA2Layout(graph, {
      // linLog pulls each branch into its own cluster, like lobes; outbound attraction keeps
      // hubs (folders) from swallowing everything around them.
      settings: { ...settings, linLogMode: true, outboundAttractionDistribution: true, gravity: 0.8, scalingRatio: 6, slowDown: 4, barnesHutOptimize: true, barnesHutTheta: 0.6 },
    })
  }
  layout.start()
  clearTimeout(layoutTimer)
  layoutTimer = setTimeout(() => layout?.stop(), ms)
}

function nodeReducer(node, attrs) {
  const res = { ...attrs }
  if ((hovered || selected.value) && neighbourSet) {
    if (!neighbourSet.has(node)) {
      res.color = rgba(cssColor('label'), 0.08)
      res.borderColor = 'rgba(0, 0, 0, 0)'
      res.label = ''
      res.zIndex = 0
    } else {
      res.zIndex = 2
      res.forceLabel = true
    }
  }
  if (node === selected.value) res.highlighted = true
  return res
}

function edgeReducer(edge, attrs) {
  const res = { ...attrs }
  const focus = hovered || selected.value
  if (focus) {
    const [a, b] = graph.extremities(edge)
    if (a !== focus && b !== focus) res.hidden = true
    else {
      res.color = rgba(cssColor('purple'), 0.9)
      res.size = Math.max(1.4, attrs.size)
      res.zIndex = 2
    }
  }
  return res
}

function setFocus(node) {
  neighbourSet = node && graph.hasNode(node) ? new Set([node, ...graph.neighbors(node)]) : null
}

function placeTip(x, y) {
  const w = box.value?.clientWidth || 0
  tip.x = x + 300 > w ? x - 300 : x + 14
  tip.y = y + 14
}

function showTip(node, event) {
  const a = graph.getNodeAttributes(node)
  const n = byId.value.get(node)
  const inside = counts.value.get(node.slice(0, -1)) || 0
  tip.title = a.kind === 'folder' ? node : (n?.title || node)
  tip.kind = a.kind
  tip.text = a.kind === 'folder'
    ? (a.open ? t('Click to close', 'Pulsa para cerrar') : t(`${inside} notes · click to open`, `${inside} notas · pulsa para abrir`))
    : (n?.summary || node)
  placeTip(event?.x ?? 0, event?.y ?? 0)
  tip.show = true
}

async function click(node) {
  const attrs = graph.getNodeAttributes(node)
  tip.show = false
  if (attrs.kind === 'folder') {
    const f = node.slice(0, -1)
    if (expanded.has(f)) {
      for (const e of [...expanded]) if (e === f || e.startsWith(`${f}/`)) expanded.delete(e)
    } else {
      expanded.add(f)
    }
    selected.value = null
    preview.value = null
    hovered = null
    setFocus(null)
    sync()
    return
  }
  selected.value = node
  setFocus(node)
  renderer.refresh()
  preview.value = { path: node, loading: true }
  try {
    const n = await get(`/note?path=${encodeURIComponent(node)}`)
    if (selected.value === node) preview.value = n
  } catch (e) {
    preview.value = { path: node, error: e.message }
  }
}

function focusNote(path) {
  query.value = ''
  for (const a of ancestors(path)) expanded.add(a)
  sync()
  setTimeout(() => {
    if (!graph.hasNode(path)) return
    const d = renderer.getNodeDisplayData(path)
    if (d) renderer.getCamera().animate({ x: d.x, y: d.y, ratio: 0.3 }, { duration: 600 })
    click(path)
  }, 900)
}

function expandAll() {
  for (const f of folders.value.keys()) expanded.add(f)
  sync()
}
function collapseAll() {
  expanded.clear()
  selected.value = null
  preview.value = null
  setFocus(null)
  sync()
}
function recentre() {
  renderer?.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1 }, { duration: 500 })
}

onMounted(async () => {
  try {
    const [sigma, graphology, worker, fa2, curve, border, d] = await Promise.all([
      import('sigma'), import('graphology'), import('graphology-layout-forceatlas2/worker'),
      import('graphology-layout-forceatlas2'), import('@sigma/edge-curve'), import('@sigma/node-border'), get('/graph'),
    ])
    Sigma = sigma.default
    Graph = graphology.default
    FA2Layout = worker.default
    inferSettings = fa2.default.inferSettings
    CurveProgram = curve.default
    BorderProgram = border.createNodeBorderProgram({
      borders: [
        { size: { attribute: 'borderSize', defaultValue: 0.2 }, color: { attribute: 'borderColor' } },
        { size: { fill: true }, color: { attribute: 'color' } },
      ],
    })
    data.value = d
    // Start with the main branches open (or what ?open=a,b / ?open=all asks for).
    const asked = (route.query.open || '').split(',').map(s => s.trim().replace(/\/$/, '')).filter(Boolean)
    if (!asked.length) for (const f of folders.value.keys()) if (!f.includes('/') && f !== '_system' && f !== 'inbox') expanded.add(f)
    for (const f of asked) {
      if (f === 'all') for (const k of folders.value.keys()) expanded.add(k)
      else if (folders.value.has(f)) for (const a of ancestors(`${f}/x`)) expanded.add(a)
    }
    graph = new Graph({ type: 'undirected' })
    loading.value = false
    await new Promise(r => requestAnimationFrame(r))
    renderer = new Sigma(graph, box.value, {
      allowInvalidContainer: true,
      defaultNodeType: 'border',
      defaultEdgeType: 'curved',
      nodeProgramClasses: { border: BorderProgram },
      edgeProgramClasses: { curved: CurveProgram },
      labelColor: { color: cssColor('label') },
      labelSize: 12.5,
      labelWeight: '600',
      labelFont: '-apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, system-ui, sans-serif',
      labelDensity: 0.55,
      labelGridCellSize: 90,
      labelRenderedSizeThreshold: 8,
      zIndex: true,
      stagePadding: 50,
      minCameraRatio: 0.03,
      maxCameraRatio: 5,
      nodeReducer,
      edgeReducer,
    })
    renderer.on('clickNode', ({ node }) => click(node))
    renderer.on('clickStage', () => { selected.value = null; preview.value = null; setFocus(null); renderer.refresh() })
    renderer.on('enterNode', ({ node, event }) => {
      hovered = node
      setFocus(node)
      showTip(node, event)
      box.value.style.cursor = 'pointer'
      renderer.refresh()
    })
    renderer.on('leaveNode', () => {
      hovered = null
      setFocus(selected.value)
      tip.show = false
      box.value.style.cursor = ''
      renderer.refresh()
    })
    renderer.getMouseCaptor().on('mousemovebody', e => { if (tip.show) placeTip(e.x, e.y) })
    sync()
    settle(6000)
  } catch (e) {
    error.value = e.message
    loading.value = false
  }
})

onBeforeUnmount(() => {
  clearTimeout(layoutTimer)
  layout?.kill()
  layout = null
  renderer?.kill()
  renderer = null
})
</script>

<template>
  <div class="graph-view">
    <div ref="box" class="canvas" />
    <div class="toolbar">
      <div class="search glass">
        <Icon name="magnifyingglass" :size="16" :weight="2.2" class="tertiary" />
        <input v-model="query" type="search" :placeholder="t('Find a note', 'Buscar una nota')" @keydown.enter="suggestions[0] && focusNote(suggestions[0].id)" />
        <div v-if="suggestions.length" class="suggestions glass">
          <button v-for="s in suggestions" :key="s.id" type="button" @click="focusNote(s.id)">
            <i :style="{ background: `var(--${tintOf(s.id)})` }" />
            <span class="s-title">{{ s.title }}</span>
            <span class="s-path">{{ s.id }}</span>
          </button>
        </div>
      </div>
      <div class="actions">
        <span class="count footnote">{{ stats.nodes }} {{ t('nodes', 'nodos') }} · {{ stats.links }} {{ t('links', 'enlaces') }}</span>
        <button type="button" class="btn btn-glass small" @click="expandAll">{{ t('Open all', 'Abrir todo') }}</button>
        <button type="button" class="btn btn-glass small" @click="collapseAll">{{ t('Close all', 'Cerrar todo') }}</button>
        <button type="button" class="icon-btn glass" :title="t('Centre', 'Centrar')" @click="recentre"><Icon name="location" :size="18" /></button>
      </div>
    </div>

    <div v-if="loading" class="centre"><Spinner :size="26" /></div>
    <p v-if="error" class="centre callout danger">{{ error }}</p>

    <div v-if="tip.show" class="tip glass" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }">
      <p class="tip-title" :class="{ mono: tip.kind === 'folder' }">{{ tip.title }}</p>
      <p class="tip-text">{{ tip.text }}</p>
    </div>

    <div v-if="legend.length" class="legend glass">
      <span v-for="b in legend" :key="b.id"><i :style="{ background: `var(--${b.tint})`, color: `var(--${b.tint})` }" />{{ b.id }} <em>{{ b.count }}</em></span>
    </div>

    <aside v-if="preview" class="preview glass">
      <button type="button" class="icon-btn close" @click="preview = null; selected = null"><Icon name="xmark" :size="16" :weight="2.4" /></button>
      <template v-if="preview.loading"><Spinner /></template>
      <p v-else-if="preview.error" class="danger">{{ preview.error }}</p>
      <template v-else>
        <p class="footnote tertiary mono">{{ preview.path }}</p>
        <h2 class="title-3">{{ preview.title }}</h2>
        <p class="p-meta">
          <span class="badge" :class="SENSITIVITY[preview.meta?.sensitivity || 'normal']?.tint">{{ t(...(SENSITIVITY[preview.meta?.sensitivity || 'normal']?.label || ['Normal', 'Normal'])) }}</span>
          <span v-if="preview.meta?.updated" class="footnote secondary">{{ preview.meta.updated }}</span>
          <span v-if="preview.meta?.by" class="footnote secondary">· {{ preview.meta.by }}</span>
        </p>
        <p class="subheadline secondary p-body">{{ (preview.meta?.summary || preview.body || '').replace(/[#*`>|]/g, '').slice(0, 320) }}</p>
        <div v-if="preview.links?.length" class="chips"><span class="footnote tertiary">{{ t('Links to', 'Enlaza con') }}</span>
          <button v-for="l in preview.links.slice(0, 8)" :key="l.path" type="button" class="chip" @click="focusNote(l.path)">{{ l.title }}</button></div>
        <div v-if="preview.backlinks?.length" class="chips"><span class="footnote tertiary">{{ t('Linked from', 'Enlazada desde') }}</span>
          <button v-for="l in preview.backlinks.slice(0, 8)" :key="l.path" type="button" class="chip" @click="focusNote(l.path)">{{ l.title }}</button></div>
        <button type="button" class="btn btn-prominent small" @click="openNote(preview.path)">{{ t('Open note', 'Abrir nota') }}</button>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.graph-view { position: relative; height: 100%; min-height: 100dvh; overflow: hidden; }
.canvas {
  position: absolute; inset: 0;
  background:
    radial-gradient(ellipse 60% 55% at 50% 48%, color-mix(in srgb, var(--purple) 14%, transparent), transparent 70%),
    radial-gradient(ellipse 35% 30% at 78% 22%, color-mix(in srgb, var(--blue) 9%, transparent), transparent 70%),
    radial-gradient(ellipse 35% 30% at 22% 80%, color-mix(in srgb, var(--teal) 8%, transparent), transparent 70%);
}
.toolbar { position: absolute; top: 14px; left: 16px; right: 16px; z-index: 5; display: flex; gap: 10px; align-items: flex-start; pointer-events: none; }
.toolbar > * { pointer-events: auto; }
.search { position: relative; display: flex; align-items: center; gap: 8px; height: 38px; padding: 0 14px; border-radius: 19px; width: min(360px, 100%); box-shadow: 0 0 0 0.5px var(--separator); }
.search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 15px; color: var(--label); outline: none; }
.suggestions { position: absolute; top: 44px; left: 0; right: 0; border-radius: 16px; padding: 6px; display: flex; flex-direction: column; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18); }
.suggestions button { display: grid; grid-template-columns: 10px 1fr; column-gap: 9px; align-items: center; padding: 7px 9px; border-radius: 10px; text-align: left; color: var(--label); }
.suggestions button:hover { background: var(--fill-3); }
.suggestions i { width: 9px; height: 9px; border-radius: 50%; grid-row: span 2; }
.s-title { font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-path { font-size: 11.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actions { margin-left: auto; display: flex; gap: 8px; align-items: center; }
.count { color: var(--label-3); margin-right: 4px; white-space: nowrap; }
.btn.small { height: 34px; padding: 0 14px; font-size: 14px; }
.centre { position: absolute; inset: 0; display: grid; place-items: center; }
.tip { position: absolute; z-index: 8; max-width: 280px; padding: 9px 12px; border-radius: 12px; pointer-events: none; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2), 0 0 0 0.5px var(--separator); }
.tip-title { font-size: 13.5px; font-weight: 600; color: var(--label); }
.tip-text { margin-top: 2px; font-size: 12.5px; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
.legend { position: absolute; left: 16px; bottom: 16px; z-index: 5; display: flex; flex-wrap: wrap; gap: 6px 14px; max-width: min(640px, calc(100% - 32px)); padding: 9px 14px; border-radius: 16px; font-size: 12px; color: var(--label-2); box-shadow: 0 0 0 0.5px var(--separator); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 9px; height: 9px; border-radius: 50%; box-shadow: 0 0 8px currentColor; }
.legend em { font-style: normal; color: var(--label-3); }
.preview { position: absolute; top: 64px; right: 16px; z-index: 6; width: min(340px, calc(100% - 32px)); max-height: calc(100% - 100px); overflow: auto; padding: 16px 18px; border-radius: 20px; display: flex; flex-direction: column; gap: 8px; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18), 0 0 0 0.5px var(--separator); }
.preview .close { position: absolute; top: 10px; right: 10px; width: 28px; height: 28px; }
.preview h2 { padding-right: 26px; }
.p-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.p-body { overflow-wrap: anywhere; }
.chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.chip { padding: 3px 10px; border-radius: 999px; background: var(--fill-3); font-size: 12.5px; color: var(--label); }
.chip:hover { background: var(--fill-2); }
.preview .btn { align-self: flex-start; margin-top: 4px; }
@media (max-width: 820px) {
  .graph-view { min-height: calc(100dvh - 84px); }
  .actions .btn, .count { display: none; }
  .legend { bottom: 92px; }
  .preview { top: auto; bottom: 92px; }
}
</style>
