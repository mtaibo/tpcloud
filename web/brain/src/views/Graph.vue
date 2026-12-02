<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { cssColor, SENSITIVITY, tintOf } from '../colors.js'
import { openNote, route } from '../router.js'

// The brain as a graph: folders are nodes that open into what they hold and close back, notes
// are the dots inside, and lines are the links between notes (bundled between whatever is
// visible: a closed folder carries the links of everything in it).

const box = ref(null)
const loading = ref(true)
const error = ref('')
const query = ref('')
const selected = shallowRef(null)
const preview = shallowRef(null)
const data = shallowRef({ nodes: [], edges: [] })
const expanded = reactive(new Set())

let Sigma, Graph, forceAtlas2
let renderer = null
let graph = null
let hovered = null
const positions = new Map()

const notes = computed(() => data.value.nodes.filter(n => n.kind === 'note'))
const folders = computed(() => new Map(data.value.nodes.filter(n => n.kind === 'folder').map(n => [n.id.slice(0, -1), n])))
const legend = computed(() => {
  const seen = new Map()
  for (const n of notes.value) {
    const b = n.id.includes('/') ? n.id.split('/')[0] : ''
    if (b && !seen.has(b)) seen.set(b, { name: b, tint: tintOf(n.id) })
  }
  return [...seen.entries()].sort().map(([id, v]) => ({ id, ...v }))
})
const suggestions = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return []
  return notes.value.filter(n => n.title.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)).slice(0, 8)
})

const short = text => (text.length > 34 ? `${text.slice(0, 32).trimEnd()}…` : text)

function ancestors(path) {
  const parts = path.split('/')
  const out = []
  for (let i = 1; i < parts.length; i++) out.push(parts.slice(0, i).join('/'))
  return out
}

// What stands for a note right now: the outermost closed folder around it, or the note itself.
function rep(path) {
  for (const a of ancestors(path)) if (!expanded.has(a)) return `${a}/`
  return path
}

function folderVisible(f) {
  return ancestors(`${f}/x`).filter(a => a !== f).every(a => expanded.has(a))
}

