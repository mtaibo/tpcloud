<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import { ROOT_NOTE, folderNote } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { cssColor, SENSITIVITY, tintOf } from '../colors.js'
import { openNote, route } from '../router.js'

// The brain as a living network in 3D: the brain in the middle, its branches spread over a sphere
// around it, each folder a neuron whose notes branch out in a cone like dendrites. Folders open and
// close with a click and everything glides to its new place. Positions are computed (no physics, so
// it's instant whatever the size) in x, y, z and projected with perspective every frame: what's
// behind is smaller and fainter. Drag with the right button (or shift) to turn it on any axis; it
// turns slowly on its own when left alone. Scroll or pinch to zoom. Generated notes (histories,
// structures, READMEs, dotfiles files) are hidden unless asked.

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

let Sigma, Graph, CurveProgram, BorderProgram, StraightProgram
let renderer = null
let graph = null
let hovered = null
let neighbourSet = null
let anim = null
let glideState = null
const base = new Map()   // where each node rests in 3D (the drift is added on top)
const depth = new Map()  // 0 in front … 1 at the back, for this frame
let rot = tilt()         // the view's rotation, a 3×3 matrix (row-major)
let extent = 600
let lastTouch = -1e9     // when the person last turned the map (the slow spin waits after it)
let lastFrame = 0
let few = false          // few nodes on screen (a small branch entered): every one gets its name
const spin = { yaw: 0, pitch: 0, vyaw: 0, vpitch: 0 }  // drag still to apply, and the throw after release
let pivot = { x: 0, y: 0, z: 0 }                    // the centre, gliding to the root's place
// Entered into a node (right click): the map starts from it instead of the brain. A folder shows
// what it holds; a note, the notes it links to and that link to it.
const focus = shallowRef(null)                      // null | { id: 'udc/ec/' | 'udc/ec/p4.md', kind: 'folder' | 'note' }
const rootId = () => focus.value?.id || ROOT_NOTE
const fullscreen = ref(false)
const canFullscreen = typeof document !== 'undefined' && !!document.documentElement.requestFullscreen
const FOCAL = 1700
const phase = new Map()  // each node's own breathing
const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
const palette = {}

// Two looks for the same 3D map (Miguel, 2026-12-12): Neurons looks best, Crystal reads easiest.
// Chosen in the ⋯ menu and remembered on this device.
const STYLES = {
  crystal: {
    name: ['Crystal', 'Cristal'], fog: 0.6, labelSize: 12.5, labelWeight: '600', label: 'pill',
    note: { size: n => 4 + Math.min(6, Math.sqrt(n.words || 0) / 8), halo: 0, haloA: 0, border: 0.22, borderA: 1, white: true },
    folder: { size: n => 9 + Math.sqrt(n) * 2.6, halo: 0, haloA: 0, border: 0.16, white: true },
    root: { size: 22, halo: 0.25, haloA: 0.18 },
    tree: { type: 'straight', a: 0.22, rootA: 0.3, size: 0.8, rootSize: 1.2, gray: true },
    link: { a: 0.08 },
  },
  neurons: {
    name: ['Neurons', 'Neuronas'], fog: 0.75, labelSize: 12.5, labelWeight: '600', label: 'plain', folderLabels: true,
    note: { size: n => 2.6 + Math.min(4, Math.sqrt(n.words || 0) / 11), halo: 0.6, haloA: 0.14, border: 0, borderA: 0 },
    folder: { size: n => 8 + Math.sqrt(n) * 3, halo: 0.55, haloA: 0.28, border: 0.14, ring: null },
    root: { size: 24, halo: 0.6, haloA: 0.3 },
    tree: { type: 'curved', a: 0.6, rootA: 0.75, size: 1.1, rootSize: 2.6, curve: 0.9, taper: true },
    link: { a: 0.09 },
  },
}
const STYLE_KEY = 'brain-graph-style'
const styleId = ref((() => { try { return STYLES[localStorage.getItem(STYLE_KEY)] ? localStorage.getItem(STYLE_KEY) : 'neurons' } catch { return 'neurons' } })())
const S = () => STYLES[styleId.value]

