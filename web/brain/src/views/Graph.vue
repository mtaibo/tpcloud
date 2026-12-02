<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { cssColor, SENSITIVITY, tintOf } from '../colors.js'
import { openNote, route } from '../router.js'

// The brain as a living network: the brain in the middle, its branches around it, each folder a
// neuron whose notes branch out like dendrites. Folders open and close with a click and everything
// glides to its new place. Positions are computed (no physics, so it's instant whatever the size)
// from a radial tree, loosened with a stable jitter so it reads as a web and not as rings, and the
// whole thing breathes slightly. Drag with the right button (or shift) to turn it, scroll or pinch
// to zoom. Generated notes (histories, structures, READMEs, dotfiles files) are hidden unless asked.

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
const showLinks = ref(true)
const stats = reactive({ nodes: 0, links: 0 })

let Sigma, Graph, CurveProgram, BorderProgram
let renderer = null
let graph = null
let hovered = null
let neighbourSet = null
let anim = null
let glideState = null
const base = new Map()   // where each node rests (the drift is added on top)
const phase = new Map()  // each node's own breathing
const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
const palette = {}

// Names people read: the note's `label`, else its title tidied up; folders by their `_index` label
// or title; the top branches by what they are.
const BRANCH_NAMES = {
  _system: ['System', 'Sistema'], inbox: ['Inbox', 'Bandeja'], me: ['Me', 'Yo'], projects: ['Projects', 'Proyectos'],
  udc: ['University', 'Universidad'], topics: ['Topics', 'Temas'], journal: ['Journal', 'Diario'], sources: ['Sources', 'Fuentes'],
}
const cap = s => s ? s[0].toLocaleUpperCase() + s.slice(1) : s
const human = seg => cap(seg.replace(/^_+/, '').replace(/[-_]+/g, ' ').trim())
function pretty(title) {
  let s = (title || '').trim()
  s = s.replace(/^[^·]{1,40}·\s+/, '')                         // "tpcloud · the Mac plan" → "the Mac plan"
  if (s.includes(': ')) s = s.split(': ').slice(1).join(': ')     // "TPCloud: README" → "README"
  s = s.replace(/\s*\([^)]*\)/g, '').replace(/^(the|a|an)\s+/i, '').replace(/[\s,.;:·]+$/, '')
  s = cap(s)
  return s.length > 30 ? `${s.slice(0, 28).trimEnd()}…` : s
}
function folderName(f) {
  const node = byId.value.get(`${f}/`)
  if (node?.label) return node.label
  if (!f.includes('/') && BRANCH_NAMES[f]) return t(...BRANCH_NAMES[f])
  const title = node?.title || ''
  const seg = f.split('/').pop()
  // An `_index` title that's just the folder's own name (or a repo name) says nothing more.
  if (!title || title.toLowerCase().replace(/[^a-z0-9]/g, '') === seg.toLowerCase().replace(/[^a-z0-9]/g, '')) return human(seg)
  return pretty(title)
}
const noteName = n => n.label || pretty(n.title)
function hash(str, salt = 0) {
  let h = 2166136261 ^ salt
  for (let i = 0; i < str.length; i++) h = Math.imul(h ^ str.charCodeAt(i), 16777619)
  return ((h >>> 0) % 10000) / 10000
}

const isGenerated = n => n.id.includes('/files/') && n.id.startsWith('projects/dotfiles/') || (n.tags || '').match(/"(history|structure|readme|config)"/) !== null
const allNotes = computed(() => data.value.nodes.filter(n => n.kind === 'note'))
const notes = computed(() => allNotes.value.filter(n => showGenerated.value || !isGenerated(n)))
const byId = computed(() => new Map(data.value.nodes.map(n => [n.id, n])))
const folderSet = computed(() => {
  const s = new Set()
  for (const n of notes.value) for (const a of ancestors(n.id)) s.add(a)
  return s
})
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
  return [...seen.entries()].sort().map(([id, v]) => ({ id, name: folderName(id), ...v }))
})
const suggestions = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return []
  return allNotes.value.filter(n => n.title.toLowerCase().includes(q) || (n.label || '').toLowerCase().includes(q) || n.id.toLowerCase().includes(q)).slice(0, 8)
})

