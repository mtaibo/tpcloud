<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { isFolderNote } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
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

const KEY = 'brain-open-folders'
const open = reactive(new Set(load()))
function load() {
  try { return JSON.parse(localStorage.getItem(KEY) || '[]') } catch { return [] }
}
function remember() {
  try { localStorage.setItem(KEY, JSON.stringify([...open])) } catch { /* only for this visit */ }
}

// The flat list of notes as nested folders, filtered by what's typed.
const rows = computed(() => {
  const q = filter.value.trim().toLowerCase()
  const list = q ? tree.value.filter(n => n.title.toLowerCase().includes(q) || n.path.toLowerCase().includes(q)) : tree.value
  const out = []
  const seen = new Set()
  for (const n of list) {
    const parts = n.path.split('/')
    let hidden = false
    for (let i = 1; i < parts.length; i++) {
      const folder = parts.slice(0, i).join('/')
      if (!seen.has(folder)) {
        seen.add(folder)
        if (!hidden) out.push({ folder, name: parts[i - 1], depth: i - 1 })
      }
      if (!q && !open.has(folder)) hidden = true
    }
    if (!hidden) out.push({ note: n, depth: parts.length - 1 })
  }
  return out
})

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
    for (const f of folderChain(n.path)) open.add(f)
    remember()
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

