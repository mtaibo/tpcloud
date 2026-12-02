<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { cssColor, SENSITIVITY, tintOf } from '../colors.js'
import { openNote, route } from '../router.js'

// The brain as a radial map: the brain in the middle, its branches on the first ring, what each
// holds further out. Folders open and close with a click and everything glides to its new place.
// Positions are computed (no physics), so it's instant whatever the size; the links between notes
// are faint curves that light up around whatever you point at. Generated notes (histories,
// structures, READMEs, dotfiles files) are hidden unless asked for.

const box = ref(null)
const loading = ref(true)
const error = ref('')
const query = ref('')
const selected = shallowRef(null)
const preview = shallowRef(null)
const tip = reactive({ show: false, x: 0, y: 0, title: '', text: '' })
const data = shallowRef({ nodes: [], edges: [] })
const expanded = reactive(new Set())
const showGenerated = ref(false)
const showLinks = ref(false)
const stats = reactive({ nodes: 0, links: 0 })

let Sigma, Graph, CurveProgram, BorderProgram
let renderer = null
let graph = null
let hovered = null
let neighbourSet = null
let anim = null
const palette = {}

const isGenerated = n => n.id.includes('/files/') && n.id.startsWith('projects/dotfiles/') || (n.tags || '').match(/"(history|structure|readme|config)"/) !== null
const allNotes = computed(() => data.value.nodes.filter(n => n.kind === 'note'))
const notes = computed(() => allNotes.value.filter(n => showGenerated.value || !isGenerated(n)))
const byId = computed(() => new Map(data.value.nodes.map(n => [n.id, n])))
const folderSet = computed(() => {
  const s = new Set()
  for (const n of notes.value) for (const a of ancestors(n.id)) s.add(a)
  return s
})
const folderTitle = computed(() => new Map(data.value.nodes.filter(n => n.kind === 'folder').map(n => [n.id.slice(0, -1), n.title])))
const counts = computed(() => {
  const c = new Map()
  for (const n of notes.value) for (const a of ancestors(n.id)) c.set(a, (c.get(a) || 0) + 1)
  return c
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
  return allNotes.value.filter(n => n.title.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)).slice(0, 8)
})