// Names people read: the note's `label`, else its title tidied up; folders by their own note's label
// or title; the top branches by what they are.
const BRANCH_NAMES = {
  manual: ['Manual', 'Manual'], inbox: ['Inbox', 'Bandeja'], tasks: ['Tasks', 'Tareas'], me: ['Me', 'Yo'], projects: ['Projects', 'Proyectos'],
  udc: ['University', 'Universidad'], topics: ['Topics', 'Temas'], monitors: ['Watching', 'Vigilando'], journal: ['Journal', 'Diario'], sources: ['Sources', 'Fuentes'],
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
  // A folder note's title that's just the folder's own name (or a repo name) says nothing more.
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
// A folder holding a single note is never opened into a branch of one: clicking it opens the note.
const canOpen = f => (counts.value.get(f) || 0) > 1
function openFolder(f) {
  if (canOpen(f)) expanded.add(f)
}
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
  hex = (hex || '').trim().replace(/^#?([0-9a-f])([0-9a-f])([0-9a-f])$/i, '#$1$1$2$2$3$3')
  const m = /^#?([0-9a-f]{6})$/i.exec(hex)
  if (!m) return hex
  const n = parseInt(m[1], 16)
  const k = v => Math.round(v * alpha)
  return `rgba(${k((n >> 16) & 255)}, ${k((n >> 8) & 255)}, ${k(n & 255)}, ${alpha})`
}
// Colours read from CSS once (reading them per node and frame is what made it slow).
function loadPalette() {
  for (const c of ['label', 'purple', 'blue', 'pink', 'orange', 'green', 'teal', 'yellow', 'gray', 'indigo', 'mint', 'cyan', 'red', 'separator']) palette[c] = cssColor(c)
  palette.dim = rgba(palette.label, 0.07)
  palette.pill = cssColor('bg-elevated')
  palette.surface = cssColor('bg-elevated')
}
const col = id => palette[tintOf(id.endsWith('/') ? `${id}x` : id)] || palette.gray

// What stands for a note right now: the outermost closed folder around it, or the note itself.
function rep(path) {
  if (focus.value?.kind === 'note') return path
  const inside = focus.value?.kind === 'folder' ? focus.value.id.slice(0, -1) : ''
  for (const a of ancestors(path)) if (a.length > inside.length && !expanded.has(a)) return `${a}/`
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
  const fo = focus.value
  if (fo?.kind === 'note') {
    // A note in the middle, the notes it links with (either way) around it.
    const around = new Set()
    for (const e of data.value.edges) {
      if (e.source === fo.id && e.target !== fo.id) around.add(e.target)
      if (e.target === fo.id && e.source !== fo.id) around.add(e.source)
    }
    for (const id of around) if (byId.value.has(id)) addChild('', id, 1)
  } else {
    // The whole brain, or the inside of one folder with the folder as the root.
    const inside = fo ? fo.id.slice(0, -1) : ''
    for (const n of notes.value) {
      if (n.id === ROOT_NOTE || (fo && (!n.id.startsWith(`${inside}/`) || n.id === folderNote(inside)))) continue
      let parent = ''
      const anc = ancestors(n.id).filter(a => a.length > inside.length)
      let shown = true
      for (let i = 0; i < anc.length; i++) {
        const f = anc[i]
        addChild(parent, `${f}/`, i + 1)
        if (!expanded.has(f)) { shown = false; break }
        parent = `${f}/`
      }
      if (shown) addChild(parent, n.id, anc.length + 1)
    }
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

// Positions in 3D: every node hangs from its parent. The brain's branches point to evenly spread
// directions on a sphere; inside a folder, its children spread over a cone around the way the
// folder points (a golden-angle spiral, so they never line up), the cone opening wider the more
// children it has. Lengths and angles get a stable jitter, so it grows like dendrites.
const GOLDEN = Math.PI * (3 - Math.sqrt(5))
const norm = v => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / l, v[1] / l, v[2] / l] }
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
function layout(tree) {
  const pos = new Map([['', { x: 0, y: 0, z: 0 }]])
  const STEP = [0, 330, 175, 130, 105, 90, 80]
  const place = (id, p, dir) => {
    const kids = tree.get(id).children
    if (!kids.length) return
    const k = kids.length
    // Heavier subtrees first, so the big branches take the middle of the spread.
    const order = [...kids].sort((a, b) => tree.get(b).weight - tree.get(a).weight)
    const helper = Math.abs(dir[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0]
    const u = norm(cross(dir, helper))
    const v = cross(dir, u)
    const cone = Math.min(1.3, 0.35 + 0.13 * k)
    const spread = id ? Math.min(2.4, Math.max(0.9, Math.sqrt(k) / 2.2)) : 1
    const turn = hash(id || 'root', 5) * Math.PI * 2
    order.forEach((c, i) => {
      const child = tree.get(c)
      const leaf = !c.endsWith('/')
      const h1 = hash(c, 1)
      const h2 = hash(c, 2)
      let d
      if (!id) {
        // Fibonacci sphere for the brain's own branches.
        const y = 1 - (2 * (i + 0.5)) / k
        const r = Math.sqrt(1 - y * y)
        const phi = i * GOLDEN + turn
        d = [Math.cos(phi) * r, y * 0.8, Math.sin(phi) * r]
      } else {
        const theta = (k === 1 ? 0.15 : cone * Math.sqrt((i + 0.5) / k)) + (h2 - 0.5) * 0.18
        const phi = i * GOLDEN + turn + (h1 - 0.5) * 0.5
        const side = [u[0] * Math.cos(phi) + v[0] * Math.sin(phi), u[1] * Math.cos(phi) + v[1] * Math.sin(phi), u[2] * Math.cos(phi) + v[2] * Math.sin(phi)]
        d = [0, 1, 2].map(j => dir[j] * Math.cos(theta) + side[j] * Math.sin(theta))
      }
      d = norm(d)
      const step = STEP[Math.min(child.depth, STEP.length - 1)]
      const len = step * spread * (leaf ? 0.6 + h1 * 0.75 : 0.9 + h1 * 0.3)
      const q = { x: p.x + d[0] * len, y: p.y + d[1] * len, z: p.z + d[2] * len }
      pos.set(c, q)
      place(c, q, d)
    })
  }
  place('', pos.get(''), [0, 0, 1])
  return pos
}

// The view: a rotation matrix, turned like a trackball, and a perspective projection.
function tilt() {
  return matmul(rotX(-0.35), rotY(0.4))
}
function rotX(a) { const c = Math.cos(a), s = Math.sin(a); return [1, 0, 0, 0, c, -s, 0, s, c] }
function rotY(a) { const c = Math.cos(a), s = Math.sin(a); return [c, 0, s, 0, 1, 0, -s, 0, c] }
function matmul(a, b) {
  const o = new Array(9)
  for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) o[r * 3 + c] = a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c]
  return o
}
// Colours fade with depth: sigma's colours are premultiplied, so scaling every channel and alpha by
// the same factor makes a colour more transparent on any background. Cached, it runs per frame.
const fadeCache = new Map()
function fade(color, f) {
  if (!color || f >= 0.999) return color
  const k = Math.round(f * 20) / 20
  const key = `${color}|${k}`
  let out = fadeCache.get(key)
  if (out) return out
  let r, g, b, a = 1
  const hex = /^#?([0-9a-f]{6})$/i.exec(color.trim())
  const m = /rgba?\(([^)]+)\)/.exec(color)
  if (hex) { const n = parseInt(hex[1], 16); r = (n >> 16) & 255; g = (n >> 8) & 255; b = n & 255 }
  else if (m) [r, g, b, a = 1] = m[1].split(',').map(Number)
  else return color
  out = `rgba(${Math.round(r * k)}, ${Math.round(g * k)}, ${Math.round(b * k)}, ${(a * k).toFixed(3)})`
  if (fadeCache.size > 4000) fadeCache.clear()
  fadeCache.set(key, out)
  return out
}