function toggle(folder) {
  if (open.has(folder)) open.delete(folder)
  else open.add(folder)
  remember()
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

watch(() => route.query.path, path => show(path))
onMounted(async () => {
  await loadTree().catch(e => { error.value = e.message })
  if (route.query.path) show(route.query.path)
})
</script>

<template>
  <div class="notes">
    <aside class="list" :class="{ hide: note || route.query.path }">
      <div class="list-head">
        <h1 class="title-2">{{ t('Notes', 'Notas') }}</h1>
        <button type="button" class="icon-btn glass" :title="t('New note', 'Nueva nota')" @click="newNote"><Icon name="plus" :size="18" :weight="2.2" /></button>
      </div>
      <div class="filter">
        <Icon name="magnifyingglass" :size="15" :weight="2.2" class="tertiary" />
        <input v-model="filter" type="search" :placeholder="t('Search', 'Buscar')" />
      </div>
      <div v-if="hits?.length" class="hits">
        <p class="footnote tertiary">{{ t('In the text', 'En el texto') }}</p>
        <button v-for="h in hits" :key="h.path" type="button" class="hit" @click="go('notes', { path: h.path })">
          <span class="hit-title">{{ h.title }}</span>
          <span class="hit-snippet" v-html="(h.snippet || '').replace(/</g, '&lt;').replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')" />
        </button>
      </div>
      <nav class="tree">
        <template v-for="r in rows" :key="r.folder || r.note.path">
          <button v-if="r.folder" type="button" class="node folder" :style="{ paddingLeft: `${10 + r.depth * 14}px` }" @click="toggle(r.folder)">
            <Icon :name="open.has(r.folder) || filter ? 'chevron-down' : 'chevron-right'" :size="12" :weight="2.6" class="tertiary" />
            <Icon name="folder" :size="15" :weight="2" :style="{ color: `var(--${tintOf(r.folder + '/x')})` }" />
            <span>{{ r.name }}</span>
          </button>
          <button v-else type="button" class="node" :class="{ active: note?.path === r.note.path }" :style="{ paddingLeft: `${30 + r.depth * 14}px` }" @click="go('notes', { path: r.note.path })">
            <span class="node-title">{{ r.note.title }}</span>
            <Icon v-if="r.note.sensitivity === 'private' || r.note.sensitivity === 'secret'" name="lock" :size="12" :weight="2.2" :style="{ color: `var(--${SENSITIVITY[r.note.sensitivity].tint})` }" />
          </button>
        </template>
      </nav>
    </aside>

    <section class="doc">
      <div v-if="loading" class="centre"><Spinner /></div>
      <p v-else-if="error" class="callout danger pad">{{ error }}</p>
      <div v-else-if="!note" class="centre tertiary">
        <div class="empty"><Icon name="pages" :size="38" /><p>{{ t('Pick a note', 'Elige una nota') }}</p></div>
      </div>
      <template v-else>
        <header class="doc-bar">
          <button type="button" class="icon-btn glass back" @click="go('notes')"><Icon name="chevron-left" :size="18" :weight="2.4" /></button>
          <div class="doc-path mono footnote tertiary">{{ note.path }}</div>
          <div class="doc-actions">
            <template v-if="mode === 'read'">
              <button type="button" class="btn btn-glass small" @click="showHistory"><Icon name="history" :size="15" />{{ t('History', 'Historial') }}</button>
              <button type="button" class="btn btn-glass small" @click="edit"><Icon name="pencil" :size="15" />{{ t('Edit', 'Editar') }}</button>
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
            <span class="badge" :class="sens.tint">{{ t(...sens.label) }}</span>
            <span v-if="note.meta.type" class="badge gray">{{ note.meta.type }}</span>
            <span v-if="note.meta.updated" class="footnote secondary">{{ t('Updated', 'Actualizada') }} {{ note.meta.updated }}</span>
            <span v-if="note.meta.by" class="footnote secondary">· {{ note.meta.by }}</span>
          </p>
          <div ref="content" class="markdown" @click="onContentClick" v-html="html" />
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
.list { width: 300px; flex-shrink: 0; display: flex; flex-direction: column; padding: 18px 8px 12px 14px; border-right: 0.5px solid var(--separator); overflow: hidden; }
.list-head { display: flex; align-items: center; justify-content: space-between; padding: 0 6px 10px; }
.filter { display: flex; align-items: center; gap: 7px; height: 34px; margin: 0 4px 8px; padding: 0 11px; border-radius: 10px; background: var(--fill-3); }
.filter input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 14px; color: var(--label); outline: none; }
.hits { padding: 0 4px 8px; border-bottom: 0.5px solid var(--separator); margin-bottom: 6px; }
.hits > p { padding: 4px 6px; }
.hit { display: flex; flex-direction: column; gap: 2px; width: 100%; padding: 6px 8px; border-radius: 8px; text-align: left; color: var(--label); }
.hit:hover { background: var(--fill-4); }
.hit-title { font-size: 13.5px; font-weight: 600; }
.hit-snippet { font-size: 12px; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.tree { flex: 1; overflow-y: auto; padding-bottom: 20px; }
.node { display: flex; align-items: center; gap: 6px; width: 100%; height: 28px; padding-right: 8px; border-radius: 7px; font-size: 13.5px; text-align: left; color: var(--label); cursor: default; }
.node:hover { background: var(--fill-4); }
.node.active { background: color-mix(in srgb, var(--accent) 18%, transparent); font-weight: 600; }
.node.folder { font-weight: 600; color: var(--label); }
.node span, .node-title { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.doc { flex: 1; min-width: 0; display: flex; flex-direction: column; overflow: auto; }
.centre { flex: 1; display: grid; place-items: center; }
.empty { display: flex; flex-direction: column; align-items: center; gap: 10px; }
.pad { margin: 24px; }
.doc-bar { position: sticky; top: 0; z-index: 3; display: flex; align-items: center; gap: 10px; padding: 12px 20px; background: color-mix(in srgb, var(--bg) 80%, transparent); backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px); border-bottom: 0.5px solid var(--separator); }
.back { display: none; width: 34px; height: 34px; }
.doc-path { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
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
  .list { width: 100%; border-right: 0; }
  .list.hide { display: none; }
  .doc { display: none; }
  .list.hide + .doc { display: flex; }
  .back { display: grid; }
  .doc-body { padding: 18px 18px 60px; }
  .history { grid-template-columns: 1fr; }
  .revs { border-right: 0; border-bottom: 0.5px solid var(--separator); max-height: 40vh; }
}
</style>
