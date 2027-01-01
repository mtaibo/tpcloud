<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { BRANCH_NAMES, folderNote, isFolderNote, ROOT_NOTE } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import Records from '../components/Records.vue'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { ago, daysAgo, formatDateTime } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send, text } from '../api.js'
import { SENSITIVITY } from '../colors.js'
import { render, resolveRelative } from '../markdown.js'
import { plain } from '../plain.js'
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

// ── Finding a note ──
// With nothing open, a front page: search, the branches, what changed lately and what nobody has
// sorted yet. Inside, one list (the open folder, with the way back above it) and the note beside it.
const byPath = computed(() => new Map(tree.value.map(n => [n.path, n])))
const BRANCH_ORDER = ['projects', 'udc', 'me', 'tasks', 'topics', 'journal', 'monitors', 'inbox', 'manual']
const folderTitle = f => {
  if (BRANCH_NAMES[f]) return t(...BRANCH_NAMES[f])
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
  const fl = [...folders].map(([path, count]) => ({ path, count, title: folderTitle(path) }))
  if (!folder) fl.sort((a, b) => (BRANCH_ORDER.indexOf(a.path) + 1 || 99) - (BRANCH_ORDER.indexOf(b.path) + 1 || 99))
  else if (dated(fl.map(f => f.path.split('/').pop()))) fl.sort((a, b) => b.path.localeCompare(a.path))
  else fl.sort((a, b) => a.title.localeCompare(b.title))
  if (dated(notes.map(n => n.path.split('/').pop()))) notes.sort((a, b) => b.path.localeCompare(a.path))
  else notes.sort((a, b) => a.title.localeCompare(b.title))
  return { folders: fl, notes }
}
const list = computed(() => ({ folder: trail.value.at(-1), ...children(trail.value.at(-1)) }))
const front = computed(() => !route.query.path && !route.query.folder && filter.value.trim().length < 2)
// Typing takes you from the front page to the results: the other search box keeps the cursor.
const finder = ref(null)
watch(front, async on => {
  if (on || !filter.value) return
  await nextTick()
  finder.value?.focus()
})
// Tasks, what's watched and what's jotted down have their own places.
const ELSEWHERE = ['tasks', 'monitors', 'inbox']
const branches = computed(() => children('').folders.filter(f => !ELSEWHERE.includes(f.path)))
const about = f => plain(byPath.value.get(folderNote(f))?.summary)

const QUIET = ['tasks', 'journal', 'inbox', 'monitors', 'manual']
const recent = computed(() => tree.value
  .filter(n => n.updated && n.path !== ROOT_NOTE && !QUIET.includes(n.path.split('/')[0]) && n.status !== 'superseded')
  .sort((a, b) => b.updated.localeCompare(a.updated)).slice(0, 8))