function sync(animate = true) {
  const tree = visibleTree()
  const pos = layout(tree)
  few = tree.size <= 45
  const want = new Map()
  const rootNote = byId.value.get(ROOT_NOTE)
  const root = rootId()
  const rc = focus.value ? col(root) : palette.purple
  const rootLabel = !focus.value ? t('Brain', 'Cerebro')
    : focus.value.kind === 'folder' ? folderName(root.slice(0, -1)) : noteName(byId.value.get(root) || { title: root })
  const st = S()
  want.set(root, { kind: 'root', label: rootLabel, size: st.root.size, color: rc, borderColor: 'rgba(255,255,255,0.9)', borderSize: 0.08, haloColor: rgba(rc, st.root.haloA), haloSize: st.root.halo, forceLabel: true, ...pos.get('') })
  for (const [id, node] of tree) {
    if (!id) continue
    const p = pos.get(id)
    if (id.endsWith('/')) {
      const f = id.slice(0, -1)
      const open = expanded.has(f)
      const n = counts.value.get(f) || 0
      const c = col(id)
      const name = folderName(f)
      const F = st.folder
      want.set(id, {
        kind: 'folder', open, label: open ? name : `${name} · ${n}`,
        size: open ? F.size(1) : F.size(n), color: open ? rgba(c, 0.25) : c,
        borderColor: open ? c : F.white ? palette.surface : (F.ring || rgba(c, 0.9)),
        borderSize: open ? 0.2 : F.border, haloColor: rgba(c, open ? F.haloA / 2 : F.haloA), haloSize: F.halo,
        forceLabel: st.folderLabels || node.depth <= 2 || !open, ...p,
      })
    } else {
      const n = byId.value.get(id)
      const c = col(id)
      const Nn = st.note
      want.set(id, {
        kind: 'note', label: noteName(n), size: Nn.size(n),
        color: n.status === 'superseded' ? rgba(c, 0.35) : c, borderColor: Nn.white ? palette.surface : rgba(c, Nn.borderA), borderSize: Nn.border,
        haloColor: rgba(c, Nn.haloA), haloSize: Nn.halo, forceLabel: few, ...p,
      })
    }
  }
  if (!rootNote && !focus.value) want.get(ROOT_NOTE).label = t('Brain', 'Cerebro')
  // What the projection scales or fades every frame starts from these.
  // Sigma sizes are in pixels: on a phone the same nodes would crowd the screen.
  const shrink = Math.min(1, Math.pow((box.value?.clientWidth || 900) / 900, 0.7))
  for (const a of want.values()) Object.assign(a, { haloSize0: a.haloSize, size0: a.size * shrink, color0: a.color, border0: a.borderColor, halo0: a.haloColor, label0: a.label })

  // Nodes: drop what's gone, add what's new at its parent's place, then glide everyone.
  const from = new Map()
  graph.forEachNode(id => {
    if (!want.has(id)) { graph.dropNode(id); base.delete(id) } else from.set(id, { ...base.get(id) })
  })
  for (const [id, attrs] of want) {
    const { x, y, z, ...rest } = attrs
    if (graph.hasNode(id)) graph.mergeNodeAttributes(id, rest)
    else {
      const parent = ancestors(id.replace(/\/$/, '')).pop()
      const start = (parent && base.has(`${parent}/`)) ? { ...base.get(`${parent}/`) } : { x: 0, y: 0, z: 0 }
      graph.addNode(id, { ...rest, x: start.x, y: start.y })
      base.set(id, { ...start })
      from.set(id, { ...start })
      phase.set(id, hash(id, 7) * Math.PI * 2)
    }
  }
  // Edges: the tree (soft lines) and the links between notes (faint curves, bundled).
  graph.clearEdges()
  for (const [id, node] of tree) {
    for (const c of node.children) {
      const src = id || root
      const T = st.tree
      const depthOf = tree.get(c).depth
      const size = T.taper ? Math.max(0.5, T.rootSize / depthOf) : id ? T.size : T.rootSize
      if (!graph.hasEdge(src, c)) graph.addEdge(src, c, { kind: 'tree', type: T.type, curvature: (hash(c, 3) - 0.5) * (T.curve || 0), size, color: rgba(T.gray ? palette.label : col(c), id ? T.a : T.rootA) })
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
    graph.addEdge(a, b, { kind: 'link', type: 'curved', curvature: 0.3 + hash(key, 4) * 0.25, size: Math.min(2.4, 0.4 + Math.log2(w + 1) * 0.5), color: rgba(col(a), st.link.a) })
  }
  stats.nodes = graph.order
  stats.links = links.size
  // A fixed frame around the whole sphere, so turning it never rescales the view.
  // Framed on where most nodes are (around the median distance: seen in perspective the cloud looks
  // smaller than its farthest leaf), so the brain fills the screen; the few beyond it are a scroll
  // away.
  const dist = [...want.values()].map(a => Math.hypot(a.x, a.y, a.z || 0)).sort((p, q) => p - q)
  extent = Math.max(250, dist[dist.length - 1] || 0)
  const e = Math.max(220, dist[Math.floor(dist.length * 0.6)] || 0) * 0.85
  renderer.setCustomBBox({ x: [-e, e], y: [-e, e] })
  glide(from, new Map([...want].map(([id, a]) => [id, { x: a.x, y: a.y, z: a.z || 0 }])), animate ? 520 : 0)
}

function glide(from, to, ms) {
  glideState = { from, to, t0: performance.now(), ms }
  if (!ms) step(performance.now())
}

// One loop moves everything: the glide to new places, a slow breathing, the slow spin when nobody
// is turning it, and the projection of every node from 3D onto the screen.
const ease = k => 1 - Math.pow(1 - k, 3)
function step(now) {
  if (!graph) return
  const dt = Math.min(0.05, (now - (lastFrame || now)) / 1000)
  lastFrame = now
  if (glideState) {
    const { from, to, t0, ms } = glideState
    const k = ms ? Math.min(1, (now - t0) / ms) : 1
    const e = ease(k)
    for (const [id, p] of to) {
      const f = from.get(id) || p
      base.set(id, { x: f.x + (p.x - f.x) * e, y: f.y + (p.y - f.y) * e, z: f.z + (p.z - f.z) * e })
    }
    if (k >= 1) glideState = null
  }
  // The drag is applied smoothly (a share of what's left each frame), and when the button is let
  // go the map keeps turning a little and slows down, like something with weight.
  const take = 1 - Math.exp(-dt * 22)
  let yaw = spin.yaw * take
  let pitch = spin.pitch * take
  spin.yaw -= yaw
  spin.pitch -= pitch
  if (turning) {
    // The throw is how fast it was turning in the last moments, capped so a flick never spins it
    // round (about a third of a turn at most after letting go).
    const cap = v => Math.max(-3, Math.min(3, v))
    if (dt > 0) { spin.vyaw = cap(spin.vyaw * 0.75 + (yaw / dt) * 0.25); spin.vpitch = cap(spin.vpitch * 0.75 + (pitch / dt) * 0.25) }
  } else if (!calm && (Math.abs(spin.vyaw) > 0.01 || Math.abs(spin.vpitch) > 0.01)) {
    yaw += spin.vyaw * dt
    pitch += spin.vpitch * dt
    const decay = Math.exp(-dt * 4)
    spin.vyaw *= decay
    spin.vpitch *= decay
    lastTouch = now
  }
  if (yaw || pitch) rot = matmul(rotX(pitch), matmul(rotY(yaw), rot))
  if (!calm && !turning && !hovered && !selected.value && now - lastTouch > 6000) rot = matmul(rotY(dt * 0.12), rot)
  // The centre glides to the node it turns around.
  const centre = rootId()
  const target = base.get(centre) || { x: 0, y: 0, z: 0 }
  const g = 1 - Math.exp(-dt * 6)
  pivot = { x: pivot.x + (target.x - pivot.x) * g, y: pivot.y + (target.y - pivot.y) * g, z: pivot.z + (target.z - pivot.z) * g }
  const s = now / 1000
  const amp = calm ? 0 : 3
  const R = rot
  const fogK = S().fog
  graph.updateEachNodeAttributes((id, a) => {
    const b = base.get(id)
    if (!b) return a
    const ph = phase.get(id) || 0
    const root = id === centre
    const still = root
    const px = b.x - pivot.x + (still ? 0 : Math.cos(s * 0.55 + ph) * amp)
    const py = b.y - pivot.y + (still ? 0 : Math.sin(s * 0.42 + ph * 1.3) * amp)
    const pz = b.z - pivot.z + (still ? 0 : Math.sin(s * 0.5 + ph * 0.7) * amp)
    const x = R[0] * px + R[1] * py + R[2] * pz
    const y = R[3] * px + R[4] * py + R[5] * pz
    const z = R[6] * px + R[7] * py + R[8] * pz
    const persp = FOCAL / (FOCAL - z)
    const d = Math.min(1, Math.max(0, (extent - z) / (2 * extent)))  // 0 front … 1 back
    depth.set(id, d)
    const f = 1 - d * fogK
    a.x = x * persp
    a.y = y * persp
    a.size = a.size0 * persp
    a.color = fade(a.color0, f)
    a.borderColor = fade(a.border0, f)
    a.haloColor = fade(a.halo0, f)
    a.zIndex = 1 - d
    a.label = !few && d > 0.62 && !root ? '' : a.label0
    if (root) a.haloSize = calm ? 0.4 : 0.38 + Math.sin(s * 1.6) * 0.1
    else if (a.halo0 && a.haloSize !== a.haloSize0) a.haloSize = a.haloSize0
    return a
  })
}
const perf = { steps: 0, ms: 0 }
function loop(now) {
  const t0 = performance.now()
  step(now)
  perf.steps++
  perf.ms += performance.now() - t0
  anim = requestAnimationFrame(loop)
}

// Moving the map: drag with the left button and it turns like a trackball (the side facing you
// follows the mouse, at the same speed both ways: dragging across the shorter side of the screen is
// half a turn); drag with the right button (or shift + left) to slide it. Clicks stay as they were:
// a left click opens a node, a right click without dragging makes the node under the mouse the
// centre it turns around (on empty space, the brain again). Sigma never sees the button presses
// (it would pan on a left drag), so clicks are told apart from drags here; hovering is still sigma's.
let turning = null
let lastClick = { node: null, at: 0 }
function turnStart(e) {
  if (e.button !== 0 && e.button !== 2) return
  const pan = e.button === 2 || e.shiftKey
  e.preventDefault()
  e.stopPropagation()
  // What's under the mouse right now (picked from what's drawn: the map may be turning by itself,
  // so the last hover can be stale).
  const r = box.value.getBoundingClientRect()
  let node = null
  try { node = renderer.getNodeAtPosition({ x: e.clientX - r.left, y: e.clientY - r.top }) } catch { node = null }
  turning = { pan, button: e.button, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, node: node || hovered }
  spin.vyaw = spin.vpitch = 0
  lastTouch = performance.now()
  // In the capture phase: sigma stops mousemove from bubbling while a button is down.
  window.addEventListener('mousemove', turnMove, true)
  window.addEventListener('mouseup', turnEnd, true)
}
function turnMove(e) {
  if (!turning) return
  // Sigma doesn't see the moves of a drag: on each one it would look for the node under the mouse
  // by reading pixels back from the GPU, a stall that was most of the cost of turning the map
  // (worse the bigger the canvas, so full screen lagged).
  e.stopPropagation()
  if (Math.hypot(e.clientX - turning.x0, e.clientY - turning.y0) > 4) {
    tip.show = false
    box.value.classList.add('turning')
  }
  if (turning.pan) {
    const r = box.value.getBoundingClientRect()
    const a = renderer.viewportToFramedGraph({ x: turning.x - r.left, y: turning.y - r.top })
    const b = renderer.viewportToFramedGraph({ x: e.clientX - r.left, y: e.clientY - r.top })
    const cam = renderer.getCamera()
    const st = cam.getState()
    cam.setState({ x: st.x + a.x - b.x, y: st.y + a.y - b.y })
  } else {
    const k = Math.PI / Math.max(300, Math.min(box.value.clientWidth, box.value.clientHeight))
    spin.yaw += (e.clientX - turning.x) * k
    spin.pitch += (e.clientY - turning.y) * k
  }
  turning.x = e.clientX
  turning.y = e.clientY
  lastTouch = performance.now()
}
function turnEnd(e) {
  const t0 = turning
  // Let go after holding still: no throw.
  if (t0 && performance.now() - lastTouch > 90) spin.vyaw = spin.vpitch = 0
  turning = null
  lastTouch = performance.now()
  box.value?.classList.remove('turning')
  window.removeEventListener('mousemove', turnMove, true)
  window.removeEventListener('mouseup', turnEnd, true)
  if (!t0 || !e || Math.hypot(e.clientX - t0.x0, e.clientY - t0.y0) >= 5) return
  spin.vyaw = spin.vpitch = 0
  const node = t0.node && graph?.hasNode(t0.node) ? t0.node : null
  const now = performance.now()
  const double = node && lastClick.node === node && now - lastClick.at < 320
  lastClick = { node, at: now }
  if (t0.button === 2 || double) enter(node)
  else if (node) click(node)
  else clearSelection()
}
function drawHover(ctx, data, settings) {
  const label = data.label || graph?.getNodeAttribute(data.key, 'label0')
  const size = settings.labelSize
  ctx.font = `${settings.labelWeight} ${size}px ${settings.labelFont}`
  if (label) {
    const w = ctx.measureText(label).width
    const x = data.x + data.size + 4
    const h = size + 10
    ctx.fillStyle = palette.pill || 'rgba(28, 28, 30, 0.92)'
    ctx.beginPath()
    ctx.roundRect(x - 2, data.y - h / 2, w + 16, h, h / 2)
    ctx.fill()
    ctx.fillStyle = palette.label
    ctx.fillText(label, x + 6, data.y + size / 3)
  }
}
// Labels: a pill for folders (Crystal) or plain text (Neurons).
// On a phone the names have little room: each one goes to the first side of its node where it
// neither leaves the screen nor covers another, trying first where it was, so it doesn't jump.
let labelBoxes = []
const labelSide = new Map()
function placeLabel(data, width, size, screen) {
  const gap = data.size + 5
  const sides = {
    right: [data.x + gap, data.y],
    left: [data.x - gap - width, data.y],
    below: [data.x - width / 2, data.y + gap + size / 2],
    above: [data.x - width / 2, data.y - gap - size / 2],
  }
  const box = ([x, y]) => ({ l: x - 6, r: x + width + 6, t: y - size / 2 - 2, b: y + size / 2 + 2 })
  const free = s => {
    const a = box(sides[s])
    return a.l >= 0 && a.r <= screen && !labelBoxes.some(b => a.l < b.r && a.r > b.l && a.t < b.b && a.b > b.t)
  }
  const last = labelSide.get(data.key)
  const side = [last, 'right', 'left', 'below', 'above'].find(s => s && free(s)) || last || 'right'
  labelSide.set(data.key, side)
  labelBoxes.push(box(sides[side]))
  return sides[side]
}
function drawLabel(ctx, data, settings) {
  if (!data.label) return
  const st = S()
  const size = settings.labelSize
  const folder = graph?.getNodeAttribute(data.key, 'kind') === 'folder' || graph?.getNodeAttribute(data.key, 'kind') === 'root'
  ctx.font = `${folder ? '700' : settings.labelWeight} ${folder ? size + 0.5 : size}px ${settings.labelFont}`
  const width = ctx.measureText(data.label).width
  const screen = ctx.canvas.clientWidth
  const [x, middle] = screen < 768 ? placeLabel(data, width, size, screen) : [data.x + data.size + 5, data.y]
  const y = middle + size / 3
  if (st.label === 'pill' && folder) {
    const w = width
    const h = size + 9
    ctx.fillStyle = palette.pill
    ctx.shadowColor = 'rgba(0,0,0,0.12)'
    ctx.shadowBlur = 6
    ctx.beginPath()
    ctx.roundRect(x - 4, middle - h / 2, w + 14, h, h / 2)
    ctx.fill()
    ctx.shadowBlur = 0
    ctx.fillStyle = palette.label
    ctx.fillText(data.label, x + 3, y)
    return
  }
  ctx.fillStyle = palette.label
  ctx.fillText(data.label, x, y)
}
function setStyle(id) {
  styleId.value = id
  try { localStorage.setItem(STYLE_KEY, id) } catch { /* only for this visit */ }
  loadPalette()
  renderer?.setSetting('labelColor', { color: palette.label })
  renderer?.setSetting('labelSize', S().labelSize)
  renderer?.setSetting('labelWeight', S().labelWeight)
  sync(false)
}

function clearSelection() {
  selected.value = null
  preview.value = null
  setFocus(null)
  renderer?.refresh()
}
// Right click: enter a folder or a note (the map starts from it); on the node already in the
// middle, go up a level; on empty space, back to the brain.
function enter(node) {
  const here = rootId()
  let next = null
  if (!node) next = null
  else if (node === here) {
    const up = ancestors(node.replace(/\/$/, '')).pop()
    next = up ? { id: `${up}/`, kind: 'folder' } : null
  } else if (node === ROOT_NOTE) next = null
  else if (node.endsWith('/')) next = { id: node, kind: 'folder' }
  else next = { id: node, kind: 'note' }
  if ((next?.id || null) === (focus.value?.id || null)) return
  // Entering a folder that isn't huge opens what's directly inside it, so it shows its contents.
  if (next?.kind === 'folder') {
    const f = next.id.slice(0, -1)
    if ((counts.value.get(f) || 0) <= 80) for (const sub of folderSet.value) if (ancestors(`${sub}/x`).at(-2) === f) openFolder(sub)
  }
  focus.value = next
  clearSelection()
  hovered = null
  tip.show = false
  spin.vyaw = spin.vpitch = 0
  renderer.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1 }, { duration: 450 })
  sync()
}
const focusName = computed(() => {
  const f = focus.value
  if (!f) return ''
  return f.kind === 'folder' ? folderName(f.id.slice(0, -1)) : noteName(byId.value.get(f.id) || { title: f.id })
})
// The trail to where the map starts: Brain › Projects › TPCloud, each step clickable.
const crumbs = computed(() => {
  const f = focus.value
  if (!f) return []
  const folder = f.kind === 'folder' ? f.id.slice(0, -1) : null
  const out = ancestors(f.kind === 'folder' ? `${folder}/x` : f.id).map(a => ({ id: `${a}/`, name: folderName(a), kind: 'folder' }))
  if (f.kind === 'note') out.push({ id: f.id, name: noteName(byId.value.get(f.id) || { title: f.id }), kind: 'note' })
  return out
})
function goCrumb(c) {
  if (c.id === focus.value?.id) return
  enter(c.id)
}
// The brain's branches, as coloured chips: the way in without knowing the right click.
const branches = computed(() => {
  const list = [...folderSet.value].filter(f => !f.includes('/')).map(f => ({ id: `${f}/`, name: folderName(f), n: counts.value.get(f) || 0, tint: tintOf(`${f}/x`) }))
  const order = ['projects', 'udc', 'me', 'tasks', 'topics', 'journal', 'monitors', 'inbox', 'manual']
  return list.sort((a, b) => (order.indexOf(a.id.slice(0, -1)) + 1 || 99) - (order.indexOf(b.id.slice(0, -1)) + 1 || 99))
})
const menu = ref(false)
const hint = ref((() => { try { return !localStorage.getItem('brain-graph-hint') } catch { return true } })())
function dismissHint() {
  hint.value = false
  try { localStorage.setItem('brain-graph-hint', '1') } catch { /* fine */ }
}
function toggleFullscreen() {
  const el = box.value?.parentElement
  if (!el) return
  if (document.fullscreenElement) document.exitFullscreen?.()
  else el.requestFullscreen?.().catch(() => {})
}
function onFullscreen() {
  fullscreen.value = !!document.fullscreenElement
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
  if (neighbourSet.has(node)) return { ...attrs, label: attrs.label0, zIndex: 2, forceLabel: true }
  return { ...attrs, color: palette.dim, borderColor: 'rgba(0,0,0,0)', label: '', zIndex: 0 }
}

