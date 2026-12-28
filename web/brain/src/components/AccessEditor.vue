<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import Segmented from '@ui/Segmented.vue'
import Toggle from '@ui/Toggle.vue'
import { t } from '@ui/i18n.js'

import { get } from '../api.js'
import { tintOf } from '../colors.js'
import { folderNote } from '../paths.js'

// What one AI may see and do, as switches instead of patterns: the brain's folders (and their
// sub-folders), private notes, writing, the manual, Store folders, repos, photo albums and external modules. The
// patterns underneath (`projects/**`, `udc/so/**` kept out…) are what the brain checks; «Advanced»
// shows them for anything the switches don't cover.
const model = defineModel({ type: Object, required: true }) // { allow, deny, ceiling, write, system, files, files_write, files_delete, repos, albums, deletes, modules }

const tree = ref([])
const storeFolders = ref(null)
const repos = ref(null)
const albums = ref(null)
const modules = ref([])
const open = reactive({})
const advanced = ref(false)

// The options are listed once per page: they change rarely and the sheet opens often.
const cache = window.__brainAccessCache || (window.__brainAccessCache = {})
async function once(key, fn) {
  if (!cache[key]) cache[key] = fn().catch(() => null)
  return cache[key]
}
onMounted(async () => {
  tree.value = (await once('tree', () => get('/tree'))) || []
  storeFolders.value = ((await once('store', () => get('/files/list?path='))) || []).filter(e => e.type === 'directory').map(e => e.name)
  repos.value = ((await once('repos', () => get('/sources'))) || { repos: [] }).repos.map(r => r.name)
  albums.value = (await once('albums', () => get('/photo-albums'))) || []
  modules.value = (await once('modules', () => get('/modules'))) || []
})

// ── patterns ──
// A pattern covers a folder when it's `**`, the folder itself, `folder/**` or an ancestor's `/**`.
const covers = (p, f) => p === '**' || p === f || p === `${f}/**` || (p.endsWith('/**') && f.startsWith(p.slice(0, -2)))
const covered = (list, f) => list.some(p => covers(p, f))
const inside = (p, f) => p === f || p === `${f}/**` || p.startsWith(`${f}/`)
const isOn = f => covered(model.value.allow, f) && !covered(model.value.deny, f)
function setFolder(f, on) {
  const m = model.value
  if (on) {
    m.deny = m.deny.filter(p => !inside(p, f))
    if (!isOn(f)) m.allow = [...m.allow.filter(p => !inside(p, f)), `${f}/**`]
  } else {
    const direct = m.allow.some(p => p === `${f}/**` || p === f)
    m.allow = m.allow.filter(p => !inside(p, f))
    m.deny = m.deny.filter(p => !inside(p, f))
    if (!direct && covered(m.allow, f)) m.deny = [...m.deny, `${f}/**`]
  }
}
const everything = computed({
  get: () => model.value.allow.includes('**') && !model.value.deny.length,
  set: v => { model.value.allow = v ? ['**'] : []; model.value.deny = [] },
})