function build() {
  const g = new Graph({ multi: false, type: 'undirected' })
  const counts = new Map()
  for (const n of notes.value) {
    for (const a of ancestors(n.id)) counts.set(a, (counts.get(a) || 0) + 1)
  }
  const degree = new Map()
  for (const e of data.value.edges) {
    degree.set(e.source, (degree.get(e.source) || 0) + 1)
    degree.set(e.target, (degree.get(e.target) || 0) + 1)
  }
  const place = (id, near) => {
    if (positions.has(id)) return positions.get(id)
    const base = (near && positions.get(near)) || { x: 0, y: 0 }
    const p = { x: base.x + (Math.random() - 0.5) * 8, y: base.y + (Math.random() - 0.5) * 8 }
    positions.set(id, p)
    return p
  }
  for (const [f, node] of folders.value) {
    if (!folderVisible(f)) continue
    const open = expanded.has(f)
    const parent = ancestors(`${f}/x`).filter(a => a !== f).pop()
    const p = place(`${f}/`, parent ? `${parent}/` : null)
    g.addNode(`${f}/`, {
      ...p, kind: 'folder', open,
      // A folder shows its own name (its _index title can be anything: projects/ is «Ecosystem»).
      label: open ? f.split('/').pop() : `${f.split('/').pop()} · ${counts.get(f) || 0}`,
      title: node.title,
      size: open ? 7 : 8 + Math.sqrt(counts.get(f) || 1) * 2.6,
      forceLabel: open,
      color: cssColor(tintOf(`${f}/x`)),
      borderColor: cssColor('label'),
    })
  }
  for (const n of notes.value) {
    if (rep(n.id) !== n.id) continue
    const parent = n.folder ? `${n.folder}/` : null
    const p = place(n.id, parent)
    const root = n.id === '_index.md'
    g.addNode(n.id, {
      ...p, kind: 'note', label: root ? t('Brain', 'Cerebro') : short(n.title),
      size: root ? 14 : 3.5 + Math.min(7, Math.sqrt(degree.get(n.id) || 0) * 1.6),
      color: root ? cssColor('purple') : cssColor(tintOf(n.id)),
      forceLabel: root,
    })
  }
  // The brain itself in the middle, holding every top-level branch.
  if (g.hasNode('_index.md')) {
    g.forEachNode((id, attrs) => {
      const top = attrs.kind === 'folder' ? !id.slice(0, -1).includes('/') : !id.includes('/') && id !== '_index.md'
      if (top && !g.hasEdge('_index.md', id)) g.addEdge('_index.md', id, { kind: 'tree', size: 1.4, color: cssColor('separator') })
    })
  }
  // Folder membership: an open folder holds its visible children.
  g.forEachNode((id, attrs) => {
    const parent = attrs.kind === 'folder' ? ancestors(id.slice(0, -1) + '/x').filter(a => a !== id.slice(0, -1)).pop() : ancestors(id).pop()
    if (parent && expanded.has(parent) && g.hasNode(`${parent}/`) && !g.hasEdge(`${parent}/`, id)) {
      g.addEdge(`${parent}/`, id, { kind: 'tree', size: 1, color: cssColor('separator') })
    }
  })
  // Links between notes, bundled between what's visible.
  for (const e of data.value.edges) {
    const a = rep(e.source)
    const b = rep(e.target)
    if (a === b || !g.hasNode(a) || !g.hasNode(b)) continue
    if (g.hasEdge(a, b)) {
      const k = g.getEdgeAttribute(a, b, 'weight') || 1
      g.mergeEdgeAttributes(a, b, { kind: 'link', weight: k + 1, size: Math.min(4, 1 + Math.log2(k + 1)) })
    } else {
      g.addEdge(a, b, { kind: 'link', weight: 1, size: 1, color: cssColor('fill') })
    }
  }
  return g
}

function layout(g, iterations) {
  if (g.order < 2) return
  const settings = forceAtlas2.inferSettings(g)
  forceAtlas2.assign(g, { iterations, settings: { ...settings, gravity: 1.4, scalingRatio: 10, slowDown: 2, strongGravityMode: false, barnesHutOptimize: g.order > 300 } })
  g.forEachNode((id, a) => positions.set(id, { x: a.x, y: a.y }))
}

function draw(first = false) {
  graph = build()
  layout(graph, first ? 400 : 120)
  if (!renderer) {
    renderer = new Sigma(graph, box.value, {
      labelColor: { color: cssColor('label') },
      labelSize: 12,
      labelWeight: '500',
      labelFont: '-apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, system-ui, sans-serif',
      labelDensity: 0.6,
      labelRenderedSizeThreshold: 7,
      defaultEdgeColor: cssColor('fill'),
      zIndex: true,
      minCameraRatio: 0.05,
      stagePadding: 60,
      maxCameraRatio: 4,
      nodeReducer,
      edgeReducer,
    })
    renderer.on('clickNode', ({ node }) => click(node))
    renderer.on('clickStage', () => { selected.value = null; preview.value = null; renderer.refresh() })
    renderer.on('enterNode', ({ node }) => { hovered = node; box.value.style.cursor = 'pointer'; renderer.refresh() })
    renderer.on('leaveNode', () => { hovered = null; box.value.style.cursor = ''; renderer.refresh() })
  } else {
    renderer.setGraph(graph)
  }
}

function neighbours(node) {
  return graph?.hasNode(node) ? new Set([node, ...graph.neighbors(node)]) : null
}