function edgeReducer(edge, attrs) {
  const focus = hovered || selected.value
  if (!focus) {
    if (attrs.kind === 'link' && !showLinks.value) return { ...attrs, hidden: true }
    const [a, b] = graph.extremities(edge)
    const d = ((depth.get(a) ?? 0) + (depth.get(b) ?? 0)) / 2
    return { ...attrs, color: fade(attrs.color, 1 - d * 0.8) }
  }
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
    // A closed folder with a single note: open that note instead of a branch with one leaf.
    const inside = !expanded.has(f) && notes.value.filter(n => n.id.startsWith(`${f}/`))
    if (inside && inside.length === 1) {
      await showPreview(inside[0].id, node)
      return
    }
    if (expanded.has(f)) for (const e of [...expanded]) { if (e === f || e.startsWith(`${f}/`)) expanded.delete(e) }
    else expanded.add(f)
    selected.value = null
    preview.value = null
    hovered = null
    setFocus(null)
    sync()
    return
  }
  if (attrs.kind === 'root') {
    const f = focus.value
    if (!f) openNote(ROOT_NOTE)
    else if (f.kind === 'note') await showPreview(f.id, node)
    else if (byId.value.has(folderNote(f.id))) await showPreview(folderNote(f.id), node)
    return
  }
  await showPreview(node, node)
}