// ── the brain's folders, two levels ──
const ORDER = ['projects', 'udc', 'me', 'tasks', 'topics', 'journal', 'monitors', 'inbox']
const byPath = computed(() => new Map(tree.value.map(n => [n.path, n])))
const title = f => {
  const n = byPath.value.get(folderNote(f))
  const seg = f.split('/').pop()
  return n?.title && !/^tasks$/i.test(n.title) ? n.title : seg.charAt(0).toUpperCase() + seg.slice(1).replace(/-/g, ' ')
}
const folders = computed(() => {
  const top = new Map()
  for (const n of tree.value) {
    const parts = n.path.split('/')
    if (parts.length < 2 || parts[0] === 'manual') continue
    const f = parts[0]
    if (!top.has(f)) top.set(f, { path: f, count: 0, private: 0, subs: new Map() })
    const e = top.get(f)
    e.count++
    if (n.sensitivity === 'private') e.private++
    if (parts.length > 2) e.subs.set(`${f}/${parts[1]}`, (e.subs.get(`${f}/${parts[1]}`) || 0) + 1)
  }
  return [...top.values()]
    .sort((a, b) => ((ORDER.indexOf(a.path) + 1) || 99) - ((ORDER.indexOf(b.path) + 1) || 99) || a.path.localeCompare(b.path))
    .map(e => ({ ...e, subs: [...e.subs].map(([path, count]) => ({ path, count })).sort((a, b) => title(a.path).localeCompare(title(b.path))) }))
})
const partial = f => !isOn(f) && model.value.allow.some(p => p.startsWith(`${f}/`))
const subtitle = e => {
  const subsOn = e.subs.filter(s => isOn(s.path)).length
  if (isOn(e.path)) {
    const off = e.subs.length - subsOn
    return off ? t(`all but ${off}`, `todo menos ${off}`) : t(`${e.count} notes`, `${e.count} notas`)
  }
  return subsOn ? t(`${subsOn} of ${e.subs.length}`, `${subsOn} de ${e.subs.length}`) : t(`${e.count} notes`, `${e.count} notas`)
}

// ── lists of names (Store folders, repos, albums) ──
function setIn(key, value, on) {
  const list = model.value[key] || []
  model.value[key] = on ? [...list.filter(x => x !== value), value] : list.filter(x => x !== value)
}
const storeOptions = computed(() => [
  { value: 'none', label: t('Off', 'No') },
  { value: 'read', label: t('Read', 'Leer') },
  { value: 'write', label: t('Upload', 'Subir') },
  { value: 'delete', label: t('Delete', 'Borrar') },
])
const hasStore = (list, f) => (list || []).some(p => p === '**' || p === `${f}/**` || p === f)
const storeMode = f => (hasStore(model.value.files_delete, f) ? 'delete' : hasStore(model.value.files_write, f) ? 'write' : hasStore(model.value.files, f) ? 'read' : 'none')
const allStoreMode = computed(() => (
  (model.value.files_delete || []).includes('**') ? 'delete'
    : (model.value.files_write || []).includes('**') ? 'write'
      : (model.value.files || []).includes('**') ? 'read' : 'none'
))
const storeTint = mode => ({ delete: 'red', write: 'green', read: 'blue', none: 'gray' }[mode] || 'blue')
function withoutFolder(list, f) {
  const cur = list || []
  const base = cur.includes('**')
    ? [...cur.filter(p => p !== '**'), ...(storeFolders.value || []).filter(x => x !== f).map(x => `${x}/**`)]
    : cur
  return [...new Set(base.filter(p => !inside(p, f)))]
}
function withFolder(list, f) {
  const cur = list || []
  if (cur.includes('**')) return cur
  return [...cur.filter(p => !inside(p, f)), `${f}/**`]
}
function setStoreMode(f, mode) {
  model.value.files = mode === 'none' ? withoutFolder(model.value.files, f) : withFolder(model.value.files, f)
  model.value.files_write = (mode === 'write' || mode === 'delete') ? withFolder(model.value.files_write, f) : withoutFolder(model.value.files_write, f)
  model.value.files_delete = mode === 'delete' ? withFolder(model.value.files_delete, f) : withoutFolder(model.value.files_delete, f)
}
function setAllStoreMode(mode) {
  const dropStar = list => (list || []).filter(p => p !== '**')
  const setStar = list => ['**', ...dropStar(list).filter(p => !(storeFolders.value || []).some(f => p === `${f}/**` || p === f))]
  if (mode === 'none') {
    model.value.files = []
    model.value.files_write = []
    model.value.files_delete = []
  } else if (mode === 'read') {
    model.value.files = setStar(model.value.files)
    model.value.files_write = dropStar(model.value.files_write)
    model.value.files_delete = dropStar(model.value.files_delete)
  } else if (mode === 'write') {
    model.value.files = setStar(model.value.files)
    model.value.files_write = setStar(model.value.files_write)
    model.value.files_delete = dropStar(model.value.files_delete)
  } else if (mode === 'delete') {
    model.value.files = setStar(model.value.files)
    model.value.files_write = setStar(model.value.files_write)
    model.value.files_delete = setStar(model.value.files_delete)
  }
}
const allRepos = computed({ get: () => model.value.repos.includes('*'), set: v => { model.value.repos = v ? ['*'] : [] } })
const isTopStore = p => p === '**' || (storeFolders.value || []).some(f => p === `${f}/**` || p === f)
const extraFiles = computed(() => (model.value.files || []).filter(p => !isTopStore(p)))
const extraFilesWrite = computed(() => (model.value.files_write || []).filter(p => !isTopStore(p)))
const extraFilesDelete = computed(() => (model.value.files_delete || []).filter(p => !isTopStore(p)))
const extraAlbums = computed(() => model.value.albums.filter(a => !(albums.value || []).some(x => x.name === a)))