function nodeReducer(node, attrs) {
  const res = { ...attrs }
  const focus = hovered || selected.value
  if (attrs.kind === 'folder' && !attrs.open) res.label = attrs.label
  if (focus) {
    const near = neighbours(focus)
    if (near && !near.has(node)) {
      res.color = cssColor('fill')
      res.label = ''
      res.zIndex = 0
    } else {
      res.zIndex = 1
      res.forceLabel = true
    }
  }
  if (node === selected.value) res.highlighted = true
  return res
}

function edgeReducer(edge, attrs) {
  const res = { ...attrs }
  const focus = hovered || selected.value
  if (focus && graph) {
    const [a, b] = graph.extremities(edge)
    if (a !== focus && b !== focus) res.hidden = true
    else res.color = cssColor('purple')
  }
  return res
}

async function click(node) {
  const attrs = graph.getNodeAttributes(node)
  if (attrs.kind === 'folder') {
    const f = node.slice(0, -1)
    if (expanded.has(f)) {
      for (const e of [...expanded]) if (e === f || e.startsWith(`${f}/`)) expanded.delete(e)
    } else {
      expanded.add(f)
    }
    selected.value = null
    preview.value = null
    draw()
    return
  }
  selected.value = node
  renderer.refresh()
  preview.value = { path: node, loading: true }
  try {
    const n = await get(`/note?path=${encodeURIComponent(node)}`)
    if (selected.value === node) preview.value = n
  } catch (e) {
    preview.value = { path: node, error: e.message }
  }
}

function focus(path) {
  query.value = ''
  for (const a of ancestors(path)) expanded.add(a)
  draw()
  requestAnimationFrame(() => {
    const d = renderer.getNodeDisplayData(path)
    if (d) renderer.getCamera().animate({ x: d.x, y: d.y, ratio: 0.35 }, { duration: 450 })
    click(path)
  })
}

function expandAll() {
  for (const f of folders.value.keys()) expanded.add(f)
  draw()
}
function collapseAll() {
  expanded.clear()
  selected.value = null
  preview.value = null
  draw()
}
function recentre() {
  renderer?.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1 }, { duration: 400 })
}

onMounted(async () => {
  try {
    const [sigma, graphology, fa2, d] = await Promise.all([
      import('sigma'), import('graphology'), import('graphology-layout-forceatlas2'), get('/graph'),
    ])
    Sigma = sigma.default
    Graph = graphology.default
    forceAtlas2 = fa2.default
    data.value = d
    loading.value = false
    // /brain/graph?open=projects,topics (or ?open=all) opens those folders straight away.
    const wanted = (route.query.open || '').split(',').map(s => s.trim().replace(/\/$/, '')).filter(Boolean)
    for (const f of wanted) {
      if (f === 'all') for (const k of folders.value.keys()) expanded.add(k)
      else if (folders.value.has(f)) for (const a of [...ancestors(`${f}/x`)]) expanded.add(a)
    }
    requestAnimationFrame(() => draw(true))
  } catch (e) {
    error.value = e.message
    loading.value = false
  }
})

onBeforeUnmount(() => { renderer?.kill(); renderer = null })
</script>