async function showPreview(path, node) {
  selected.value = node
  setFocus(node)
  renderer.refresh()
  preview.value = { path, loading: true }
  try {
    const n = await get(`/note?path=${encodeURIComponent(path)}`)
    if (selected.value === node) preview.value = n
  } catch (e) {
    preview.value = { path, error: e.message }
  }
}

function focusNote(path) {
  query.value = ''
  const f = focus.value
  if (f && !(f.kind === 'folder' ? path.startsWith(f.id) : path === f.id)) focus.value = null
  const n = byId.value.get(path)
  if (n && isGenerated(n)) showGenerated.value = true
  for (const a of ancestors(path)) openFolder(a)
  sync()
  setTimeout(() => {
    // The note itself, or the single-note folder standing for it.
    const node = graph.hasNode(path) ? path : rep(path)
    if (!graph.hasNode(node)) return
    const d = renderer.getNodeDisplayData(node)
    if (d) renderer.getCamera().animate({ x: d.x, y: d.y, ratio: 0.35 }, { duration: 600 })
    if (node === path) click(path)
    else showPreview(path, node)
  }, 520)
}

function toggleGenerated(v) {
  showGenerated.value = v
  sync()
}
function openLevel() {
  for (const f of folderSet.value) if (f.split('/').length <= 2) openFolder(f)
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
  rot = tilt()
  spin.yaw = spin.pitch = spin.vyaw = spin.vpitch = 0
  lastTouch = performance.now()
  renderer?.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1, angle: 0 }, { duration: 500 })
}

