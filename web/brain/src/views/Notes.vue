<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { folderNote, isFolderNote, ROOT_NOTE } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import Records from '../components/Records.vue'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { ago, formatDateTime } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send, text } from '../api.js'
import { SENSITIVITY, tintOf } from '../colors.js'
import { render, resolveRelative } from '../markdown.js'
import { go, route } from '../router.js'
import { refreshStatus } from '../state.js'

const tree = ref([])
const filter = ref('')
const hits = ref(null)
const note = ref(null)
const loading = ref(false)
const error = ref('')
const mode = ref('read') // read | edit | history
const draft = ref('')
const saving = ref(false)
const history = ref([])
const revision = reactive({ rev: '', text: '' })
const content = ref(null)

// A branch's files: its own `Brain/<branch>` folder in Store and the folders its note is given, listed
// live, with what each file is for (its note's `## Files`) and a lock to keep any of them away from every AI.
const files = ref(null)
const filesError = ref('')
const isIndex = computed(() => !!note.value && isFolderNote(note.value.path))
const branchOf = path => path.split('/').slice(0, -1).join('/')
const undescribed = computed(() => (files.value?.files || []).filter(f => !f.hidden && !f.purpose).length)
async function loadFiles() {
  files.value = null
  filesError.value = ''
  if (!isIndex.value) return
  try { files.value = await get(`/branch-files?branch=${encodeURIComponent(branchOf(note.value.path))}`) } catch (e) { filesError.value = e.message }
}
watch(() => note.value?.path + '|' + note.value?.version, loadFiles)
async function addFolder() {
  const folder = await prompt({
    title: t('Give this branch a folder', 'Dar una carpeta a esta rama'),
    message: t('A folder of your Store, e.g. UDC/Q3/EC. The AIs that see this branch will find its files.', 'Una carpeta de tu Store, p. ej. UDC/Q3/EC. Las IA que ven esta rama encontrarán sus archivos.'),
    value: '',
    confirm: t('Give', 'Dar'),
  })
  if (!folder) return
  try {
    await send('PUT', '/branch-folders', { branch: branchOf(note.value.path), folder, linked: true })
    await show(note.value.path)
  } catch (e) { toast(e.message, 'warning') }
}
async function removeFolder(folder) {
  if (!(await confirmDestructive(t(`Take ${folder} from this branch?`, `¿Quitar ${folder} de esta rama?`), t('The files stay in Store; the AIs stop finding them through this branch.', 'Los archivos siguen en Store; las IA dejan de encontrarlos por esta rama.'), t('Take back', 'Quitar')))) return
  try {
    await send('PUT', '/branch-folders', { branch: branchOf(note.value.path), folder, linked: false })
    await show(note.value.path)
  } catch (e) { toast(e.message, 'warning') }
}
async function toggleHidden(f) {
  try {
    await send('PUT', '/files/hidden', { path: f.path, hidden: !f.hidden })
    f.hidden = !f.hidden
    if (f.hidden) f.purpose = ''
    toast(f.hidden ? t('Hidden from every AI', 'Oculto para todas las IA') : t('Visible to the AIs of this branch', 'Visible para las IA de esta rama'))
  } catch (e) { toast(e.message, 'warning') }
}
async function editPurpose(f) {
  const value = await prompt({
    title: f.path.split('/').pop(),
    message: t('What it is and what it’s for, in one line.', 'Qué es y para qué sirve, en una línea.'),
    value: f.purpose || '',
    confirm: t('Save', 'Guardar'),
  })
  if (value == null) return
  try {
    await send('PUT', '/files/purpose', { path: f.path, purpose: value })
    f.purpose = value.trim()
  } catch (e) { toast(e.message, 'warning') }
}
const fileSize = n => (n == null ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`)

async function loadTree() {
  tree.value = (await get('/tree')).sort((a, b) => a.path.localeCompare(b.path))
}

let searchTimer = null
watch(filter, value => {
  clearTimeout(searchTimer)
  if (value.trim().length < 3) { hits.value = null; return }
  searchTimer = setTimeout(async () => {
    try { hits.value = await get(`/search?q=${encodeURIComponent(value)}&limit=12`) } catch { hits.value = null }
  }, 250)
})

async function show(path) {
  if (!path) { note.value = null; return }
  loading.value = true
  error.value = ''
  mode.value = 'read'
  try {
    const n = await get(`/note?path=${encodeURIComponent(path)}`)
    note.value = n
    if (n.path !== path) go('notes', { path: n.path }, true)
  } catch (e) {
    note.value = null
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function folderChain(path) {
  const parts = path.split('/')
  return parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join('/'))
}

const html = computed(() => (note.value ? render(note.value.body) : ''))
const sens = computed(() => SENSITIVITY[note.value?.meta?.sensitivity || 'normal'] || SENSITIVITY.normal)

// Links inside a note: [[wiki]] ones carry data-note; relative .md ones are notes too.
function onContentClick(e) {
  const a = e.target.closest('a')
  if (!a) return
  const ref_ = a.getAttribute('data-note')
  const href = a.getAttribute('href') || ''
  if (ref_) {
    e.preventDefault()
    go('notes', { path: decodeURIComponent(ref_) })
  } else if (/\.md(#.*)?$/.test(href) && !/^[a-z]+:/i.test(href)) {
    e.preventDefault()
    go('notes', { path: resolveRelative(note.value.path, href.split('#')[0]) })
  } else if (/^https?:/i.test(href)) {
    a.target = '_blank'
    a.rel = 'noopener noreferrer'
  }
}

function edit() {
  draft.value = note.value.text
  mode.value = 'edit'
}

async function save() {
  saving.value = true
  try {
    const r = await send('PUT', '/note', { path: note.value.path, content: draft.value, version: note.value.version })
    toast(r.status === 'unchanged' ? t('No changes', 'Sin cambios') : t('Saved', 'Guardada'))
    await show(note.value.path)
    loadTree()
    refreshStatus()
  } catch (e) {
    if (e.status === 409) toast(t('It changed meanwhile (an AI?). Reload it and edit again.', 'Ha cambiado mientras tanto (¿una IA?). Recárgala y edítala otra vez.'), 'warning')
    else toast(e.message, 'warning')
  } finally {
    saving.value = false
  }
}

async function newNote() {
  const folder = note.value ? note.value.path.split('/').slice(0, -1).join('/') : 'inbox'
  const path = await prompt({
    title: t('New note', 'Nueva nota'),
    message: t('Where it lives, ending in .md', 'Dónde vive, terminado en .md'),
    value: `${folder ? folder + '/' : ''}nueva-nota.md`,
    confirm: t('Create', 'Crear'),
  })
  if (!path) return
  const title = path.split('/').pop().replace(/\.md$/, '').replace(/-/g, ' ')
  try {
    await send('PUT', '/note', { path: path.endsWith('.md') ? path : `${path}.md`, content: `---\ntitle: ${title}\n---\n\n# ${title}\n\n` })
    await loadTree()
    go('notes', { path: path.endsWith('.md') ? path : `${path}.md` })
    await nextTick()
    edit()
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function remove() {
  if (!(await confirmDestructive(t('Delete this note?', '¿Eliminar esta nota?'), t('It stays in the history: you can bring it back from there.', 'Se queda en el historial: puedes recuperarla desde ahí.')))) return
  try {
    await send('DELETE', `/note?path=${encodeURIComponent(note.value.path)}&version=${note.value.version}`)
    toast(t('Deleted', 'Eliminada'))
    note.value = null
    go('notes')
    loadTree()
    refreshStatus()
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function showHistory() {
  mode.value = 'history'
  revision.rev = ''
  history.value = await get(`/history?path=${encodeURIComponent(note.value.path)}&limit=200`)
}

async function showRevision(rev) {
  revision.rev = rev
  revision.text = ''
  try { revision.text = await text(`/revision?rev=${rev}&path=${encodeURIComponent(note.value.path)}`) } catch { revision.text = t('(this version has no such note)', '(esta versión no tiene esta nota)') }
}

async function restore() {
  if (!(await confirmDestructive(t('Bring back this version?', '¿Recuperar esta versión?'), t('It becomes the current one; the newer ones stay in the history.', 'Pasa a ser la actual; las más nuevas se quedan en el historial.'), t('Restore', 'Recuperar')))) return
  try {
    await send('POST', '/revert', { path: note.value.path, rev: revision.rev })
    toast(t('Restored', 'Recuperada'))
    await show(note.value.path)
  } catch (e) {
    toast(e.message, 'warning')
  }
}

// ── Columns, like the Finder (2026-12-12: a long tree of toggles gets you lost) ──
// Opening a folder shows what it holds in a new column to its right; the note opens beside them.
// The columns follow the open note's path, so a link or a search lands with its folders open.
const colsEl = ref(null)
const byPath = computed(() => new Map(tree.value.map(n => [n.path, n])))
const BRANCH_ORDER = ['projects', 'udc', 'me', 'tasks', 'topics', 'journal', 'monitors', 'inbox', 'manual']
const folderTitle = f => {
  const n = byPath.value.get(folderNote(f))
  const seg = f.split('/').pop()
  return n && n.title && n.title.toLowerCase().replace(/[^a-z0-9]/g, '') !== 'tasks' ? n.title : seg.charAt(0).toUpperCase() + seg.slice(1).replace(/-/g, ' ')
}
// The folders open, from the root: the open note's folders (a folder's own note opens that folder).
const trail = computed(() => {
  const p = route.query.path || ''
  if (route.query.folder) return ['', ...folderChain(`${route.query.folder}/x`)]
  if (!p || p === ROOT_NOTE) return ['']
  return ['', ...folderChain(p)]
})
function children(folder) {
  const prefix = folder ? `${folder}/` : ''
  const folders = new Map()
  const notes = []
  for (const n of tree.value) {
    if (!n.path.startsWith(prefix) || n.path === folderNote(folder) || n.path === ROOT_NOTE) continue
    const rest = n.path.slice(prefix.length)
    const i = rest.indexOf('/')
    if (i < 0) notes.push(n)
    else {
      const f = prefix + rest.slice(0, i)
      folders.set(f, (folders.get(f) || 0) + 1)
    }
  }
  const dated = list => list.filter(x => /^\d{4}/.test(x)).length > list.length / 2
  const fl = [...folders].map(([path, count]) => ({ path, count, title: folderTitle(path), tint: tintOf(`${path}/x`) }))
  if (!folder) fl.sort((a, b) => (BRANCH_ORDER.indexOf(a.path) + 1 || 99) - (BRANCH_ORDER.indexOf(b.path) + 1 || 99))
  else if (dated(fl.map(f => f.path.split('/').pop()))) fl.sort((a, b) => b.path.localeCompare(a.path))
  else fl.sort((a, b) => a.title.localeCompare(b.title))
  if (dated(notes.map(n => n.path.split('/').pop()))) notes.sort((a, b) => b.path.localeCompare(a.path))
  else notes.sort((a, b) => a.title.localeCompare(b.title))
  return { folders: fl, notes }
}
const columns = computed(() => trail.value.map((folder, i) => ({ folder, ...children(folder), selected: trail.value[i + 1] || null })))
// On a phone a folder pushes its column (its own note is a row in it); on a wide screen it also
// shows its note beside the columns, like the Finder's preview.
const narrow = () => window.matchMedia('(max-width: 820px)').matches
function openFolder(f) {
  if (byPath.value.has(folderNote(f)) && !narrow()) go('notes', { path: folderNote(f) })
  else go('notes', { folder: f })
}
function upTo(i) {
  const f = trail.value[i]
  if (!f) go('notes')
  else openFolder(f)
}
watch(columns, async () => {
  await nextTick()
  const el = colsEl.value
  if (el) el.scrollTo({ left: el.scrollWidth, behavior: 'smooth' })
})
const crumbs = computed(() => trail.value.slice(1).map(f => ({ path: f, title: folderTitle(f) })))
const titleMatches = computed(() => {
  const q = filter.value.trim().toLowerCase()
  if (q.length < 2) return []
  return tree.value.filter(n => n.title.toLowerCase().includes(q) || n.path.toLowerCase().includes(q)).slice(0, 30)
})
const ago2 = d => (d ? ago(new Date(d).getTime()) : '')

watch(() => route.query.path, path => show(path))
watch(() => route.query.folder, f => { if (f) note.value = null })
onMounted(async () => {
  await loadTree().catch(e => { error.value = e.message })
  if (route.query.path) show(route.query.path)
})
</script>

<template>
  <div class="notes">
    <aside class="browser" :class="{ hide: note || route.query.path }" :style="{ '--w': `${Math.min(columns.length, 3) * 250 + 1}px` }">
      <div class="b-head">
        <h1 class="title-2">{{ t('Notes', 'Notas') }}</h1>
        <span class="footnote tertiary">{{ tree.length }}</span>
        <button type="button" class="icon-btn glass" :title="t('New note', 'Nueva nota')" @click="newNote"><Icon name="plus" :size="18" :weight="2.2" /></button>
      </div>
      <div class="filter">
        <Icon name="magnifyingglass" :size="15" :weight="2.2" class="tertiary" />
        <input v-model="filter" type="search" :placeholder="t('Search every note', 'Buscar en todas las notas')" />
      </div>

      <div v-if="filter.trim().length >= 2" class="results">
        <template v-if="titleMatches.length">
          <p class="r-label">{{ t('Titles', 'Títulos') }}</p>
          <button v-for="n in titleMatches" :key="n.path" type="button" class="item" :class="{ active: note?.path === n.path }" @click="go('notes', { path: n.path })">
            <i class="dot" :style="{ background: `var(--${tintOf(n.path)})` }" />
            <span class="i-text"><span class="i-title">{{ n.title }}</span><span class="i-path">{{ n.path }}</span></span>
          </button>
        </template>
        <template v-if="hits?.length">
          <p class="r-label">{{ t('In the text', 'En el texto') }}</p>
          <button v-for="h in hits" :key="h.path" type="button" class="item" :class="{ active: note?.path === h.path }" @click="go('notes', { path: h.path })">
            <i class="dot" :style="{ background: `var(--${tintOf(h.path)})` }" />
            <span class="i-text"><span class="i-title">{{ h.title }}</span>
              <span class="i-path" v-html="(h.snippet || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')" /></span>
          </button>
        </template>
        <p v-if="!titleMatches.length && !hits?.length" class="footnote tertiary r-label">{{ t('Nothing found', 'Nada encontrado') }}</p>
      </div>

      <div v-else ref="colsEl" class="cols">
        <div v-for="(c, i) in columns" :key="c.folder || 'root'" class="col">
          <button v-if="i > 0" type="button" class="col-back" @click="upTo(i - 1)">
            <Icon name="chevron-left" :size="14" :weight="2.6" />{{ i > 1 ? folderTitle(columns[i - 1].folder) : t('Notes', 'Notas') }}
          </button>
          <p v-if="i > 0" class="col-title">{{ folderTitle(c.folder) }}</p>
          <button v-if="i > 0 && byPath.has(folderNote(c.folder))" type="button" class="item about" @click="go('notes', { path: folderNote(c.folder) })">
            <Icon name="info" :size="16" :weight="2" class="tertiary" /><span class="i-title">{{ t('About this folder', 'Sobre esta carpeta') }}</span>
          </button>
          <button v-for="f in c.folders" :key="f.path" type="button" class="item folder" :class="{ active: c.selected === f.path, here: c.selected === f.path && i === columns.length - 2 }" @click="openFolder(f.path)">
            <span class="f-icon" :style="{ color: `var(--${f.tint})` }"><Icon name="folder" :size="17" :weight="2" /></span>
            <span class="i-title">{{ f.title }}</span>
            <span class="count">{{ f.count }}</span>
            <Icon name="chevron-right" :size="12" :weight="2.6" class="chev" />
          </button>
          <button v-for="n in c.notes" :key="n.path" type="button" class="item" :class="{ active: note?.path === n.path }" @click="go('notes', { path: n.path })">
            <span class="i-text">
              <span class="i-title">{{ n.title }}<Icon v-if="n.sensitivity === 'private' || n.sensitivity === 'secret'" name="lock" :size="11" :weight="2.4" class="lock-i" /></span>
              <span class="i-path">{{ n.task_state ? n.task_state : n.summary }}</span>
            </span>
          </button>
          <p v-if="!c.folders.length && !c.notes.length" class="footnote tertiary empty-col">{{ t('Empty', 'Vacía') }}</p>
        </div>
      </div>
    </aside>

    <section class="doc">
      <div v-if="loading" class="centre"><Spinner /></div>
      <p v-else-if="error" class="callout danger pad">{{ error }}</p>
      <div v-else-if="!note" class="centre tertiary">
        <div class="empty"><Icon name="pages" :size="38" /><p>{{ t('Open a folder on the left, or search', 'Abre una carpeta a la izquierda, o busca') }}</p></div>
      </div>
      <template v-else>
        <header class="doc-bar">
          <button type="button" class="icon-btn glass back" :aria-label="t('Back', 'Atrás')" @click="upTo(trail.length - 1)"><Icon name="chevron-left" :size="18" :weight="2.4" /></button>
          <nav class="crumbs">
            <button type="button" @click="go('notes')">{{ t('Notes', 'Notas') }}</button>
            <template v-for="c in crumbs" :key="c.path"><Icon name="chevron-right" :size="10" :weight="2.6" class="tertiary" /><button type="button" @click="openFolder(c.path)">{{ c.title }}</button></template>
          </nav>
          <div class="doc-actions">
            <template v-if="mode === 'read'">
              <button type="button" class="btn btn-glass small compact" :aria-label="t('History', 'Historial')" @click="showHistory"><Icon name="history" :size="16" /><span>{{ t('History', 'Historial') }}</span></button>
              <button type="button" class="btn btn-glass small compact" :aria-label="t('Edit', 'Editar')" @click="edit"><Icon name="pencil" :size="16" /><span>{{ t('Edit', 'Editar') }}</span></button>
              <button type="button" class="icon-btn glass" :title="t('Delete', 'Eliminar')" @click="remove"><Icon name="trash" :size="16" /></button>
            </template>
            <template v-else-if="mode === 'edit'">
              <button type="button" class="btn btn-glass small" @click="mode = 'read'">{{ t('Cancel', 'Cancelar') }}</button>
              <button type="button" class="btn btn-prominent small" :disabled="saving" @click="save">{{ t('Save', 'Guardar') }}</button>
            </template>
            <button v-else type="button" class="btn btn-glass small" @click="mode = 'read'">{{ t('Back to the note', 'Volver a la nota') }}</button>
          </div>
        </header>

        <article v-if="mode === 'read'" class="doc-body">
          <p class="meta">
            <span v-if="note.meta.updated" class="footnote secondary">{{ t('Updated', 'Actualizada') }} {{ ago2(note.meta.updated) }}<template v-if="note.meta.by"> · {{ note.meta.by }}</template></span>
            <span class="spacer" />
            <span v-if="note.meta.type" class="badge gray">{{ note.meta.type }}</span>
            <span v-if="sens.tint !== 'gray'" class="badge" :class="sens.tint">{{ t(...sens.label) }}</span>
          </p>
          <h1 v-if="!/^\s*#\s/.test(note.body || '')" class="doc-title">{{ note.title }}</h1>
          <div ref="content" class="markdown" @click="onContentClick" v-html="html" />
          <Records v-if="note.meta.records" :key="note.path" :path="note.path" />
          <section v-if="isIndex" class="files">
            <div class="files-head">
              <h2>{{ t('Files', 'Archivos') }}</h2>
              <button type="button" class="btn btn-glass small" @click="addFolder"><Icon name="plus" :size="14" :weight="2.4" />{{ t('Give a folder', 'Dar una carpeta') }}</button>
            </div>
            <p v-if="filesError" class="callout danger">{{ filesError }}</p>
            <p v-else-if="!files" class="tertiary"><Spinner :size="16" /></p>
            <p v-else-if="!files.folders.length" class="footnote secondary">{{ t('This branch has no Store folders yet. Give it one and the AIs that see the branch will find its files, live: what you upload later shows up too.', 'Esta rama aún no tiene carpetas de Store. Dale una y las IA que ven la rama encontrarán sus archivos en vivo: lo que subas después también aparece.') }}</p>
            <template v-else>
              <div class="folders">
                <span v-for="f in files.folders" :key="f.folder" class="chip folder-chip"><Icon name="folder" :size="13" />{{ f.folder }}
                  <button type="button" :title="t('Take back', 'Quitar')" @click="removeFolder(f.folder)"><Icon name="xmark" :size="11" :weight="2.6" /></button></span>
              </div>
              <p class="footnote secondary">{{ t(`${files.files.length} files · ${undescribed} not described yet (an AI fills them in as it reads them) · the lock hides one from every AI`, `${files.files.length} archivos · ${undescribed} sin describir (una IA los completa al leerlos) · el candado oculta uno a todas las IA`) }}</p>
              <ul class="file-list">
                <li v-for="f in files.files" :key="f.path" :class="{ hidden: f.hidden }">
                  <Icon name="pages" :size="16" class="tertiary" />
                  <div class="file-main">
                    <span class="file-name" :title="f.path">{{ f.path.slice(f.folder.length + 1) || f.name }}</span>
                    <button type="button" class="file-purpose" :disabled="f.hidden" @click="editPurpose(f)">{{ f.hidden ? t('Hidden from the AIs', 'Oculto para las IA') : (f.purpose || t('Add what it is for…', 'Añadir para qué sirve…')) }}</button>
                  </div>
                  <span class="footnote tertiary">{{ fileSize(f.size) }}</span>
                  <button type="button" class="icon-btn lock" :class="{ on: f.hidden }" :title="f.hidden ? t('Show to the AIs', 'Mostrar a las IA') : t('Hide from every AI', 'Ocultar a todas las IA')" @click="toggleHidden(f)">
                    <Icon :name="f.hidden ? 'lock' : 'lock-open'" :size="15" :weight="2.2" />
                  </button>
                </li>
              </ul>
            </template>
          </section>
          <footer v-if="note.links?.length || note.backlinks?.length" class="links">
            <div v-if="note.links?.length"><p class="footnote tertiary">{{ t('Links to', 'Enlaza con') }}</p>
              <button v-for="l in note.links" :key="l.path" type="button" class="chip" @click="go('notes', { path: l.path })">{{ l.title }}</button></div>
            <div v-if="note.backlinks?.length"><p class="footnote tertiary">{{ t('Linked from', 'Enlazada desde') }}</p>
              <button v-for="l in note.backlinks" :key="l.path" type="button" class="chip" @click="go('notes', { path: l.path })">{{ l.title }}</button></div>
          </footer>
        </article>

        <div v-else-if="mode === 'edit'" class="editor">
          <textarea v-model="draft" spellcheck="true" @keydown.meta.s.prevent="save" @keydown.ctrl.s.prevent="save" />
          <p class="footnote tertiary">{{ t('Markdown with an optional header. The brain keeps id, dates and author itself. ⌘S saves.', 'Markdown con cabecera opcional. El cerebro guarda id, fechas y autor por sí mismo. ⌘S guarda.') }}</p>
        </div>

        <div v-else class="history">
          <ol class="revs">
            <li v-for="h in history" :key="h.rev">
              <button type="button" :class="{ active: revision.rev === h.rev }" @click="showRevision(h.rev)">
                <span class="rev-msg">{{ h.message }}</span>
                <span class="rev-meta">{{ h.author.split(' <')[0] }} · <span :title="formatDateTime(h.time * 1000)">{{ ago(h.time * 1000) }}</span></span>
              </button>
            </li>
          </ol>
          <div class="rev-view">
            <template v-if="revision.rev">
              <div class="rev-bar"><span class="mono footnote tertiary">{{ revision.rev.slice(0, 10) }}</span>
                <button type="button" class="btn btn-bordered small" @click="restore">{{ t('Restore this version', 'Recuperar esta versión') }}</button></div>
              <pre>{{ revision.text }}</pre>
            </template>
            <p v-else class="tertiary">{{ t(`${history.length} versions. Pick one to see it.`, `${history.length} versiones. Elige una para verla.`) }}</p>
          </div>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.notes { display: flex; height: 100%; min-height: 100dvh; }
.browser { flex: 0 0 auto; width: var(--w); min-width: 280px; max-width: min(62%, 100% - 420px); display: flex; flex-direction: column; border-right: 0.5px solid var(--separator); overflow: hidden; background: color-mix(in srgb, var(--bg-elevated) 45%, var(--bg)); }
.browser:not(.hide) ~ .doc { flex: 1; }
.b-head { display: flex; align-items: center; gap: 8px; padding: 22px 16px 10px 20px; }
.b-head h1 { flex: none; }
.b-head .icon-btn { margin-left: auto; width: 34px; height: 34px; }
.filter { display: flex; align-items: center; gap: 7px; height: 36px; margin: 0 14px 10px; padding: 0 11px; border-radius: 10px; background: var(--fill-3); }
.filter input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 14px; color: var(--label); outline: none; }
.cols { flex: 1; display: flex; overflow-x: auto; overflow-y: hidden; scroll-snap-type: x proximity; border-top: 0.5px solid var(--separator); }
.col { width: 250px; flex-shrink: 0; overflow-y: auto; padding: 8px 6px 30px; border-right: 0.5px solid var(--separator); scroll-snap-align: end; }
.col:last-child { border-right: 0; }
.col-back { display: none; align-items: center; gap: 4px; padding: 6px 8px; font-size: 15px; color: var(--accent); }
.item.about { display: none; }
.col-title { display: none; padding: 2px 10px 8px; font-size: 22px; font-weight: 700; }
.results { flex: 1; overflow-y: auto; padding: 4px 8px 30px; border-top: 0.5px solid var(--separator); }
.r-label { padding: 10px 10px 4px; font-size: 12px; font-weight: 600; color: var(--label-3); }
.item { display: flex; align-items: center; gap: 9px; width: 100%; min-height: 34px; padding: 6px 10px; border-radius: 9px; text-align: left; color: var(--label); cursor: default; }
.item:hover { background: var(--fill-4); }
.item.active { background: color-mix(in srgb, var(--accent) 16%, transparent); }
.item.folder.active { background: var(--fill-3); }
.item.folder.here, .item.active:not(.folder) { background: var(--accent); color: #fff; }
.item.folder.here .count, .item.folder.here .chev, .item.folder.here .f-icon, .item.active:not(.folder) .i-path { color: rgba(255, 255, 255, 0.8) !important; }
.f-icon { display: grid; flex-shrink: 0; }
.i-text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.i-title { flex: 1; min-width: 0; font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.item.folder .i-title { font-weight: 600; }
.i-path { font-size: 12px; color: var(--label-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lock-i { margin-left: 5px; color: var(--orange); vertical-align: -1px; }
.count { font-size: 12px; color: var(--label-3); font-variant-numeric: tabular-nums; }
.chev { color: var(--label-3); flex-shrink: 0; }
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.empty-col { padding: 12px; }
.crumbs { flex: 1; min-width: 0; display: flex; align-items: center; gap: 4px; overflow: hidden; white-space: nowrap; }
.crumbs button { font-size: 13.5px; color: var(--label-2); padding: 3px 6px; border-radius: 6px; }
.crumbs button:hover { background: var(--fill-3); color: var(--label); }
.crumbs button:last-child { color: var(--label); font-weight: 600; }
.spacer { flex: 1; }
.doc-title { font-size: 30px; line-height: 36px; font-weight: 700; margin: 0 0 14px; }
.doc { flex: 1; min-width: 420px; display: flex; flex-direction: column; overflow: auto; }
.centre { flex: 1; display: grid; place-items: center; }
.empty { display: flex; flex-direction: column; align-items: center; gap: 10px; }
.pad { margin: 24px; }
.doc-bar { position: sticky; top: 0; z-index: 3; display: flex; align-items: center; gap: 10px; padding: 12px 20px; background: color-mix(in srgb, var(--bg) 80%, transparent); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); border-bottom: 0.5px solid var(--separator); }
.back { display: none; width: 34px; height: 34px; }
.doc-actions { display: flex; gap: 8px; align-items: center; }
.btn.small { height: 32px; padding: 0 13px; font-size: 14px; gap: 6px; }
.doc-body { max-width: 760px; width: 100%; margin: 0 auto; padding: 22px 28px 60px; }
.meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }
.links { margin-top: 36px; padding-top: 16px; border-top: 0.5px solid var(--separator); display: flex; flex-direction: column; gap: 12px; }
.links p { margin-bottom: 6px; }
.chip { display: inline-flex; margin: 0 6px 6px 0; padding: 4px 11px; border-radius: 999px; background: var(--fill-3); font-size: 13px; color: var(--label); }
.chip:hover { background: var(--fill-2); }
.editor { flex: 1; display: flex; flex-direction: column; gap: 8px; padding: 16px 20px 24px; }
.editor textarea { flex: 1; min-height: 60vh; padding: 16px 18px; border: 0; border-radius: 16px; background: var(--cell); font: 14px/1.55 ui-monospace, "SF Mono", Menlo, monospace; color: var(--label); resize: none; outline: none; box-shadow: 0 0 0 0.5px var(--separator); }
.history { flex: 1; display: grid; grid-template-columns: minmax(220px, 320px) 1fr; min-height: 0; }
.revs { list-style: none; margin: 0; padding: 10px; overflow-y: auto; border-right: 0.5px solid var(--separator); }
.revs button { display: flex; flex-direction: column; gap: 2px; width: 100%; padding: 8px 10px; border-radius: 9px; text-align: left; color: var(--label); }
.revs button:hover { background: var(--fill-4); }
.revs button.active { background: color-mix(in srgb, var(--accent) 18%, transparent); }
.rev-msg { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; }
.rev-meta { font-size: 11.5px; color: var(--label-2); }
.rev-view { padding: 16px 20px; overflow: auto; }
.rev-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.rev-view pre { white-space: pre-wrap; font: 13px/1.5 ui-monospace, "SF Mono", Menlo, monospace; color: var(--label); }

.files { margin-top: 30px; padding-top: 16px; border-top: 0.5px solid var(--separator); display: flex; flex-direction: column; gap: 10px; }
.files-head { display: flex; align-items: center; justify-content: space-between; }
.files-head h2 { font-size: 21px; font-weight: 700; }
.folders { display: flex; flex-wrap: wrap; gap: 6px; }
.folder-chip { gap: 6px; align-items: center; margin: 0; font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 12.5px; }
.folder-chip button { display: grid; place-items: center; width: 18px; height: 18px; border-radius: 50%; color: var(--label-2); }
.folder-chip button:hover { background: var(--fill-2); }
.file-list { list-style: none; margin: 0; padding: 0; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.file-list li { display: flex; align-items: center; gap: 10px; padding: 9px 12px; }
.file-list li + li { border-top: 0.5px solid var(--separator); }
.file-list li.hidden .file-name { color: var(--label-3); text-decoration: line-through; }
.file-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.file-name { font-size: 14px; font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.file-purpose { text-align: left; font-size: 12.5px; color: var(--label-2); overflow-wrap: anywhere; }
.file-purpose:not(:disabled):hover { color: var(--accent); }
.lock { width: 30px; height: 30px; color: var(--label-3); }
.lock.on { color: var(--orange); }
.markdown { font-size: 16px; line-height: 1.55; color: var(--label); overflow-wrap: anywhere; }
.markdown :deep(h1) { font-size: 28px; line-height: 34px; font-weight: 700; margin: 6px 0 14px; }
.markdown :deep(h2) { font-size: 21px; font-weight: 700; margin: 28px 0 10px; }
.markdown :deep(h3) { font-size: 17px; font-weight: 600; margin: 22px 0 8px; }
.markdown :deep(p), .markdown :deep(ul), .markdown :deep(ol) { margin: 0 0 12px; }
.markdown :deep(ul), .markdown :deep(ol) { padding-left: 22px; }
.markdown :deep(li) { margin: 3px 0; }
.markdown :deep(a) { color: var(--accent); text-decoration: none; }
.markdown :deep(a:hover) { text-decoration: underline; }
.markdown :deep(code) { font: 13.5px ui-monospace, "SF Mono", Menlo, monospace; background: var(--fill-3); padding: 1px 5px; border-radius: 5px; }
.markdown :deep(pre) { background: var(--cell); border-radius: 12px; padding: 12px 14px; overflow-x: auto; margin: 0 0 14px; box-shadow: 0 0 0 0.5px var(--separator); }
.markdown :deep(pre code) { background: none; padding: 0; }
.markdown :deep(table) { border-collapse: collapse; margin: 0 0 14px; font-size: 14px; display: block; overflow-x: auto; }
.markdown :deep(th), .markdown :deep(td) { border-bottom: 0.5px solid var(--separator); padding: 6px 10px; text-align: left; vertical-align: top; }
.markdown :deep(th) { font-weight: 600; color: var(--label-2); }
.markdown :deep(blockquote) { margin: 0 0 12px; padding: 2px 14px; border-left: 3px solid var(--fill); color: var(--label-2); }
.markdown :deep(hr) { border: 0; border-top: 0.5px solid var(--separator); margin: 22px 0; }

@media (max-width: 820px) {
  .browser { width: 100%; max-width: none; border-right: 0; background: none; }
  .b-head { padding: calc(20px + env(safe-area-inset-top)) 20px 12px; }
  .b-head h1 { font-size: 34px; line-height: 41px; }
  .b-head .icon-btn { width: 40px; height: 40px; }
  .filter { height: 40px; margin: 0 16px 12px; border-radius: 12px; }
  .cols, .results { border-top: 0; }
  .item { min-height: 50px; gap: 12px; padding: 7px 12px; border-radius: 12px; }
  .i-title { flex: none; max-width: 100%; font-size: 17px; line-height: 22px; font-weight: 400; }
  /* The lock stays in sight when the title doesn't fit. */
  .i-title:has(.lock-i) { position: relative; align-self: flex-start; padding-right: 18px; }
  .lock-i { position: absolute; right: 0; top: 5px; }
  .item.folder .i-title, .item.about .i-title { flex: 1; font-weight: 500; }
  .i-path { font-size: 14px; line-height: 18px; }
  .count { font-size: 15px; }
  .item + .item { box-shadow: 0 -0.5px 0 var(--separator); border-radius: 0; }
  .browser.hide { display: none; }
  .doc { display: none; min-width: 0; }
  .browser.hide + .doc { display: flex; }
  .back { display: grid; }
  .cols { overflow: hidden; }
  .col { width: 100%; display: none; border-right: 0; padding: 4px 8px calc(100px + env(safe-area-inset-bottom)); }
  .results { padding-bottom: calc(100px + env(safe-area-inset-bottom)); }
  .col:last-child { display: block; }
  .col-back, .col-title, .item.about { display: flex; }
  .col-back { min-height: 44px; font-size: 17px; }
  .doc-bar { padding: calc(10px + env(safe-area-inset-top)) 16px 10px; }
  .doc-bar .icon-btn { width: 40px; height: 40px; }
  .crumbs button:first-child, .crumbs button:not(:last-child), .crumbs :deep(.icon) { display: none; }
  .crumbs button:last-child { overflow: hidden; text-overflow: ellipsis; font-size: 16px; }
  .btn.compact { width: 40px; height: 40px; min-height: 0; padding: 0; }
  .btn.compact span { display: none; }
  .doc-body { padding: 18px 20px calc(110px + env(safe-area-inset-bottom)); }
  .editor { padding-bottom: calc(100px + env(safe-area-inset-bottom)); }
  .history { padding-bottom: calc(100px + env(safe-area-inset-bottom)); grid-template-rows: auto 1fr; }
  .lock { width: 40px; height: 40px; }
  .history { grid-template-columns: 1fr; }
  .revs { border-right: 0; border-bottom: 0.5px solid var(--separator); max-height: 40vh; }
}
</style>