const extraModules = computed(() => (model.value.modules || []).filter(m => !modules.value.some(x => x.name === m)))

const writeOptions = computed(() => [
  { value: 'none', label: t('Read', 'Leer') },
  { value: 'append', label: t('Add', 'Añadir') },
  { value: 'propose', label: t('Propose', 'Proponer') },
  { value: 'write', label: t('Write', 'Escribir') },
])
const writeHelp = computed(() => ({
  none: t('Only reads.', 'Solo lee.'),
  append: t('Saves captures and sessions («guarda el progreso»), changes nothing else.', 'Guarda capturas y sesiones («guarda el progreso»), no cambia nada más.'),
  propose: t('Its changes wait for you in Requests.', 'Sus cambios te esperan en Peticiones.'),
  write: t('Writes and changes notes, records and events; each change can be undone.', 'Escribe y cambia notas, registros y eventos; cada cambio se puede deshacer.'),
}[model.value.write]))
const gradeOptions = computed(() => [
  { value: 'none', label: t('Off', 'No') },
  { value: 'read', label: t('Read', 'Leer') },
  { value: 'write', label: t('Read & edit', 'Leer y editar') },
])
const gradeHelp = computed(() => ({
  none: t('Cannot see Grade or its calendar.', 'No ve Grade ni su calendario.'),
  read: t('Sees grades, dates and timetable (grade: and Calendar).', 'Ve notas, fechas y horario (grade: y Calendario).'),
  write: t('Also queues edits to Grade (grades, exam dates and classes, undoable in Grade).', 'También puede cambiar notas, fechas de exámenes y clases en Grade (se puede deshacer allí).'),
}[model.value.grade || 'none']))
const privateOn = computed({ get: () => model.value.ceiling === 'private', set: v => { model.value.ceiling = v ? 'private' : 'normal' } })

// Advanced: the raw patterns, one per line.
const raw = key => computed({
  get: () => (model.value[key] || []).join('\n'),
  set: v => { model.value[key] = v.split('\n').map(s => s.trim()).filter(Boolean) },
})
const rawAllow = raw('allow'), rawDeny = raw('deny'), rawFiles = raw('files'), rawFilesWrite = raw('files_write'), rawFilesDelete = raw('files_delete'), rawRepos = raw('repos'), rawDeletes = raw('deletes')
</script>