let scheme = null
onMounted(async () => {
  try {
    const [sigma, graphology, curve, border, rendering, d] = await Promise.all([
      import('sigma'), import('graphology'), import('@sigma/edge-curve'), import('@sigma/node-border'), import('sigma/rendering'), get('/graph'),
    ])
    StraightProgram = rendering.EdgeRectangleProgram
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
    data.value = d
    const asked = (route.query.open || '').split(',').map(s => s.trim().replace(/\/$/, '')).filter(Boolean)
    if (asked.includes('all')) { showGenerated.value = true }
    for (const f of folderSet.value) {
      if (asked.includes('all')) openFolder(f)
      else if (asked.some(a => a === f || a.startsWith(`${f}/`))) openFolder(f)
    }
    // A phone starts with the branches closed: open, their names pile up on so little screen.
    if (!asked.length && !window.matchMedia('(max-width: 767px)').matches) for (const f of folderSet.value) if (!f.includes('/') && !['manual', 'inbox', 'journal'].includes(f)) openFolder(f)
    graph = new Graph({ type: 'undirected' })
    loading.value = false
    await new Promise(r => requestAnimationFrame(r))
    renderer = new Sigma(graph, box.value, {
      allowInvalidContainer: true,
      defaultNodeType: 'border',
      nodeProgramClasses: { border: BorderProgram },
      edgeProgramClasses: { curved: CurveProgram, straight: StraightProgram },
      labelColor: { color: palette.label },
      labelSize: S().labelSize,
      labelWeight: S().labelWeight,
      defaultDrawNodeLabel: drawLabel,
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
      enableCameraRotation: false,
      // Nodes grow a little as you zoom in, so zooming reveals labels instead of only spreading dots.
      zoomToSizeRatioFunction: r => Math.pow(r, 0.6),
      // Sigma's hover label is a white box with the label colour on it (white in dark mode, so it
      // can't be read): a pill in the theme's colours instead.
      defaultDrawNodeHover: drawHover,
      nodeReducer,
      edgeReducer,
    })

    box.value.addEventListener('mousedown', turnStart, true)
    box.value.addEventListener('contextmenu', e => e.preventDefault())
    window.addEventListener('keydown', onKey)
    document.addEventListener('fullscreenchange', onFullscreen)
    if (import.meta.env.DEV) window.__brainGraph = { graph, renderer, enter, focus: () => focus.value, rot: () => rot, perf }
    renderer.on('beforeRender', () => { labelBoxes = [] })
    renderer.on('rightClickNode', e => e.preventSigmaDefault?.())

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
    scheme.onchange = () => { loadPalette(); renderer.setSetting('labelColor', { color: palette.label }); sync(false) }
  } catch (e) {
    error.value = e.message
    loading.value = false
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(anim)
  turnEnd()
  window.removeEventListener('keydown', onKey)
  document.removeEventListener('fullscreenchange', onFullscreen)
  if (scheme) scheme.onchange = null
  renderer?.kill()
  renderer = null
})
</script>

<template>
  <div class="graph-view" :class="`style-${styleId}`">
    <div ref="box" class="canvas" />

    <div class="top">
      <nav class="crumbs glass">
        <button type="button" class="crumb root" :class="{ here: !focus }" @click="enter(null)">
          <Icon name="brain" :size="16" :weight="2" />{{ t('Brain', 'Cerebro') }}
        </button>
        <template v-for="c in crumbs" :key="c.id">
          <Icon name="chevron-right" :size="11" :weight="2.6" class="sep" />
          <button type="button" class="crumb" :class="{ here: c.id === focus?.id }" @click="goCrumb(c)">{{ c.name }}</button>
        </template>
      </nav>

      <div class="search glass">
        <Icon name="magnifyingglass" :size="16" :weight="2.2" class="muted" />
        <input v-model="query" type="search" :placeholder="t('Find a note', 'Buscar una nota')" @keydown.enter="suggestions[0] && focusNote(suggestions[0].id)" />
        <div v-if="suggestions.length" class="suggestions glass">
          <button v-for="x in suggestions" :key="x.id" type="button" @click="focusNote(x.id)">
            <i :style="{ background: `var(--${tintOf(x.id)})` }" />
            <span class="s-title">{{ x.label || x.title }}</span>
            <span class="s-path">{{ x.id }}</span>
          </button>
        </div>
      </div>

      <div class="right">
        <div class="menu-wrap">
          <button type="button" class="round glass" :title="t('More', 'Más')" @click="menu = !menu"><Icon name="ellipsis" :size="18" :weight="2.4" /></button>
          <div v-if="menu" class="menu glass" @click.self="menu = false">
            <div class="m-row m-style"><span>{{ t('Look', 'Estilo') }}</span>
              <div class="styles"><button v-for="(v, id) in STYLES" :key="id" type="button" :class="{ on: styleId === id }" @click="setStyle(id)">{{ t(...v.name) }}</button></div>
            </div>
            <hr />
            <label class="m-row"><span>{{ t('Links between notes', 'Enlaces entre notas') }}</span><Toggle :model-value="showLinks" @update:model-value="v => { showLinks = v; renderer?.refresh() }" /></label>
            <label class="m-row"><span>{{ t('Generated notes', 'Notas generadas') }}</span><Toggle :model-value="showGenerated" @update:model-value="toggleGenerated" /></label>
            <hr />
            <button type="button" class="m-row" @click="openLevel(); menu = false"><Icon name="plus" :size="15" />{{ t('Open every branch', 'Abrir todas las ramas') }}</button>
            <button type="button" class="m-row" @click="collapseAll(); menu = false"><Icon name="minus" :size="15" />{{ t('Close everything', 'Cerrar todo') }}</button>
            <button type="button" class="m-row" @click="recentre(); menu = false"><Icon name="location" :size="15" />{{ t('Centre the view', 'Centrar la vista') }}</button>
            <button v-if="canFullscreen" type="button" class="m-row" @click="toggleFullscreen(); menu = false"><Icon :name="fullscreen ? 'fullscreen-exit' : 'fullscreen'" :size="15" />{{ fullscreen ? t('Exit full screen', 'Salir de pantalla completa') : t('Full screen', 'Pantalla completa') }}</button>
          </div>
        </div>
      </div>
    </div>

    <nav v-if="!focus" class="legend">
      <button v-for="b in branches" :key="b.id" type="button" class="chip glass" :title="t('Enter', 'Entrar')" @click="enter(b.id)">
        <i :style="{ background: `var(--${b.tint})` }" />{{ b.name }}<b>{{ b.n }}</b>
      </button>
    </nav>

    <div class="zoom glass">
      <button type="button" :title="t('Zoom in', 'Acercar')" @click="zoom(1)">+</button>
      <button type="button" :title="t('Zoom out', 'Alejar')" @click="zoom(-1)">−</button>
    </div>

    <button v-if="hint && !loading" type="button" class="hint glass" @click="dismissHint">
      {{ t('Drag to turn · click a folder to open it · double-click to enter', 'Arrastra para girar · clic en una carpeta para abrirla · doble clic para entrar') }}
      <Icon name="xmark" :size="12" :weight="2.6" />
    </button>

    <div v-if="loading" class="centre"><Spinner :size="26" /></div>
    <p v-if="error" class="centre callout danger">{{ error }}</p>

    <div v-if="tip.show" class="tip glass" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }">
      <p class="tip-title">{{ tip.title }}</p>
      <p class="tip-text">{{ tip.text }}</p>
    </div>

    <aside v-if="preview" class="preview glass" :style="{ '--tint': `var(--${tintOf(preview.path || 'x')})` }">
      <button type="button" class="round close" @click="preview = null; selected = null; setFocus(null)"><Icon name="xmark" :size="14" :weight="2.6" /></button>
      <template v-if="preview.loading"><Spinner /></template>
      <p v-else-if="preview.error" class="danger">{{ preview.error }}</p>
      <template v-else>
        <p class="p-kicker"><i />{{ (preview.path || '').split('/').slice(0, -1).join(' › ') || t('Brain', 'Cerebro') }}</p>
        <h2 class="p-title">{{ preview.title }}</h2>
        <p class="p-meta">
          <span v-if="preview.meta?.type" class="badge gray">{{ preview.meta.type }}</span>
          <span v-if="(preview.meta?.sensitivity || 'normal') !== 'normal'" class="badge" :class="SENSITIVITY[preview.meta.sensitivity]?.tint">{{ t(...SENSITIVITY[preview.meta.sensitivity].label) }}</span>
          <span v-if="preview.status === 'superseded'" class="badge orange">{{ t('Superseded', 'Superada') }}</span>
          <span v-if="preview.meta?.updated" class="p-date">{{ preview.meta.updated }}</span>
        </p>
        <p class="p-body">{{ (preview.meta?.summary || preview.body || '').replace(/[#*`>|]/g, '').slice(0, 320) }}</p>
        <div class="p-actions">
          <button type="button" class="btn btn-prominent small" @click="openNote(preview.path)">{{ t('Read', 'Leer') }}</button>
          <button v-if="preview.links?.length || preview.backlinks?.length" type="button" class="btn btn-glass small" @click="enter(preview.path)">{{ t('See its links', 'Ver sus enlaces') }}</button>
        </div>
        <div v-if="preview.links?.length" class="chips"><span class="c-label">{{ t('Links to', 'Enlaza con') }}</span>
          <button v-for="l in preview.links.slice(0, 8)" :key="l.path" type="button" class="chip-s" @click="focusNote(l.path)">{{ l.title }}</button></div>
        <div v-if="preview.backlinks?.length" class="chips"><span class="c-label">{{ t('Linked from', 'Enlazada desde') }}</span>
          <button v-for="l in preview.backlinks.slice(0, 8)" :key="l.path" type="button" class="chip-s" @click="focusNote(l.path)">{{ l.title }}</button></div>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.graph-view { position: relative; height: 100%; min-height: 100dvh; overflow: hidden; background: var(--bg); }
.canvas { position: absolute; inset: 0; }
.style-crystal .canvas {
  background-color: var(--bg);
  background-image: radial-gradient(circle, color-mix(in srgb, var(--label) 9%, transparent) 1px, transparent 1.2px);
  background-size: 26px 26px;
}
.style-neurons .canvas {
  background:
    radial-gradient(ellipse 60% 55% at 50% 50%, color-mix(in srgb, var(--purple) 9%, transparent), transparent 75%),
    radial-gradient(ellipse 120% 100% at 50% 50%, transparent 55%, color-mix(in srgb, var(--label) 7%, transparent)),
    var(--bg);
}
.canvas.turning { cursor: grabbing !important; }
/* No backdrop blur over the map: it redraws every frame (measured: the main cost of moving it). */
.graph-view .glass { -webkit-backdrop-filter: none; backdrop-filter: none; background: color-mix(in srgb, var(--bg-elevated) 92%, transparent); box-shadow: 0 0 0 0.5px var(--separator), 0 4px 16px rgba(0, 0, 0, 0.08); }
.muted { color: var(--label-3); }

.top { position: absolute; top: 14px; left: 16px; right: 16px; z-index: 5; display: grid; grid-template-columns: 1fr auto 1fr; gap: 10px; align-items: start; pointer-events: none; }
.top > * { pointer-events: auto; }
.crumbs { justify-self: start; display: flex; align-items: center; gap: 2px; height: 40px; padding: 0 6px; border-radius: 20px; max-width: 100%; overflow: hidden; white-space: nowrap; }
.crumb { display: flex; align-items: center; gap: 6px; height: 30px; padding: 0 10px; border-radius: 15px; font-size: 14px; font-weight: 500; color: var(--label-2); }
.crumb:hover { background: var(--fill-3); color: var(--label); }
.crumb.here { color: var(--label); font-weight: 600; }
.crumb.root { color: var(--accent); }
.sep { color: var(--label-3); flex-shrink: 0; }
.search { position: relative; display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 14px; border-radius: 20px; width: min(340px, 34vw); }
.search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 15px; color: var(--label); outline: none; }
.suggestions { position: absolute; top: 46px; left: 0; right: 0; border-radius: 16px; padding: 6px; display: flex; flex-direction: column; }
.suggestions button { display: grid; grid-template-columns: 10px 1fr; column-gap: 9px; align-items: center; padding: 7px 9px; border-radius: 10px; text-align: left; color: var(--label); }
.suggestions button:hover { background: var(--fill-3); }
.suggestions i { width: 9px; height: 9px; border-radius: 50%; grid-row: span 2; }
.s-title { font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.s-path { font-size: 11.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.right { justify-self: end; display: flex; gap: 8px; align-items: center; }
.styles { display: flex; gap: 2px; padding: 2px; border-radius: 9px; background: var(--fill-3); }
.styles button { height: 26px; padding: 0 10px; border-radius: 7px; font-size: 12.5px; font-weight: 500; color: var(--label); }
.styles button.on { background: var(--bg-elevated); box-shadow: 0 1px 3px rgba(0, 0, 0, 0.12); font-weight: 600; }
.round { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 50%; color: var(--label); }
.menu-wrap { position: relative; }
.menu { position: absolute; top: 48px; right: 0; width: 260px; padding: 6px; border-radius: 16px; display: flex; flex-direction: column; }
.menu hr { border: 0; border-top: 0.5px solid var(--separator); margin: 4px 8px; }
.m-row { display: flex; align-items: center; gap: 10px; min-height: 38px; padding: 0 10px; border-radius: 10px; font-size: 14px; color: var(--label); text-align: left; }
.m-row span { flex: 1; }
button.m-row:hover { background: var(--fill-3); }

.legend { position: absolute; left: 16px; bottom: 16px; right: 80px; z-index: 5; display: flex; flex-wrap: wrap; gap: 6px; pointer-events: none; }
.legend .chip { pointer-events: auto; display: inline-flex; align-items: center; gap: 7px; height: 32px; padding: 0 12px; border-radius: 16px; font-size: 13px; font-weight: 500; color: var(--label); transition: transform 0.2s cubic-bezier(0.34, 1.36, 0.64, 1); }
.legend .chip:hover { transform: translateY(-2px); }
.legend i { width: 9px; height: 9px; border-radius: 50%; }
.legend b { font-weight: 500; color: var(--label-3); font-variant-numeric: tabular-nums; }
.zoom { position: absolute; right: 16px; bottom: 16px; z-index: 5; display: flex; flex-direction: column; border-radius: 16px; overflow: hidden; }
.zoom button { width: 40px; height: 38px; font-size: 20px; font-weight: 500; color: var(--label); }
.zoom button + button { border-top: 0.5px solid var(--separator); }
.zoom button:hover { background: var(--fill-3); }
.hint { position: absolute; left: 50%; bottom: 64px; transform: translateX(-50%); z-index: 5; display: flex; align-items: center; gap: 10px; padding: 8px 14px; border-radius: 16px; font-size: 13px; color: var(--label-2); white-space: nowrap; }
.centre { position: absolute; inset: 0; display: grid; place-items: center; }
.tip { position: absolute; z-index: 8; max-width: 280px; padding: 9px 12px; border-radius: 12px; pointer-events: none; }
.tip-title { font-size: 13.5px; font-weight: 600; color: var(--label); }
.tip-text { margin-top: 2px; font-size: 12.5px; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }

.preview { position: absolute; top: 66px; right: 16px; z-index: 6; width: min(360px, calc(100% - 32px)); max-height: calc(100% - 130px); overflow: auto; padding: 18px 20px; border-radius: 22px; display: flex; flex-direction: column; gap: 10px; }
.preview::before { content: ''; position: absolute; left: 0; right: 0; top: 0; height: 4px; background: var(--tint); }
.preview .close { position: absolute; top: 12px; right: 12px; width: 28px; height: 28px; background: var(--fill-3); }
.p-kicker { display: flex; align-items: center; gap: 7px; font-size: 12px; font-weight: 600; color: var(--label-2); padding-right: 30px; }
.p-kicker i { width: 8px; height: 8px; border-radius: 50%; background: var(--tint); flex-shrink: 0; }
.p-title { font-size: 21px; line-height: 26px; font-weight: 700; color: var(--label); }
.p-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.p-date { font-size: 12px; color: var(--label-3); }
.p-body { font-size: 14.5px; line-height: 1.45; color: var(--label-2); overflow-wrap: anywhere; }
.p-actions { display: flex; gap: 8px; }
.btn.small { height: 34px; padding: 0 16px; font-size: 14px; }
.chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.c-label { width: 100%; font-size: 12px; color: var(--label-3); }
.chip-s { padding: 4px 10px; border-radius: 999px; background: var(--fill-3); font-size: 12.5px; color: var(--label); }
.chip-s:hover { background: var(--fill-2); }
@media (max-width: 900px) {
  .top { grid-template-columns: 1fr auto; }
  .search { grid-column: 1 / -1; grid-row: 2; width: 100%; }
}
@media (max-width: 767px) {
  .top { top: calc(14px + env(safe-area-inset-top)); }
  .legend { bottom: calc(82px + env(safe-area-inset-bottom)); scrollbar-width: none; flex-wrap: nowrap; overflow-x: auto; right: 16px; }
  .zoom { display: none; }
  .hint { display: none; }
  .crumbs { max-width: calc(100vw - 200px); }
  .preview { top: auto; bottom: calc(82px + env(safe-area-inset-bottom)); max-height: 55dvh; }
}
</style>