function ancestors(path) {
  const parts = path.split('/')
  const out = []
  for (let i = 1; i < parts.length; i++) out.push(parts.slice(0, i).join('/'))
  return out
}
const short = text => {
  const tail = text.includes(': ') ? text.split(': ').slice(1).join(': ') : text
  return tail.length > 28 ? `${tail.slice(0, 26).trimEnd()}…` : tail
}
function rgba(hex, alpha) {
  const m = /^#?([0-9a-f]{6})$/i.exec((hex || '').trim())
  if (!m) return hex
  const n = parseInt(m[1], 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}
// Colours read from CSS once (reading them per node and frame is what made it slow).
function loadPalette() {
  for (const c of ['label', 'purple', 'blue', 'pink', 'orange', 'green', 'teal', 'yellow', 'gray', 'indigo', 'mint', 'cyan', 'red', 'separator']) palette[c] = cssColor(c)
}
const col = id => palette[tintOf(id.endsWith('/') ? `${id}x` : id)] || palette.gray

// What stands for a note right now: the outermost closed folder around it, or the note itself.
function rep(path) {
  for (const a of ancestors(path)) if (!expanded.has(a)) return `${a}/`
  return path
}

// The visible tree: id → { children, depth, weight }.
function visibleTree() {
  const tree = new Map([['', { id: '', children: [], depth: 0 }]])
  const addChild = (parent, id, depth) => {
    if (!tree.has(id)) {
      tree.set(id, { id, children: [], depth })
      tree.get(parent).children.push(id)
    }
  }
  for (const n of notes.value) {
    if (n.id === '_index.md') continue
    let parent = ''
    const anc = ancestors(n.id)
    let shown = true
    for (let i = 0; i < anc.length; i++) {
      const f = anc[i]
      addChild(parent, `${f}/`, i + 1)
      if (!expanded.has(f)) { shown = false; break }
      parent = `${f}/`
    }
    if (shown) addChild(parent, n.id, anc.length + 1)
  }
  const weigh = id => {
    const node = tree.get(id)
    node.children.sort((a, b) => (a.endsWith('/') === b.endsWith('/') ? a.localeCompare(b) : a.endsWith('/') ? -1 : 1))
    node.weight = node.children.length ? node.children.reduce((s, c) => s + weigh(c), 0) : 1
    return node.weight
  }
  weigh('')
  return tree
}

// Radial positions: each subtree gets an arc as wide as its weight, each depth its own ring.
function layout(tree) {
  const pos = new Map([['', { x: 0, y: 0 }]])
  const RING = [0, 150, 270, 380, 480, 570, 650]
  const place = (id, a0, a1) => {
    const node = tree.get(id)
    let a = a0
    for (const c of node.children) {
      const span = (a1 - a0) * (tree.get(c).weight / node.weight)
      const mid = a + span / 2
      const r = RING[Math.min(tree.get(c).depth, RING.length - 1)] + Math.max(0, tree.get(c).depth - RING.length + 1) * 80
      pos.set(c, { x: Math.cos(mid) * r, y: Math.sin(mid) * r })
      place(c, a, a + span)
      a += span
    }
  }
  place('', -Math.PI / 2, Math.PI * 1.5)
  return pos
}

function sync(animate = true) {
  const tree = visibleTree()
  const pos = layout(tree)
  const want = new Map()
  const rootNote = byId.value.get('_index.md')
  want.set('_index.md', { kind: 'root', label: t('Brain', 'Cerebro'), size: 20, color: palette.purple, borderColor: 'rgba(255,255,255,0.9)', borderSize: 0.16, forceLabel: true, ...pos.get('') })
  for (const [id, node] of tree) {
    if (!id) continue
    const p = pos.get(id)
    if (id.endsWith('/')) {
      const f = id.slice(0, -1)
      const open = expanded.has(f)
      const n = counts.value.get(f) || 0
      const c = col(id)
      want.set(id, {
        kind: 'folder', open, label: open ? f.split('/').pop() : `${f.split('/').pop()} · ${n}`,
        size: open ? 8 : 8 + Math.sqrt(n) * 2.6, color: open ? rgba(c, 0.18) : c, borderColor: open ? c : rgba(palette.label, 0.9),
        borderSize: open ? 0.4 : 0.1, forceLabel: node.depth <= 2 || !open, ...p,
      })
    } else {
      const n = byId.value.get(id)
      const c = col(id)
      want.set(id, {
        kind: 'note', label: short(n.title), size: 3.5 + Math.min(7, Math.sqrt(n.words || 0) / 8),
        color: n.status === 'superseded' ? rgba(c, 0.35) : c, borderColor: rgba(c, 0.3), borderSize: 0.35, forceLabel: false, ...p,
      })
    }
  }
  if (!rootNote) want.get('_index.md').label = t('Brain', 'Cerebro')

  // Nodes: drop what's gone, add what's new at its parent's place, then glide everyone.
  const from = new Map()
  graph.forEachNode((id, a) => { if (!want.has(id)) graph.dropNode(id); else from.set(id, { x: a.x, y: a.y }) })
  for (const [id, attrs] of want) {
    const { x, y, ...rest } = attrs
    if (graph.hasNode(id)) graph.mergeNodeAttributes(id, rest)
    else {
      const parent = ancestors(id.replace(/\/$/, '')).pop()
      const start = (parent && graph.hasNode(`${parent}/`)) ? graph.getNodeAttributes(`${parent}/`) : { x: 0, y: 0 }
      graph.addNode(id, { ...rest, x: start.x, y: start.y })
      from.set(id, { x: start.x, y: start.y })
    }
  }
  // Edges: the tree (soft lines) and the links between notes (faint curves, bundled).
  graph.clearEdges()
  for (const [id, node] of tree) {
    for (const c of node.children) {
      const src = id || '_index.md'
      if (!graph.hasEdge(src, c)) graph.addEdge(src, c, { kind: 'tree', type: 'line', size: id ? 0.8 : 1.4, color: rgba(col(c), id ? 0.35 : 0.55) })
    }
  }
  const links = new Map()
  for (const e of data.value.edges) {
    const a = rep(e.source)
    const b = rep(e.target)
    if (a === b || !graph.hasNode(a) || !graph.hasNode(b)) continue
    const key = a < b ? `${a}|${b}` : `${b}|${a}`
    links.set(key, (links.get(key) || 0) + 1)
  }
  for (const [key, w] of links) {
    const [a, b] = key.split('|')
    if (graph.hasEdge(a, b)) continue
    // Links between notes stay out of the way until you point at a node (or turn them all on).
    graph.addEdge(a, b, { kind: 'link', type: 'curved', curvature: 0.35, size: Math.min(3, 0.5 + Math.log2(w + 1) * 0.6), color: rgba(col(a), 0.18) })
  }
  stats.nodes = graph.order
  stats.links = links.size
  glide(from, new Map([...want].map(([id, a]) => [id, { x: a.x, y: a.y }])), animate ? 480 : 0)
}

function glide(from, to, ms) {
  cancelAnimationFrame(anim)
  const t0 = performance.now()
  const ease = k => 1 - Math.pow(1 - k, 3)
  const step = now => {
    const k = ms ? Math.min(1, (now - t0) / ms) : 1
    const e = ease(k)
    for (const [id, p] of to) {
      if (!graph.hasNode(id)) continue
      const f = from.get(id) || p
      graph.mergeNodeAttributes(id, { x: f.x + (p.x - f.x) * e, y: f.y + (p.y - f.y) * e })
    }
    if (k < 1) anim = requestAnimationFrame(step)
  }
  anim = requestAnimationFrame(step)
}

function setFocus(node) {
  neighbourSet = node && graph?.hasNode(node) ? new Set([node, ...graph.neighbors(node)]) : null
}

function nodeReducer(node, attrs) {
  if (!neighbourSet) return attrs
  if (neighbourSet.has(node)) return { ...attrs, zIndex: 2, forceLabel: true }
  return { ...attrs, color: palette.dim, borderColor: 'rgba(0,0,0,0)', label: '', zIndex: 0 }
}

function edgeReducer(edge, attrs) {
  const focus = hovered || selected.value
  if (!focus) return attrs.kind === 'link' && !showLinks.value ? { ...attrs, hidden: true } : attrs
  const [a, b] = graph.extremities(edge)
  if (a !== focus && b !== focus) return { ...attrs, hidden: true }
  return { ...attrs, color: attrs.kind === 'link' ? palette.purple : rgba(palette.label, 0.5), size: Math.max(1.4, attrs.size), zIndex: 2 }
}

function placeTip(x, y) {
  const w = box.value?.clientWidth || 0
  tip.x = x + 300 > w ? x - 300 : x + 14
  tip.y = y + 14
}

function showTip(node, event) {
  const a = graph.getNodeAttributes(node)
  const n = byId.value.get(node)
  if (a.kind === 'folder') {
    const f = node.slice(0, -1)
    tip.title = folderTitle.value.get(f) || f
    tip.text = a.open ? t('Click to close', 'Pulsa para cerrar') : t(`${counts.value.get(f) || 0} notes · click to open`, `${counts.value.get(f) || 0} notas · pulsa para abrir`)
  } else {
    tip.title = n?.title || t('Brain', 'Cerebro')
    tip.text = n?.summary || node
  }
  placeTip(event?.x ?? 0, event?.y ?? 0)
  tip.show = true
}

async function click(node) {
  const attrs = graph.getNodeAttributes(node)
  tip.show = false
  if (attrs.kind === 'folder') {
    const f = node.slice(0, -1)
    if (expanded.has(f)) for (const e of [...expanded]) { if (e === f || e.startsWith(`${f}/`)) expanded.delete(e) }
    else expanded.add(f)
    selected.value = null
    preview.value = null
    hovered = null
    setFocus(null)
    sync()
    return
  }
  if (attrs.kind === 'root') { openNote('_index.md'); return }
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
  const n = byId.value.get(path)
  if (n && isGenerated(n)) showGenerated.value = true
  for (const a of ancestors(path)) expanded.add(a)
  sync()
  setTimeout(() => {
    if (!graph.hasNode(path)) return
    const d = renderer.getNodeDisplayData(path)
    if (d) renderer.getCamera().animate({ x: d.x, y: d.y, ratio: 0.35 }, { duration: 600 })
    click(path)
  }, 520)
}

function toggleGenerated(v) {
  showGenerated.value = v
  sync()
}
function openLevel() {
  for (const f of folderSet.value) if (f.split('/').length <= 2) expanded.add(f)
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

let scheme = null
onMounted(async () => {
  try {
    const [sigma, graphology, curve, border, d] = await Promise.all([
      import('sigma'), import('graphology'), import('@sigma/edge-curve'), import('@sigma/node-border'), get('/graph'),
    ])
    Sigma = sigma.default
    Graph = graphology.default
    CurveProgram = curve.default
    BorderProgram = border.createNodeBorderProgram({
      borders: [
        { size: { attribute: 'borderSize', defaultValue: 0.2 }, color: { attribute: 'borderColor' } },
        { size: { fill: true }, color: { attribute: 'color' } },
      ],
    })
    loadPalette()
    palette.dim = rgba(palette.label, 0.07)
    data.value = d
    const asked = (route.query.open || '').split(',').map(s => s.trim().replace(/\/$/, '')).filter(Boolean)
    if (asked.includes('all')) { showGenerated.value = true }
    for (const f of folderSet.value) {
      if (asked.includes('all')) expanded.add(f)
      else if (asked.some(a => a === f || a.startsWith(`${f}/`))) expanded.add(f)
    }
    if (!asked.length) for (const f of folderSet.value) if (!f.includes('/') && !['_system', 'inbox', 'journal'].includes(f)) expanded.add(f)
    graph = new Graph({ type: 'undirected' })
    loading.value = false
    await new Promise(r => requestAnimationFrame(r))
    renderer = new Sigma(graph, box.value, {
      allowInvalidContainer: true,
      defaultNodeType: 'border',
      nodeProgramClasses: { border: BorderProgram },
      edgeProgramClasses: { curved: CurveProgram },
      labelColor: { color: palette.label },
      labelSize: 12.5,
      labelWeight: '600',
      labelFont: '-apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, system-ui, sans-serif',
      labelDensity: 0.7,
      labelGridCellSize: 80,
      labelRenderedSizeThreshold: 6,
      zIndex: true,
      stagePadding: 40,
      minCameraRatio: 0.05,
      maxCameraRatio: 3,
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
    sync(false)
    // Light or dark changed: recolour.
    scheme = window.matchMedia('(prefers-color-scheme: dark)')
    scheme.onchange = () => { loadPalette(); palette.dim = rgba(palette.label, 0.07); renderer.setSetting('labelColor', { color: palette.label }); sync(false) }
  } catch (e) {
    error.value = e.message
    loading.value = false
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(anim)
  if (scheme) scheme.onchange = null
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
      <div class="actions glass">
        <label class="gen"><span>{{ t('Links', 'Enlaces') }}</span><Toggle :model-value="showLinks" @update:model-value="v => { showLinks = v; renderer?.refresh() }" /></label>
        <label class="gen"><span>{{ t('Generated', 'Generadas') }}</span><Toggle :model-value="showGenerated" @update:model-value="toggleGenerated" /></label>
        <button type="button" class="btn btn-plain small" @click="openLevel">{{ t('Open', 'Abrir') }}</button>
        <button type="button" class="btn btn-plain small" @click="collapseAll">{{ t('Close', 'Cerrar') }}</button>
        <button type="button" class="icon-btn" :title="t('Centre', 'Centrar')" @click="recentre"><Icon name="location" :size="17" /></button>
      </div>
    </div>

    <div v-if="loading" class="centre"><Spinner :size="26" /></div>
    <p v-if="error" class="centre callout danger">{{ error }}</p>

    <div v-if="tip.show" class="tip glass" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }">
      <p class="tip-title">{{ tip.title }}</p>
      <p class="tip-text">{{ tip.text }}</p>
    </div>

    <div v-if="legend.length" class="legend glass">
      <span v-for="b in legend" :key="b.id"><i :style="{ background: `var(--${b.tint})`, color: `var(--${b.tint})` }" />{{ b.id }} <em>{{ b.count }}</em></span>
      <span class="hint">{{ stats.nodes }} · {{ t('click a folder to open it', 'pulsa una carpeta para abrirla') }}</span>
    </div>

    <aside v-if="preview" class="preview glass">
      <button type="button" class="icon-btn close" @click="preview = null; selected = null; setFocus(null)"><Icon name="xmark" :size="16" :weight="2.4" /></button>
      <template v-if="preview.loading"><Spinner /></template>
      <p v-else-if="preview.error" class="danger">{{ preview.error }}</p>
      <template v-else>
        <p class="footnote tertiary mono">{{ preview.path }}</p>
        <h2 class="title-3">{{ preview.title }}</h2>
        <p class="p-meta">
          <span class="badge" :class="SENSITIVITY[preview.meta?.sensitivity || 'normal']?.tint">{{ t(...(SENSITIVITY[preview.meta?.sensitivity || 'normal']?.label || ['Normal', 'Normal'])) }}</span>
          <span v-if="preview.status === 'superseded'" class="badge orange">{{ t('Superseded', 'Superada') }}</span>
          <span v-if="preview.due" class="badge red">{{ preview.due }}</span>
          <span v-if="preview.meta?.updated" class="footnote secondary">{{ preview.meta.updated }}</span>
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
    radial-gradient(circle at 50% 50%, color-mix(in srgb, var(--purple) 13%, transparent) 0, transparent 38%),
    radial-gradient(circle at 50% 50%, transparent 0 22%, color-mix(in srgb, var(--label) 4%, transparent) 22.2% 22.4%, transparent 22.6% 41%, color-mix(in srgb, var(--label) 3%, transparent) 41.2% 41.4%, transparent 41.6%);
}
.toolbar { position: absolute; top: 14px; left: 16px; right: 16px; z-index: 5; display: flex; gap: 10px; align-items: flex-start; pointer-events: none; }
.toolbar > * { pointer-events: auto; }
.search { position: relative; display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 14px; border-radius: 20px; width: min(360px, 100%); box-shadow: 0 0 0 0.5px var(--separator); }
.search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 15px; color: var(--label); outline: none; }
.suggestions { position: absolute; top: 46px; left: 0; right: 0; border-radius: 16px; padding: 6px; display: flex; flex-direction: column; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18); }
.suggestions button { display: grid; grid-template-columns: 10px 1fr; column-gap: 9px; align-items: center; padding: 7px 9px; border-radius: 10px; text-align: left; color: var(--label); }
.suggestions button:hover { background: var(--fill-3); }
.suggestions i { width: 9px; height: 9px; border-radius: 50%; grid-row: span 2; }
.s-title { font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-path { font-size: 11.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actions { margin-left: auto; display: flex; gap: 4px; align-items: center; height: 40px; padding: 0 6px 0 14px; border-radius: 20px; box-shadow: 0 0 0 0.5px var(--separator); }
.gen { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--label-2); margin-right: 6px; }
.btn.small { height: 30px; padding: 0 10px; font-size: 14px; }
.actions .icon-btn { width: 32px; height: 32px; }
.centre { position: absolute; inset: 0; display: grid; place-items: center; }
.tip { position: absolute; z-index: 8; max-width: 280px; padding: 9px 12px; border-radius: 12px; pointer-events: none; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2), 0 0 0 0.5px var(--separator); }
.tip-title { font-size: 13.5px; font-weight: 600; color: var(--label); }
.tip-text { margin-top: 2px; font-size: 12.5px; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
.legend { position: absolute; left: 16px; bottom: 16px; z-index: 5; display: flex; flex-wrap: wrap; gap: 6px 14px; max-width: min(680px, calc(100% - 32px)); padding: 9px 14px; border-radius: 16px; font-size: 12px; color: var(--label-2); box-shadow: 0 0 0 0.5px var(--separator); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 9px; height: 9px; border-radius: 50%; box-shadow: 0 0 8px currentColor; }
.legend em { font-style: normal; color: var(--label-3); }
.legend .hint { color: var(--label-3); }
.preview { position: absolute; top: 66px; right: 16px; z-index: 6; width: min(340px, calc(100% - 32px)); max-height: calc(100% - 100px); overflow: auto; padding: 16px 18px; border-radius: 20px; display: flex; flex-direction: column; gap: 8px; box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18), 0 0 0 0.5px var(--separator); }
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
  .actions .btn, .gen span { display: none; }
  .legend { bottom: 92px; }
  .preview { top: auto; bottom: 92px; }
}
</style>