<template>
  <div class="access">
    <ListSection :header="t('What it sees', 'Qué ve')" :footer="t('The manual for AIs is always readable. Secret notes never reach any AI.', 'El manual para IA siempre se puede leer. Las notas secretas no llegan nunca a ninguna IA.')" icons>
      <ListRow icon="brain" tint="purple" :title="t('The whole brain', 'Todo el cerebro')">
        <template #trailing><Toggle v-model="everything" /></template>
      </ListRow>
      <template v-for="e in folders" :key="e.path">
        <ListRow :icon="'folder'" :tint="tintOf(`${e.path}/x`)" :title="title(e.path)" :subtitle="subtitle(e)" small-subtitle>
          <template #trailing>
            <button v-if="e.subs.length" type="button" class="expand" :class="{ open: open[e.path], partial: partial(e.path) }" :title="t('Sub-folders', 'Subcarpetas')" @click="open[e.path] = !open[e.path]">
              <Icon name="chevron-down" :size="13" :weight="2.6" />
            </button>
            <Toggle :model-value="isOn(e.path)" @update:model-value="v => setFolder(e.path, v)" />
          </template>
        </ListRow>
        <div v-if="open[e.path]" class="subs">
          <div v-for="s in e.subs" :key="s.path" class="sub">
            <span class="sub-title">{{ title(s.path) }}</span>
            <span class="footnote tertiary">{{ s.count }}</span>
            <Toggle :model-value="isOn(s.path)" @update:model-value="v => setFolder(s.path, v)" />
          </div>
        </div>
      </template>
      <ListRow icon="lock" tint="orange" :title="t('Private notes too', 'También notas privadas')" :subtitle="t('Health, money, family…', 'Salud, dinero, familia…')" small-subtitle>
        <template #trailing><Toggle v-model="privateOn" /></template>
      </ListRow>
    </ListSection>

    <ListSection :header="t('What it may do', 'Qué puede hacer')" icons>
      <div class="seg"><Segmented v-model="model.write" :options="writeOptions" /><p class="footnote secondary">{{ writeHelp }}</p></div>
      <ListRow icon="lock" tint="red" :title="t('Ask for codes in custody', 'Pedir códigos en custodia')" :subtitle="t('Only for a justified cause, after a wait (Custody)', 'Solo por una causa justificada, tras esperar (Custodia)')" small-subtitle>
        <template #trailing><Toggle v-model="model.custody" /></template>
      </ListRow>
      <ListRow icon="pages" tint="gray" :title="t('Change the manual for AIs', 'Cambiar el manual para IA')" :subtitle="t('The rules every AI reads first', 'Las reglas que toda IA lee primero')" small-subtitle>
        <template #trailing><Toggle v-model="model.system" /></template>
      </ListRow>
    </ListSection>

    <ListSection :header="'Grade'">
      <div class="seg"><Segmented :model-value="model.grade || 'none'" :options="gradeOptions" @update:model-value="v => { model.grade = v }" /><p class="footnote secondary">{{ gradeHelp }}</p></div>
    </ListSection>

    <ListSection :header="t('Store folders', 'Carpetas de Store')" :footer="t('Upload includes moving and renaming; Delete also allows permanently removing files and folders (turn it off once done). Besides each branch’s own Brain/<branch> folder.', 'Subir incluye mover y renombrar; Borrar también permite eliminar archivos y carpetas de forma permanente (quítalo al terminar). Además de la carpeta Brain/<rama> de cada rama.')" icons>
      <p v-if="storeFolders === null" class="footnote tertiary loading">…</p>
      <p v-else-if="!storeFolders.length" class="footnote tertiary loading">{{ t('Store isn’t reachable from here.', 'No se llega al Store desde aquí.') }}</p>
      <ListRow v-if="storeFolders && storeFolders.length" icon="folder" :tint="storeTint(allStoreMode)" :title="t('All of Store', 'Todo el Store')">
        <template #trailing><Segmented class="store-seg" :model-value="allStoreMode" :options="storeOptions" @update:model-value="setAllStoreMode" /></template>
      </ListRow>
      <ListRow v-for="f in storeFolders || []" :key="f" icon="folder" :tint="storeTint(storeMode(f))" :title="f">
        <template #trailing><Segmented class="store-seg" :model-value="storeMode(f)" :options="storeOptions" @update:model-value="v => setStoreMode(f, v)" /></template>
      </ListRow>
      <ListRow v-for="p in extraFiles" :key="'r:' + p" icon="folder" tint="gray" :title="p" :subtitle="t('Read', 'Leer')" small-subtitle>
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('files', p, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
      <ListRow v-for="p in extraFilesWrite" :key="'w:' + p" icon="folder" tint="green" :title="p" :subtitle="t('Read & upload', 'Leer y subir')" small-subtitle>
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('files_write', p, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
      <ListRow v-for="p in extraFilesDelete" :key="'d:' + p" icon="trash" tint="red" :title="p" :subtitle="t('Delete files & folders', 'Borrar archivos y carpetas')" small-subtitle>
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('files_delete', p, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
    </ListSection>

    <ListSection :header="t('Repos it may read', 'Repos que puede leer')" icons>
      <ListRow icon="terminal" tint="indigo" :title="t('Every repo', 'Todos los repos')">
        <template #trailing><Toggle v-model="allRepos" /></template>
      </ListRow>
      <template v-if="!allRepos">
        <ListRow v-for="r in repos || []" :key="r" icon="terminal" tint="gray" :title="r.split('/').pop()" :subtitle="r" small-subtitle>
          <template #trailing><Toggle :model-value="model.repos.includes(r) || model.repos.includes(r.split('/').pop())" @update:model-value="v => { setIn('repos', r.split('/').pop(), false); setIn('repos', r, v) }" /></template>
        </ListRow>
      </template>
    </ListSection>

    <ListSection :header="t('Photo albums', 'Álbumes de fotos')" :footer="t('With one on, it sees the photos of the last 24 hours (never older ones) and may put them only there. It can’t delete anything.', 'Con uno activado, ve las fotos de las últimas 24 horas (nunca más antiguas) y solo puede meterlas ahí. No puede borrar nada.')" icons>
      <p v-if="albums && !albums.length && !extraAlbums.length" class="footnote tertiary loading">{{ t('No albums yet: create one in Photos.', 'Aún no hay álbumes: crea uno en Fotos.') }}</p>
      <ListRow v-for="a in albums || []" :key="a.id" icon="photo" tint="pink" :title="a.name"
        :subtitle="a.hides_from_library ? t('Kept out of the library', 'Fuera de la galería') : ''" small-subtitle>
        <template #trailing><Toggle :model-value="model.albums.includes(a.name)" @update:model-value="v => setIn('albums', a.name, v)" /></template>
      </ListRow>
      <ListRow v-for="a in extraAlbums" :key="a" icon="photo" tint="gray" :title="a" :subtitle="t('Not in Photos', 'No está en Fotos')" small-subtitle>
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('albums', a, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
    </ListSection>

    <ListSection v-if="modules.length || extraModules.length" :header="t('Modules', 'Módulos')" :footer="t('With one on, it can use everything that module offers AIs, changes included.', 'Con uno activado, puede usar todo lo que ese módulo ofrece a las IA, también para cambiar cosas.')" icons>
      <ListRow v-for="m in modules" :key="m.name" :icon="m.icon || 'app'" :tint="m.tint || 'gray'" :title="m.title" :subtitle="m.description" small-subtitle>
        <template #trailing><Toggle :model-value="(model.modules || []).includes(m.name)" @update:model-value="v => setIn('modules', m.name, v)" /></template>
      </ListRow>
      <ListRow v-for="m in extraModules" :key="m" icon="app" tint="gray" :title="m" :subtitle="t('Not installed', 'No está instalado')" small-subtitle>
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('modules', m, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
    </ListSection>

    <ListSection v-if="model.deletes.length" :header="t('It may delete', 'Puede borrar')" icons>
      <ListRow v-for="d in model.deletes" :key="d" icon="trash" tint="red" :title="d">
        <template #trailing><button type="button" class="btn btn-plain small danger" @click="setIn('deletes', d, false)">{{ t('Remove', 'Quitar') }}</button></template>
      </ListRow>
    </ListSection>

    <button type="button" class="adv-btn" @click="advanced = !advanced">
      <Icon :name="advanced ? 'chevron-down' : 'chevron-right'" :size="12" :weight="2.6" />{{ t('Advanced: the patterns', 'Avanzado: los patrones') }}
    </button>
    <div v-if="advanced" class="adv">
      <label class="field"><span>{{ t('Branches it sees', 'Ramas que ve') }}</span><textarea v-model="rawAllow" rows="3" placeholder="projects/**" /></label>
      <label class="field"><span>{{ t('Kept from it, even inside those', 'Vetadas, aunque estén dentro') }}</span><textarea v-model="rawDeny" rows="2" placeholder="projects/fichaje/**" /></label>
      <label class="field"><span>{{ t('Store folders (read)', 'Carpetas de Store (leer)') }}</span><textarea v-model="rawFiles" rows="2" placeholder="UDC/**" /></label>
      <label class="field"><span>{{ t('Store folders (upload & move)', 'Carpetas de Store (subir y mover)') }}</span><textarea v-model="rawFilesWrite" rows="2" placeholder="UDC/**" /></label>
      <label class="field"><span>{{ t('Store folders (delete)', 'Carpetas de Store (borrar)') }}</span><textarea v-model="rawFilesDelete" rows="2" placeholder="UDC/**" /></label>
      <label class="field"><span>Repos</span><textarea v-model="rawRepos" rows="2" placeholder="udc-*" /></label>
      <label class="field"><span>{{ t('Notes it may delete', 'Notas que puede borrar') }}</span><textarea v-model="rawDeletes" rows="2" /></label>
    </div>
  </div>
</template>

<style scoped>
.access { display: flex; flex-direction: column; }
.expand { display: grid; place-items: center; width: 28px; height: 28px; margin-right: 6px; border-radius: 50%; color: var(--label-3); transition: transform 0.2s; }
.expand:hover { background: var(--fill-3); }
.expand.open { transform: rotate(180deg); }
.expand.partial { color: var(--accent); }
.subs { padding: 2px 0 6px 58px; border-bottom: 0.5px solid var(--separator); }
.sub { display: flex; align-items: center; gap: 8px; min-height: 40px; padding-right: 16px; }
.sub + .sub { border-top: 0.5px solid var(--separator); }
.sub-title { flex: 1; font-size: 15px; }
.seg { padding: 12px 16px; border-bottom: 0.5px solid var(--separator); }
.seg .footnote { margin-top: 8px; padding: 0 2px; }
.store-seg :deep(button) { min-height: 26px; padding: 0 7px; font-size: 12px; }
@media (max-width: 767px) {
  /* The folder's name on one line and its four choices under it, wide enough to tap. */
  .row:has(.store-seg) { flex-wrap: wrap; row-gap: 4px; padding-bottom: 12px; }
  .store-seg { width: 100%; }
  .store-seg :deep(button) { min-height: 32px; font-size: 14px; }
  .expand { width: 36px; height: 36px; margin-right: 0; }
  .sub { min-height: 46px; }
}
.loading { padding: 12px 16px; }
.btn.small { height: 28px; padding: 0 10px; font-size: 13px; }
.danger { color: var(--red); }
.adv-btn { display: flex; align-items: center; gap: 6px; margin: 4px 4px 12px; font-size: 13px; font-weight: 600; color: var(--label-2); }
.adv { padding-top: 4px; }
.field { display: flex; flex-direction: column; gap: 7px; margin: 0 0 16px; }
.field > span { font-size: 13px; font-weight: 600; color: var(--label-2); padding: 0 4px; }
.field textarea { width: 100%; padding: 10px 13px; border: 0; border-radius: 12px; background: var(--cell); font: 13.5px/1.45 ui-monospace, "SF Mono", Menlo, monospace; color: var(--label); outline: none; resize: vertical; box-shadow: 0 0 0 0.5px var(--separator); }
</style>