function ancestors(path) {
  const parts = path.split('/')
  const out = []
  for (let i = 1; i < parts.length; i++) out.push(parts.slice(0, i).join('/'))
  return out
}
// Sigma blends premultiplied colours (ONE, ONE_MINUS_SRC_ALPHA), so the channels are scaled by
// alpha here; a plain rgba() would come out opaque on a dark background.
function rgba(hex, alpha) {
  const m = /^#?([0-9a-f]{6})$/i.exec((hex || '').trim())
  if (!m) return hex
  const n = parseInt(m[1], 16)
  const k = v => Math.round(v * alpha)
  return `rgba(${k((n >> 16) & 255)}, ${k((n >> 8) & 255)}, ${k(n & 255)}, ${alpha})`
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

// Positions: a radial tree where every node hangs from its parent rather than sitting on a global
// ring. The brain's branches share the full circle; inside a folder, its children fan out from the
// folder itself around the way it points, the fan opening wider the more children it has (up to
// ~200°, so it doesn't fold back over its neighbours). Shares go by the square root of each
// subtree's size, so one big open folder doesn't squeeze its closed siblings together. Lengths and
// angles get a stable jitter, so the map grows like dendrites and reads as a network, not circles.
function layout(tree) {
  const pos = new Map([['', { x: 0, y: 0 }]])
  const STEP = [0, 200, 160, 125, 100, 88, 78]
  const place = (id, px, py, dir) => {
    const node = tree.get(id)
    const kids = node.children
    if (!kids.length) return
    const w = kids.map(c => Math.sqrt(tree.get(c).weight))
    const total = w.reduce((s, v) => s + v, 0)
    const half = id ? Math.min(1.75, 0.3 + 0.2 * kids.length) : Math.PI
    const spread = id ? Math.min(2.4, Math.max(0.9, Math.sqrt(kids.length) / 2.2)) : 1
    let cum = 0
    kids.forEach((c, i) => {
      const child = tree.get(c)
      const leaf = !c.endsWith('/')
      const h1 = hash(c, 1)
      const h2 = hash(c, 2)
      const u = (cum + w[i] / 2) / total
      cum += w[i]
      const slot = (2 * half * w[i]) / total
      const ang = (id ? dir - half : -Math.PI / 2) + u * 2 * half + (h2 - 0.5) * slot * (leaf ? 0.5 : 0.25)
      const step = STEP[Math.min(child.depth, STEP.length - 1)]
      // Leaves hang at uneven lengths; folders alternate a little so neighbours' labels don't collide.
      const len = step * spread * (leaf ? 0.6 + h1 * 0.75 : (i % 2 ? 1.18 : 0.92) + h1 * 0.15)
      const x = px + Math.cos(ang) * len
      const y = py + Math.sin(ang) * len
      pos.set(c, { x, y })
      place(c, x, y, ang)
    })
  }
  place('', 0, 0, 0)
  return pos
}

function sync(animate = true) {
  const tree = visibleTree()
  const pos = layout(tree)
  const want = new Map()
  const rootNote = byId.value.get('_index.md')
  want.set('_index.md', { kind: 'root', label: t('Brain', 'Cerebro'), size: 26, color: palette.purple, borderColor: 'rgba(255,255,255,0.9)', borderSize: 0.08, haloColor: rgba(palette.purple, 0.25), haloSize: 0.4, forceLabel: true, ...pos.get('') })
  for (const [id, node] of tree) {
    if (!id) continue
    const p = pos.get(id)
    if (id.endsWith('/')) {
      const f = id.slice(0, -1)
      const open = expanded.has(f)
      const n = counts.value.get(f) || 0
      const c = col(id)
      const name = folderName(f)
      want.set(id, {
        kind: 'folder', open, label: open ? name : `${name} · ${n}`,
        size: open ? 11 : 10 + Math.sqrt(n) * 3, color: open ? rgba(c, 0.25) : c, borderColor: open ? c : rgba(palette.label, 0.8),
        borderSize: open ? 0.2 : 0.07, haloColor: rgba(c, open ? 0.12 : 0.2), haloSize: 0.35,
        forceLabel: node.depth <= 2 || !open, ...p,
      })
    } else {
      const n = byId.value.get(id)
      const c = col(id)
      want.set(id, {
        kind: 'note', label: noteName(n), size: 4.5 + Math.min(8, Math.sqrt(n.words || 0) / 7),
        color: n.status === 'superseded' ? rgba(c, 0.35) : c, borderColor: rgba(c, 0.5), borderSize: 0.1,
        haloColor: rgba(c, 0.18), haloSize: 0.4, forceLabel: false, ...p,
      })
    }
  }
  if (!rootNote) want.get('_index.md').label = t('Brain', 'Cerebro')

  // Nodes: drop what's gone, add what's new at its parent's place, then glide everyone.
  const from = new Map()
  graph.forEachNode(id => {
    if (!want.has(id)) { graph.dropNode(id); base.delete(id) } else from.set(id, { ...base.get(id) })
  })
  for (const [id, attrs] of want) {
    const { x, y, ...rest } = attrs
    if (graph.hasNode(id)) graph.mergeNodeAttributes(id, rest)
    else {
      const parent = ancestors(id.replace(/\/$/, '')).pop()
      const start = (parent && base.has(`${parent}/`)) ? base.get(`${parent}/`) : { x: 0, y: 0 }
      graph.addNode(id, { ...rest, x: start.x, y: start.y })
      base.set(id, { x: start.x, y: start.y })
      from.set(id, { x: start.x, y: start.y })
      phase.set(id, hash(id, 7) * Math.PI * 2)
    }
  }
  // Edges: the tree (soft lines) and the links between notes (faint curves, bundled).
  graph.clearEdges()
  for (const [id, node] of tree) {
    for (const c of node.children) {
      const src = id || '_index.md'
      if (!graph.hasEdge(src, c)) graph.addEdge(src, c, { kind: 'tree', type: 'curved', curvature: (hash(c, 3) - 0.5) * 0.5, size: id ? 0.7 : 1.3, color: rgba(col(c), id ? 0.45 : 0.6) })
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
    graph.addEdge(a, b, { kind: 'link', type: 'curved', curvature: 0.3 + hash(key, 4) * 0.25, size: Math.min(2.4, 0.4 + Math.log2(w + 1) * 0.5), color: rgba(col(a), 0.16) })
  }
  stats.nodes = graph.order
  stats.links = links.size
  glide(from, new Map([...want].map(([id, a]) => [id, { x: a.x, y: a.y }])), animate ? 480 : 0)
}

function glide(from, to, ms) {
  glideState = { from, to, t0: performance.now(), ms }
  if (!ms) step(performance.now())
}

// One loop moves everything: the glide to new places and a slow breathing on top of it.
const ease = k => 1 - Math.pow(1 - k, 3)
function step(now) {
  if (!graph) return
  if (glideState) {
    const { from, to, t0, ms } = glideState
    const k = ms ? Math.min(1, (now - t0) / ms) : 1
    const e = ease(k)
    for (const [id, p] of to) {
      const f = from.get(id) || p
      base.set(id, { x: f.x + (p.x - f.x) * e, y: f.y + (p.y - f.y) * e })
    }
    if (k >= 1) glideState = null
  }
  const s = now / 1000
  const amp = calm ? 0 : 3.2
  graph.updateEachNodeAttributes((id, a) => {
    const b = base.get(id)
    if (!b) return a
    if (id === '_index.md') return { ...a, x: b.x, y: b.y, haloSize: calm ? 0.4 : 0.38 + Math.sin(s * 1.6) * 0.1 }
    const ph = phase.get(id) || 0
    a.x = b.x + Math.cos(s * 0.55 + ph) * amp
    a.y = b.y + Math.sin(s * 0.42 + ph * 1.3) * amp
    return a
  }, { attributes: ['x', 'y', 'haloSize'] })
}
function loop(now) {
  step(now)
  anim = requestAnimationFrame(loop)
}

// Turning the map: drag with the right button (or shift + drag) like turning a wheel around the
// middle of the screen. Two fingers turn it on touch screens (sigma does that itself).
let turning = null
function angleAt(e) {
  const r = box.value.getBoundingClientRect()
  return Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2))
}
function turnStart(e) {
  if (e.button !== 2 && !(e.button === 0 && e.shiftKey)) return
  e.preventDefault()
  e.stopPropagation()
  turning = { from: angleAt(e), angle: renderer.getCamera().getState().angle }
  box.value.classList.add('turning')
  window.addEventListener('mousemove', turnMove)
  window.addEventListener('mouseup', turnEnd)
}
function turnMove(e) {
  if (!turning) return
  renderer.getCamera().setState({ angle: turning.angle - (angleAt(e) - turning.from) })
}
function turnEnd() {
  turning = null
  box.value?.classList.remove('turning')
  window.removeEventListener('mousemove', turnMove)
  window.removeEventListener('mouseup', turnEnd)
}
function zoom(by) {
  const cam = renderer?.getCamera()
  if (!cam) return
  by > 0 ? cam.animatedZoom({ duration: 260, factor: 1.6 }) : cam.animatedUnzoom({ duration: 260, factor: 1.6 })
}
function onKey(e) {
  if (!renderer || e.target.closest?.('input, textarea')) return
  if (e.key === '+' || e.key === '=') zoom(1)
  else if (e.key === '-') zoom(-1)
  else if (e.key === '0') recentre()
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
    tip.title = folderName(f)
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
  renderer?.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1, angle: 0 }, { duration: 500 })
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
        { size: { attribute: 'haloSize', defaultValue: 0 }, color: { attribute: 'haloColor' } },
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
      labelDensity: 0.9,
      labelGridCellSize: 70,
      labelRenderedSizeThreshold: 7,
      zIndex: true,
      stagePadding: 80,
      minCameraRatio: 0.04,
      maxCameraRatio: 4,
      zoomingRatio: 1.25,
      zoomDuration: 180,
      enableCameraRotation: true,
      // Nodes grow a little as you zoom in, so zooming reveals labels instead of only spreading dots.
      zoomToSizeRatioFunction: r => Math.pow(r, 0.6),
      nodeReducer,
      edgeReducer,
    })
    renderer.on('clickNode', ({ node }) => click(node))
    renderer.on('doubleClickNode', e => e.preventSigmaDefault())
    box.value.addEventListener('mousedown', turnStart, true)
    box.value.addEventListener('contextmenu', e => e.preventDefault())
    window.addEventListener('keydown', onKey)
    renderer.on('rightClickNode', e => e.preventSigmaDefault?.())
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
    anim = requestAnimationFrame(loop)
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
  turnEnd()
  window.removeEventListener('keydown', onKey)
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
            <span class="s-title">{{ s.label || s.title }}</span>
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
    <div class="zoom glass">
      <button type="button" :title="t('Zoom in', 'Acercar')" @click="zoom(1)">+</button>
      <button type="button" :title="t('Zoom out', 'Alejar')" @click="zoom(-1)">−</button>
    </div>

    <div v-if="loading" class="centre"><Spinner :size="26" /></div>
    <p v-if="error" class="centre callout danger">{{ error }}</p>

    <div v-if="tip.show" class="tip glass" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }">
      <p class="tip-title">{{ tip.title }}</p>
      <p class="tip-text">{{ tip.text }}</p>
    </div>

    <div v-if="legend.length" class="legend glass">
      <span v-for="b in legend" :key="b.id"><i :style="{ background: `var(--${b.tint})`, color: `var(--${b.tint})` }" />{{ b.name }} <em>{{ b.count }}</em></span>
      <span class="hint">{{ t('click a folder to open it · right-drag to turn · scroll to zoom', 'pulsa una carpeta para abrirla · arrastra con clic derecho para girar · rueda para zoom') }}</span>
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
    radial-gradient(ellipse at 50% 48%, color-mix(in srgb, var(--purple) 16%, transparent) 0, transparent 42%),
    radial-gradient(ellipse at 22% 78%, color-mix(in srgb, var(--blue) 7%, transparent) 0, transparent 40%),
    radial-gradient(ellipse at 80% 20%, color-mix(in srgb, var(--indigo) 7%, transparent) 0, transparent 38%);
}
.canvas.turning { cursor: grabbing !important; }
.zoom { position: absolute; right: 16px; bottom: 16px; z-index: 5; display: flex; flex-direction: column; border-radius: 16px; overflow: hidden; box-shadow: 0 0 0 0.5px var(--separator); }
.zoom button { width: 40px; height: 38px; font-size: 20px; font-weight: 500; color: var(--label); }
.zoom button + button { border-top: 0.5px solid var(--separator); }
.zoom button:hover { background: var(--fill-3); }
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
  .legend { bottom: 92px; right: 72px; }
  .legend .hint { display: none; }
  .zoom { bottom: 92px; }
  .preview { top: auto; bottom: 92px; }
}
</style>