<template>
  <div class="graph-view">
    <div class="toolbar">
      <div class="search glass">
        <Icon name="magnifyingglass" :size="16" :weight="2.2" class="tertiary" />
        <input v-model="query" type="search" :placeholder="t('Find a note', 'Buscar una nota')" @keydown.enter="suggestions[0] && focus(suggestions[0].id)" />
        <div v-if="suggestions.length" class="suggestions glass">
          <button v-for="s in suggestions" :key="s.id" type="button" @click="focus(s.id)">
            <i :style="{ background: `var(--${tintOf(s.id)})` }" />
            <span class="s-title">{{ s.title }}</span>
            <span class="s-path">{{ s.id }}</span>
          </button>
        </div>
      </div>
      <div class="actions">
        <button type="button" class="btn btn-glass small" @click="expandAll">{{ t('Open all', 'Abrir todo') }}</button>
        <button type="button" class="btn btn-glass small" @click="collapseAll">{{ t('Close all', 'Cerrar todo') }}</button>
        <button type="button" class="icon-btn glass" :title="t('Centre', 'Centrar')" @click="recentre"><Icon name="location" :size="18" /></button>
      </div>
    </div>

    <div ref="box" class="canvas" />
    <div v-if="loading" class="centre"><Spinner :size="26" /></div>
    <p v-if="error" class="centre callout danger">{{ error }}</p>

    <div v-if="legend.length" class="legend glass">
      <span v-for="b in legend" :key="b.id"><i :style="{ background: `var(--${b.tint})` }" />{{ b.name }}</span>
      <span class="hint">{{ t('Click a folder to open or close it', 'Pulsa una carpeta para abrirla o cerrarla') }}</span>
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
        <p v-if="preview.links?.length" class="footnote secondary">{{ t('Links to', 'Enlaza con') }}: {{ preview.links.map(l => l.title).join(', ') }}</p>
        <p v-if="preview.backlinks?.length" class="footnote secondary">{{ t('Linked from', 'Enlazada desde') }}: {{ preview.backlinks.map(l => l.title).join(', ') }}</p>
        <button type="button" class="btn btn-prominent small" @click="openNote(preview.path)">{{ t('Open note', 'Abrir nota') }}</button>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.graph-view { position: relative; height: 100%; min-height: 100dvh; }
.canvas { position: absolute; inset: 0; }
.toolbar { position: absolute; top: 14px; left: 16px; right: 16px; z-index: 5; display: flex; gap: 10px; align-items: flex-start; pointer-events: none; }
.toolbar > * { pointer-events: auto; }
.search { position: relative; display: flex; align-items: center; gap: 8px; height: 38px; padding: 0 14px; border-radius: 19px; width: min(360px, 100%); box-shadow: 0 0 0 0.5px var(--separator); }
.search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 15px; color: var(--label); outline: none; }
.suggestions { position: absolute; top: 44px; left: 0; right: 0; border-radius: 16px; padding: 6px; display: flex; flex-direction: column; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.12); }
.suggestions button { display: grid; grid-template-columns: 10px 1fr; column-gap: 9px; align-items: center; padding: 7px 9px; border-radius: 10px; text-align: left; color: var(--label); }
.suggestions button:hover { background: var(--fill-3); }
.suggestions i { width: 9px; height: 9px; border-radius: 50%; grid-row: span 2; }
.s-title { font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-path { font-size: 11.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actions { margin-left: auto; display: flex; gap: 8px; align-items: center; }
.btn.small { height: 34px; padding: 0 14px; font-size: 14px; }
.centre { position: absolute; inset: 0; display: grid; place-items: center; }
.legend { position: absolute; left: 16px; bottom: 16px; z-index: 5; display: flex; flex-wrap: wrap; gap: 6px 14px; max-width: min(640px, calc(100% - 32px)); padding: 9px 14px; border-radius: 16px; font-size: 12px; color: var(--label-2); box-shadow: 0 0 0 0.5px var(--separator); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 9px; height: 9px; border-radius: 50%; }
.legend .hint { color: var(--label-3); }
.preview { position: absolute; top: 64px; right: 16px; z-index: 6; width: min(340px, calc(100% - 32px)); padding: 16px 18px; border-radius: 20px; display: flex; flex-direction: column; gap: 8px; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.12), 0 0 0 0.5px var(--separator); }
.preview .close { position: absolute; top: 10px; right: 10px; width: 28px; height: 28px; }
.preview h2 { padding-right: 26px; }
.p-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.p-body { overflow-wrap: anywhere; }
.preview .btn { align-self: flex-start; margin-top: 4px; }
@media (max-width: 820px) {
  .graph-view { min-height: calc(100dvh - 84px); }
  .actions .btn { display: none; }
  .legend { bottom: 92px; }
  .preview { top: auto; bottom: 92px; }
}
</style>