// Jotted down somewhere and not in its place yet. The ones already dealt with only need clearing.
const jotted = computed(() => tree.value.filter(n => n.path.startsWith('inbox/') && !isFolderNote(n.path)))
const unsorted = computed(() => jotted.value.filter(n => n.status !== 'superseded'))
const sorted = computed(() => jotted.value.filter(n => n.status === 'superseded'))
async function drop(notes) {
  const ok = await confirmDestructive(notes.length === 1 ? t(`Delete “${notes[0].title}”?`, `¿Borrar «${notes[0].title}»?`) : t(`Delete ${notes.length} notes?`, `¿Borrar ${notes.length} notas?`), t('They stay in the history.', 'Siguen en el historial.'), t('Delete', 'Borrar'))
  if (!ok) return
  try {
    for (const n of notes) {
      const { version } = await get(`/note?path=${encodeURIComponent(n.path)}`)
      await send('DELETE', `/note?path=${encodeURIComponent(n.path)}&version=${version}`)
    }
    toast(t('Deleted', 'Borradas'))
  } catch (e) { toast(e.message, 'warning') }
  loadTree()
}
// On a phone a folder shows its list (its own note is a row in it); on a wide screen, its note too,
// beside the list.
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
  <div class="notes" :class="{ front }">
    <div v-if="front" class="home">
      <header class="page-header">
        <h1>{{ t('Notes', 'Notas') }}</h1>
        <button type="button" class="btn btn-prominent" @click="newNote"><Icon name="plus" :size="19" />{{ t('New note', 'Nueva nota') }}</button>
      </header>
      <label class="find big"><Icon name="magnifyingglass" :size="20" /><input v-model="filter" type="search" :placeholder="t('What are you looking for?', '¿Qué buscas?')" :aria-label="t('Search every note', 'Buscar en todas las notas')" /></label>

      <div class="branches">
        <button v-for="b in branches" :key="b.path" type="button" @click="openFolder(b.path)"><b>{{ b.title }}</b><span>{{ about(b.path) }}</span><small>{{ b.count === 1 ? t('1 note', '1 nota') : t(`${b.count} notes`, `${b.count} notas`) }}</small></button>
      </div>

      <div class="two">
        <section>
          <h2>{{ t('Changed lately', 'Lo último que ha cambiado') }}</h2>
          <button v-for="n in recent" :key="n.path" type="button" class="line" @click="go('notes', { path: n.path })"><span>{{ n.title }}<small>{{ plain(n.summary) }}</small></span><time>{{ daysAgo(n.updated) }}</time></button>
        </section>
        <section v-if="jotted.length">
          <h2>{{ t('Not in its place yet', 'Sin ordenar') }}</h2>
          <p class="hint">{{ t('Jotted down in a hurry. An AI sorts them when it can; you can also read and delete them.', 'Apuntado deprisa. Una IA lo va ordenando; tú también puedes leerlo y borrarlo.') }}</p>
          <div v-for="n in unsorted" :key="n.path" class="jot"><button type="button" class="line" @click="go('notes', { path: n.path })"><span>{{ n.title }}<small>{{ plain(n.summary) }}</small></span></button><button type="button" class="round" :aria-label="t(`Delete ${n.title}`, `Borrar ${n.title}`)" @click="drop([n])"><Icon name="trash" :size="17" /></button></div>
          <button v-if="sorted.length" type="button" class="btn btn-bordered clear" @click="drop(sorted)">{{ sorted.length === 1 ? t('Delete the one already sorted', 'Borrar la que ya está ordenada') : t(`Delete the ${sorted.length} already sorted`, `Borrar las ${sorted.length} ya ordenadas`) }}</button>
        </section>
      </div>
    </div>

    <aside v-else class="browser" :class="{ hide: note || route.query.path }">
      <label class="find"><Icon name="magnifyingglass" :size="17" /><input ref="finder" v-model="filter" type="search" :placeholder="t('Search every note', 'Buscar en todas las notas')" :aria-label="t('Search every note', 'Buscar en todas las notas')" /></label>

      <div v-if="filter.trim().length >= 2" class="list">
        <button v-for="n in titleMatches" :key="n.path" type="button" class="item" :class="{ active: note?.path === n.path }" @click="go('notes', { path: n.path })"><span>{{ n.title }}<small>{{ n.path.split('/').slice(0, -1).map((_, i, all) => folderTitle(all.slice(0, i + 1).join('/'))).join(', ') }}</small></span></button>
        <template v-if="hits?.length">
          <p class="label">{{ t('In the text', 'En el texto') }}</p>
          <button v-for="h in hits" :key="h.path" type="button" class="item" :class="{ active: note?.path === h.path }" @click="go('notes', { path: h.path })"><span>{{ h.title }}<small v-html="(h.snippet || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')" /></span></button>
        </template>
        <p v-if="!titleMatches.length && !hits?.length" class="label">{{ t('Nothing found', 'No hay nada') }}</p>
      </div>

      <div v-else :key="list.folder" class="list">
        <button type="button" class="up" @click="trail.length > 1 ? upTo(trail.length - 2) : go('notes')"><Icon name="chevron-left" :size="17" />{{ trail.length > 2 ? folderTitle(trail.at(-2)) : t('Notes', 'Notas') }}</button>
        <h2>{{ list.folder ? folderTitle(list.folder) : t('Notes', 'Notas') }}</h2>
        <button v-if="list.folder && byPath.has(folderNote(list.folder))" type="button" class="item" :class="{ active: note?.path === folderNote(list.folder) }" @click="go('notes', { path: folderNote(list.folder) })"><Icon name="info" :size="19" /><span>{{ t('In short', 'En resumen') }}</span></button>
        <button v-for="f in list.folders" :key="f.path" type="button" class="item" @click="openFolder(f.path)"><Icon name="folder" :size="19" /><span>{{ f.title }}</span><small>{{ f.count }}</small></button>
        <button v-for="n in list.notes" :key="n.path" type="button" class="item" :class="{ active: note?.path === n.path }" @click="go('notes', { path: n.path })"><Icon :name="n.sensitivity === 'private' || n.sensitivity === 'secret' ? 'lock' : 'pages'" :size="19" /><span>{{ n.title }}</span></button>
        <p v-if="!list.folders.length && !list.notes.length" class="label">{{ t('Empty', 'Vacía') }}</p>
      </div>
    </aside>

    <section v-if="!front" class="doc">
      <div v-if="loading" class="centre"><Spinner /></div>
      <p v-else-if="error" class="callout danger pad">{{ error }}</p>
      <div v-else-if="!note" class="centre tertiary">
        <div class="empty"><Icon name="pages" :size="38" /><p>{{ t('Open a folder on the left, or search', 'Abre una carpeta a la izquierda, o busca') }}</p></div>
      </div>
      <template v-else>
        <header class="doc-bar">
          <button type="button" class="round back" :aria-label="t('Back', 'Atrás')" @click="upTo(trail.length - 1)"><Icon name="chevron-left" :size="21" /></button>
          <nav class="crumbs">
            <button type="button" @click="go('notes')">{{ t('Notes', 'Notas') }}</button>
            <template v-for="c in crumbs" :key="c.path"><Icon name="chevron-right" :size="14" class="tertiary" /><button type="button" @click="openFolder(c.path)">{{ c.title }}</button></template>
          </nav>
          <div class="doc-actions">
            <template v-if="mode === 'read'">
              <button type="button" class="btn btn-bordered small compact" :aria-label="t('History', 'Historial')" @click="showHistory"><Icon name="history" :size="16" /><span>{{ t('History', 'Historial') }}</span></button>
              <button type="button" class="btn btn-bordered small compact" :aria-label="t('Edit', 'Editar')" @click="edit"><Icon name="pencil" :size="16" /><span>{{ t('Edit', 'Editar') }}</span></button>
              <button type="button" class="round" :aria-label="t('Delete', 'Eliminar')" :title="t('Delete', 'Eliminar')" @click="remove"><Icon name="trash" :size="18" /></button>
            </template>
            <template v-else-if="mode === 'edit'">
              <button type="button" class="btn btn-bordered small" @click="mode = 'read'">{{ t('Cancel', 'Cancelar') }}</button>
              <button type="button" class="btn btn-prominent small" :disabled="saving" @click="save">{{ t('Save', 'Guardar') }}</button>
            </template>
            <button v-else type="button" class="btn btn-bordered small" @click="mode = 'read'">{{ t('Back to the note', 'Volver a la nota') }}</button>
          </div>
        </header>

        <article v-if="mode === 'read'" class="doc-body">
          <p class="meta">
            <span v-if="note.meta.updated" class="footnote secondary">{{ t('Updated', 'Actualizada') }} {{ ago2(note.meta.updated) }}<template v-if="note.meta.by"> · {{ note.meta.by }}</template></span>
            <span class="spacer" />
            <span v-if="sens.tint !== 'gray'" class="badge" :class="sens.tint">{{ t(...sens.label) }}</span>
          </p>
          <h1 v-if="!/^\s*#\s/.test(note.body || '')" class="doc-title">{{ note.title }}</h1>
          <div ref="content" class="markdown" @click="onContentClick" v-html="html" />
          <Records v-if="note.meta.records" :key="note.path" :path="note.path" />
          <section v-if="isIndex" class="files">
            <div class="files-head">
              <h2>{{ t('Files', 'Archivos') }}</h2>
              <button type="button" class="btn btn-bordered small" @click="addFolder"><Icon name="plus" :size="14" :weight="2.4" />{{ t('Give a folder', 'Dar una carpeta') }}</button>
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
                  <button type="button" class="round lock" :class="{ on: f.hidden }" :title="f.hidden ? t('Show to the AIs', 'Mostrar a las IA') : t('Hide from every AI', 'Ocultar a todas las IA')" @click="toggleHidden(f)">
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
.screen.notes { display: flex; overflow: hidden; }
.round { width: 38px; height: 38px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.find { display: flex; align-items: center; gap: 10px; flex-shrink: 0; height: 42px; margin: 14px 14px 8px; padding: 0 15px; border-radius: 999px; color: var(--label-2); background: var(--fill-3); }
.find:focus-within { box-shadow: 0 0 0 2px var(--accent); }
.find input { flex: 1; min-width: 0; padding: 0; border: 0; outline: none; background: none; font-size: 15px; color: var(--label); }
.find input::placeholder { color: var(--label-3); }

/* ---- The front page ---- */
.home { flex: 1; overflow-y: auto; padding: 24px 28px calc(28px + var(--under-nav)); }
.home .btn { gap: 8px; min-height: 42px; padding: 0 18px 0 14px; font-size: 15px; }
.find.big { height: 54px; margin: 0 0 22px; padding: 0 20px; gap: 14px; }
.find.big input { font-size: 17px; }
.branches { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr)); gap: 10px; }
.branches button { display: flex; flex-direction: column; min-height: 128px; padding: 16px 18px; border-radius: 18px; text-align: left; background: var(--fill-4); }
.branches button:hover { background: var(--fill-3); }
.branches b { font-size: 19px; font-weight: 600; letter-spacing: -0.015em; }
.branches span { margin: 3px 0 10px; font-size: 15px; line-height: 1.35; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.branches small { margin-top: auto; font-size: 14px; color: var(--label-3); }
.two { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 360px), 1fr)); gap: 30px 40px; margin-top: 34px; }
.home h2 { margin-bottom: 6px; font-size: 20px; font-weight: 600; letter-spacing: -0.015em; }
.hint { margin-bottom: 6px; font-size: 15px; color: var(--label-2); }
.line { display: flex; align-items: center; gap: 16px; width: calc(100% + 24px); margin: 0 -12px; padding: 10px 12px; border-radius: 12px; text-align: left; }
.line:hover { background: var(--fill-4); }
.line span { flex: 1; min-width: 0; }
.line small { display: block; font-size: 14px; color: var(--label-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.line time { flex-shrink: 0; font-size: 14px; color: var(--label-3); }
.jot { display: flex; align-items: center; gap: 14px; }
.home .clear { margin-top: 8px; padding: 0 18px; }

/* ---- The open folder ---- */
.browser { width: 290px; flex-shrink: 0; display: flex; flex-direction: column; border-right: 1px solid var(--separator); }
.list { flex: 1; overflow-y: auto; padding: 0 10px 20px; }
.up { display: flex; align-items: center; gap: 6px; height: 36px; padding: 0 12px 0 6px; border-radius: 999px; font-size: 15px; color: var(--label-2); }
.up:hover { background: var(--fill-3); color: var(--label); }
.list h2 { padding: 2px 10px 10px; font-size: 22px; line-height: 1.2; font-weight: 600; letter-spacing: -0.02em; }
.label { padding: 14px 10px 4px; font-size: 14px; font-weight: 500; color: var(--label-3); }
.item { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 40px; padding: 8px 10px; border-radius: 12px; font-size: 15px; line-height: 1.3; text-align: left; }
.item:hover { background: var(--fill-4); }
.item.active { background: var(--fill-3); font-weight: 600; }
.item .icon { flex-shrink: 0; color: var(--label-3); }
.item.active .icon { color: var(--accent); }
.item > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.item small { font-size: 14px; font-weight: 400; color: var(--label-3); }
.item span small { display: block; color: var(--label-2); }

/* ---- The note ---- */
.doc { margin: 1px 1px 0 0; flex: 1; min-width: 0; display: flex; flex-direction: column; overflow: auto; }
.centre { flex: 1; display: grid; place-items: center; }
.empty { display: flex; flex-direction: column; align-items: center; gap: 10px; }
.pad { margin: 24px; }
.doc-bar { position: sticky; top: 0; z-index: 3; display: flex; align-items: center; gap: 10px; min-height: 66px; padding: 12px 20px 12px 26px; background: light-dark(#fff, #222225); }
:root.see-through .doc-bar { background: rgba(52, 50, 58, 0.62); -webkit-backdrop-filter: blur(24px); backdrop-filter: blur(24px); }
.back { display: none; }
.crumbs { flex: 1; min-width: 0; display: flex; align-items: center; gap: 2px; overflow: hidden; white-space: nowrap; }
.crumbs button { padding: 4px 7px; border-radius: 8px; font-size: 15px; color: var(--label-2); overflow: hidden; text-overflow: ellipsis; }
.crumbs button:hover { background: var(--fill-3); color: var(--label); }
.crumbs .icon { flex-shrink: 0; }
.doc-actions { display: flex; gap: 6px; align-items: center; }
.btn.small { min-height: 38px; padding: 0 16px; gap: 8px; font-size: 15px; }
.doc-body { width: 100%; max-width: 820px; padding: 10px 32px calc(60px + var(--under-nav)); }
.doc-title { margin: 0 0 14px; font-size: 32px; line-height: 1.12; letter-spacing: -0.025em; font-weight: 600; }
.meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }
.spacer { flex: 1; }
.links { display: flex; flex-direction: column; gap: 14px; margin-top: 36px; padding-top: 18px; border-top: 1px solid var(--separator); }
.links p { margin-bottom: 8px; }
.chip { display: inline-flex; margin: 0 6px 6px 0; padding: 6px 13px; border-radius: 999px; background: var(--fill-3); font-size: 15px; }
.chip:hover { background: var(--fill-2); }
.editor { flex: 1; display: flex; flex-direction: column; gap: 8px; padding: 4px 26px calc(24px + var(--under-nav)); }
.editor textarea { flex: 1; min-height: 50vh; padding: 18px 20px; border: 0; border-radius: 18px; background: var(--fill-4); font: 15px/1.6 var(--font-mono); resize: none; outline: none; }
.history { flex: 1; display: grid; grid-template-columns: minmax(220px, 320px) 1fr; min-height: 0; padding-bottom: var(--under-nav); }
.revs { list-style: none; margin: 0; padding: 4px 10px 10px 16px; overflow-y: auto; }
.revs button { display: flex; flex-direction: column; gap: 2px; width: 100%; padding: 10px; border-radius: 12px; text-align: left; }
.revs button:hover { background: var(--fill-4); }
.revs button.active { background: var(--fill-3); }
.rev-msg { font-size: 15px; font-weight: 500; overflow-wrap: anywhere; }
.rev-meta { font-size: 14px; color: var(--label-2); }
.rev-view { padding: 10px 24px; overflow: auto; }
.rev-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.rev-view pre { white-space: pre-wrap; overflow-wrap: anywhere; font: 14px/1.6 var(--font-mono); }

.files { display: flex; flex-direction: column; gap: 10px; margin-top: 34px; padding-top: 20px; border-top: 1px solid var(--separator); }
.files-head { display: flex; align-items: center; justify-content: space-between; }
.files-head h2 { font-size: 22px; font-weight: 600; letter-spacing: -0.015em; }
.folders { display: flex; flex-wrap: wrap; gap: 6px; }
.folder-chip { align-items: center; gap: 8px; margin: 0; }
.folder-chip button { width: 22px; height: 22px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.file-list { list-style: none; margin: 0; padding: 0; }
.file-list li { display: flex; align-items: center; gap: 12px; padding: 8px 0; }
.file-list li.hidden .file-name { color: var(--label-3); text-decoration: line-through; }
.file-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.file-name { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.file-purpose { text-align: left; font-size: 14px; color: var(--label-2); overflow-wrap: anywhere; }
.file-purpose:not(:disabled):hover { color: var(--accent); }
.lock.on { color: var(--accent); }
.markdown { font-size: 17px; line-height: 1.6; color: var(--label); overflow-wrap: anywhere; }
.markdown :deep(h1) { font-size: 32px; line-height: 1.12; letter-spacing: -0.025em; font-weight: 600; margin: 6px 0 14px; }
.markdown :deep(h2) { font-size: 22px; font-weight: 600; letter-spacing: -0.015em; margin: 28px 0 10px; }
.markdown :deep(h3) { font-size: 17px; font-weight: 600; margin: 22px 0 8px; }
.markdown :deep(p), .markdown :deep(ul), .markdown :deep(ol) { margin: 0 0 12px; }
.markdown :deep(ul), .markdown :deep(ol) { padding-left: 22px; }
.markdown :deep(li) { margin: 3px 0; }
.markdown :deep(a) { color: var(--accent); text-decoration: none; }
.markdown :deep(a:hover) { text-decoration: underline; }
.markdown :deep(code) { font: 13.5px var(--font-mono); background: var(--fill-3); padding: 1px 5px; border-radius: 5px; }
.markdown :deep(pre) { background: var(--fill-4); border-radius: 14px; padding: 14px 16px; overflow-x: auto; margin: 0 0 14px; }
.markdown :deep(pre code) { background: none; padding: 0; }
.markdown :deep(table) { border-collapse: collapse; margin: 0 0 14px; font-size: 15px; display: block; overflow-x: auto; }
.markdown :deep(th), .markdown :deep(td) { border-bottom: 1px solid var(--separator); padding: 6px 10px; text-align: left; vertical-align: top; }
.markdown :deep(th) { font-weight: 600; color: var(--label-2); }
.markdown :deep(blockquote) { margin: 0 0 12px; padding: 2px 14px; border-left: 3px solid var(--fill); color: var(--label-2); }
.markdown :deep(hr) { border: 0; border-top: 1px solid var(--separator); margin: 22px 0; }


@media (max-width: 1080px) { .browser { width: 240px; } .btn.compact { width: 38px; padding: 0; } .btn.compact span { display: none; } }
@media (max-width: 820px) {
  .browser { width: 100%; border: 0; }
  .browser .list { padding-bottom: var(--under-nav); }
  .item { min-height: 50px; font-size: 17px; }
  .doc { display: none; }
  .browser.hide { display: none; }
  .browser.hide + .doc { display: flex; }
  .back { display: grid; margin-left: -10px; }
  .doc-bar { padding: 8px 14px 8px 18px; min-height: 56px; background: var(--bg); }
  .crumbs > :not(:last-child) { display: none; }
  .doc-body { padding: 6px 18px var(--under-nav); }
  .home { padding: 10px 16px var(--under-nav); }
  .branches { grid-template-columns: 1fr 1fr; }
  .branches button { min-height: 112px; padding: 14px; }
  .history { grid-template-columns: 1fr; grid-template-rows: auto 1fr; }
  .revs { max-height: 40vh; }
}
</style>
