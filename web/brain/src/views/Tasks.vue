<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import { ask, toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import { locale, t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { render } from '../markdown.js'
import { openNote } from '../router.js'
import { refreshStatus } from '../state.js'

// What's pending, grouped by when it's due, one tap to finish it, a line to add one, and at the end
// what the AI is watching (the monitors).

const loading = ref(true)
const error = ref('')
const data = ref({ tasks: [], inbox: [], counts: {}, projects: [] })
const monitors = ref([])
const project = ref('all')
const showDone = ref(false)
const quick = ref('')
const adding = ref(false)
const leaving = reactive(new Set())   // ticked, fading out

const open = computed(() => data.value.tasks.filter(x => x.state === 'todo' || x.state === 'doing'))
const done = computed(() => data.value.tasks.filter(x => x.state === 'done').sort((a, b) => (b.closed || '').localeCompare(a.closed || '')).slice(0, 15))

const projects = computed(() => {
  const m = new Map()
  for (const x of open.value) {
    const id = x.project || '_none'
    const p = m.get(id) || { id, title: x.project ? (x.project_title || x.project.split('/').pop()) : t('General', 'General'), n: 0 }
    p.n++
    m.set(id, p)
  }
  return [...m.values()].sort((a, b) => b.n - a.n)
})

const visible = computed(() => open.value.filter(x => project.value === 'all' || (x.project || '_none') === project.value))

// Whole days from today to `day` (both as local dates): 0 today, 1 tomorrow, -1 yesterday.
function daysTo(day) {
  const now = new Date()
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())
  const [y, m, d] = day.split('-').map(Number)
  return Math.round((Date.UTC(y, m - 1, d) - today) / 86400000)
}
const groups = computed(() => {
  const g = [
    { id: 'overdue', name: t('Overdue', 'Vencidas'), items: [] },
    { id: 'today', name: t('Today', 'Hoy'), items: [] },
    { id: 'week', name: t('Next 7 days', 'Próximos 7 días'), items: [] },
    { id: 'later', name: t('Later', 'Más adelante'), items: [] },
    { id: 'none', name: t('No date', 'Sin fecha'), items: [] },
  ]
  const rank = { urgent: 0, high: 1, normal: 2, low: 3 }
  for (const x of visible.value) {
    const n = x.due ? daysTo(x.due) : null
    const i = n === null ? 4 : n < 0 ? 0 : n === 0 ? 1 : n <= 7 ? 2 : 3
    g[i].items.push(x)
  }
  for (const s of g) s.items.sort((a, b) => (a.state === 'doing' ? -1 : 0) - (b.state === 'doing' ? -1 : 0) || (a.due || '9').localeCompare(b.due || '9') || rank[a.priority] - rank[b.priority])
  return g.filter(s => s.items.length)
})

function dueText(day) {
  const n = daysTo(day)
  if (n < -1) return t(`${-n} days late`, `hace ${-n} días`)
  if (n === -1) return t('yesterday', 'ayer')
  if (n === 0) return t('today', 'hoy')
  if (n === 1) return t('tomorrow', 'mañana')
  if (n <= 6) return new Intl.DateTimeFormat(locale(), { weekday: 'long' }).format(new Date(`${day}T12:00`))
  return new Intl.DateTimeFormat(locale(), { day: 'numeric', month: 'short' }).format(new Date(`${day}T12:00`))
}

async function load() {
  try {
    const [tasks, mons] = await Promise.all([get('/tasks'), get('/monitors').catch(() => [])])
    data.value = tasks
    monitors.value = mons
    error.value = ''
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function tick(x) {
  if (leaving.has(x.path)) return
  leaving.add(x.path)
  try {
    await send('PATCH', '/tasks', { path: x.path, state: 'done', version: x.version })
    setTimeout(async () => { await load(); leaving.delete(x.path); refreshStatus() }, 450)
  } catch (e) {
    leaving.delete(x.path)
    toast(e.message, 'warning')
  }
}
async function reopen(x) {
  try {
    await send('PATCH', '/tasks', { path: x.path, state: 'todo', version: x.version })
    await load()
    refreshStatus()
  } catch (e) { toast(e.message, 'warning') }
}

async function addQuick() {
  const title = quick.value.trim()
  if (!title || adding.value) return
  adding.value = true
  try {
    await send('POST', '/tasks', { title, project: project.value !== 'all' && project.value !== '_none' ? project.value : null })
    quick.value = ''
    await load()
    refreshStatus()
  } catch (e) { toast(e.message, 'warning') } finally { adding.value = false }
}

// One task, opened.
const sheet = ref(false)
const saving = ref(false)
const form = reactive({ path: '', version: '', inbox_note: '', title: '', project: '', priority: 'normal', state: 'todo', due: '', body: '' })
const priorityOptions = computed(() => [
  { value: 'urgent', label: t('Urgent', 'Urgente') }, { value: 'high', label: t('High', 'Alta') },
  { value: 'normal', label: t('Normal', 'Normal') }, { value: 'low', label: t('Low', 'Baja') },
])
const stateOptions = computed(() => [
  { value: 'todo', label: t('To do', 'Pendiente') }, { value: 'doing', label: t('Doing', 'En curso') }, { value: 'done', label: t('Done', 'Hecha') },
])
const allProjects = computed(() => data.value.projects || [])
function edit(x, capture = false) {
  Object.assign(form, capture
    ? { path: '', version: '', inbox_note: x.path, title: x.title, project: '', priority: 'normal', state: 'todo', due: '', body: x.body || '' }
    : { path: x.path, version: x.version, inbox_note: '', title: x.title, project: x.project || '', priority: x.priority || 'normal', state: x.state === 'cancelled' ? 'done' : x.state, due: x.due || '', body: x.body || '' })
  sheet.value = true
}
async function save() {
  if (!form.title.trim()) return
  saving.value = true
  const body = { title: form.title.trim(), project: form.project || null, priority: form.priority, state: form.state, due: form.due || null, body: form.body }
  try {
    if (form.path) await send('PATCH', '/tasks', { path: form.path, version: form.version, ...body })
    else await send('POST', '/tasks', { ...body, inbox_note: form.inbox_note || null })
    sheet.value = false
    await load()
    refreshStatus()
  } catch (e) { toast(e.message, 'warning') } finally { saving.value = false }
}
async function remove(x) {
  if (!(await ask({ title: t('Delete?', '¿Borrar?'), message: t('It stays in the history.', 'Se queda en el historial.'), confirm: t('Delete', 'Borrar'), destructive: true }))) return
  try {
    await send('DELETE', `/note?path=${encodeURIComponent(x.path)}&version=${encodeURIComponent(x.version)}`)
    sheet.value = false
    await load()
    refreshStatus()
  } catch (e) { toast(e.message, 'warning') }
}
function onBodyClick(e) {
  const a = e.target.closest('a[data-note]')
  if (!a) return
  e.preventDefault()
  openNote(decodeURIComponent(a.getAttribute('data-note')))
}

const checked = m => m.last_checked ? ago(new Date(m.last_checked.replace(' ', 'T')).getTime()) : t('never', 'nunca')

onMounted(load)
</script>

<template>
  <div class="page tasks">
    <header class="page-header">
      <h1>{{ t('Tasks', 'Tareas') }}</h1>
      <select v-if="projects.length > 1" v-model="project" class="which" :aria-label="t('Project', 'Proyecto')">
        <option value="all">{{ t(`Everything (${open.length})`, `Todo (${open.length})`) }}</option>
        <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.title }} ({{ p.n }})</option>
      </select>
    </header>

    <form class="quick" @submit.prevent="addQuick">
      <Icon name="plus" :size="20" />
      <input v-model="quick" :placeholder="t('Add a task', 'Añadir una tarea')" :aria-label="t('Add a task', 'Añadir una tarea')" :disabled="adding" />
      <button v-if="quick.trim()" type="submit" class="btn btn-prominent">{{ t('Add', 'Añadir') }}</button>
    </form>

    <p v-if="error" class="callout danger">{{ error }}</p>
    <div v-if="loading" class="loading"><Spinner :size="24" /></div>

    <template v-else>
      <section v-for="g in groups" :key="g.id" :class="g.id">
        <h2>{{ g.name }}</h2>
        <div v-for="x in g.items" :key="x.path" class="task" :class="{ leaving: leaving.has(x.path) }">
          <input type="checkbox" class="tick" :checked="leaving.has(x.path)" :aria-label="t(`Finish ${x.title}`, `Terminar ${x.title}`)" @change="tick(x)" />
          <button type="button" @click="edit(x)">
            <span>{{ x.title }}<small v-if="x.project && project === 'all'">{{ x.project_title || x.project.split('/').pop() }}</small></span>
            <em v-if="x.state === 'doing'">{{ t('Started', 'Empezada') }}</em>
            <em v-if="x.priority === 'urgent'" class="urgent">{{ t('Urgent', 'Urgente') }}</em>
            <time v-if="x.due && g.id !== 'today'">{{ dueText(x.due) }}</time>
          </button>
        </div>
      </section>

      <section v-if="data.inbox.length">
        <h2>{{ t('Jotted down, to sort', 'Apuntadas, sin ordenar') }}</h2>
        <div v-for="c in data.inbox" :key="c.path" class="task">
          <Icon name="tray" :size="20" class="tray" />
          <button type="button" @click="edit(c, true)"><span>{{ c.title }}<small>{{ ago(new Date(c.created).getTime()) }}</small></span><em>{{ t('Make it a task', 'Hacerla tarea') }}</em></button>
        </div>
      </section>

      <div v-if="!groups.length && !data.inbox.length" class="calm"><Icon name="check-circle" :size="44" :weight="1.5" /><h2>{{ t('Nothing to do', 'Nada que hacer') }}</h2></div>

      <section v-if="done.length">
        <button type="button" class="fold" :aria-expanded="showDone" @click="showDone = !showDone">{{ t('Done lately', 'Hechas hace poco') }}<Icon :name="showDone ? 'chevron-down' : 'chevron-right'" :size="16" /></button>
        <template v-if="showDone">
          <label v-for="x in done" :key="x.path" class="task done"><input type="checkbox" class="tick" checked :title="t('Not done after all', 'Al final no está hecha')" @change="reopen(x)" /><span>{{ x.title }}</span></label>
        </template>
      </section>

      <section v-if="monitors.length">
        <h2>{{ t('The AI is watching', 'La IA está pendiente de') }}</h2>
        <p class="hint">{{ t('It looks every morning and only tells you when something happens.', 'Lo mira cada mañana y solo te avisa cuando pasa algo.') }}</p>
        <button v-for="m in monitors" :key="m.path" type="button" class="watch" :class="m.state" @click="openNote(m.path)">
          <i /><span>{{ m.title }}<small>{{ m.last_seen || m.condition || m.summary }}</small></span><time>{{ m.state === 'paused' ? t('Paused', 'En pausa') : m.state === 'done' ? t('Over', 'Terminado') : checked(m) }}</time>
        </button>
      </section>
    </template>

    <Sheet :open="sheet" :title="form.path ? t('Task', 'Tarea') : t('New task', 'Nueva tarea')" confirmable :can-confirm="!!form.title.trim()" :busy="saving"
      @update:open="v => sheet = v" @confirm="save">
      <label class="field"><span>{{ t('Title', 'Título') }}</span><input v-model="form.title" /></label>
      <label class="field"><span>{{ t('Project', 'Proyecto') }}</span>
        <select v-model="form.project"><option value="">{{ t('None', 'Ninguno') }}</option><option v-for="p in allProjects" :key="p.id" :value="p.id">{{ p.title }}</option></select></label>
      <div class="field-row">
        <label class="field"><span>{{ t('Due', 'Fecha') }}</span><input v-model="form.due" type="date" /></label>
        <div class="field"><span>{{ t('State', 'Estado') }}</span><Segmented v-model="form.state" :options="stateOptions" /></div>
      </div>
      <div class="field"><span>{{ t('Priority', 'Prioridad') }}</span><Segmented v-model="form.priority" :options="priorityOptions" /></div>
      <label class="field"><span>{{ t('Notes', 'Notas') }}</span><textarea v-model="form.body" rows="6" /></label>
      <div v-if="form.path && form.body" class="preview markdown-mini" @click="onBodyClick" v-html="render(form.body)" />
      <div v-if="form.path" class="sheet-actions">
        <button type="button" class="btn btn-plain small" @click="openNote(form.path)">{{ t('Open as a note', 'Abrir como nota') }}</button>
        <button type="button" class="btn btn-plain small danger" @click="remove(form)">{{ t('Delete', 'Borrar') }}</button>
      </div>
    </Sheet>
  </div>
</template>

<style scoped>
.which { max-width: 260px; height: 42px; padding: 0 18px; border: 0; border-radius: 999px; font-size: 15px; font-weight: 500; background: var(--fill-3); }
.quick { display: flex; align-items: center; gap: 12px; height: 54px; padding: 0 8px 0 17px; border-radius: 999px; color: var(--label-2); background: var(--fill-3); }
.quick:focus-within { box-shadow: 0 0 0 2px var(--accent); }
.quick input { flex: 1; min-width: 0; padding: 0; border: 0; outline: 0; background: none; color: var(--label); }
.quick input::placeholder { color: var(--label-3); }
.quick .btn { min-height: 40px; padding: 0 18px; font-size: 15px; }
.loading { display: grid; place-items: center; padding: 60px; }
section { margin-top: 28px; }
h2, .fold { margin-bottom: 4px; font-size: 20px; font-weight: 600; letter-spacing: -0.015em; }
.overdue h2 { color: var(--red); }
.fold { display: flex; align-items: center; gap: 8px; color: var(--label-2); }
.hint { margin-bottom: 4px; color: var(--label-2); font-size: 15px; }
.task { display: flex; align-items: center; gap: 14px; transition: opacity 0.35s; }
.task .tick, .task .tray { flex-shrink: 0; }
.tray { width: 24px; color: var(--label-3); }
.task.leaving { opacity: 0.35; text-decoration: line-through; }
.task > button, .watch { flex: 1; min-width: 0; display: flex; align-items: center; gap: 12px; margin-right: -12px; padding: 10px 12px; margin-left: -12px; border-radius: 12px; text-align: left; }
.task > button:hover, .watch:hover { background: var(--fill-4); }
.task span, .watch span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.task small, .watch small { display: block; font-size: 14px; color: var(--label-2); }
.task.done { padding: 8px 0; cursor: pointer; }
.task.done span { color: var(--label-2); text-decoration: line-through; }
em { flex-shrink: 0; padding: 3px 11px; border-radius: 999px; font-size: 14px; font-style: normal; font-weight: 500; color: var(--label-2); background: var(--fill-3); }
em.urgent { color: var(--red); background: color-mix(in srgb, var(--red) 14%, transparent); }
time { flex-shrink: 0; font-size: 14px; color: var(--label-2); }
.overdue time { color: var(--red); }
.watch { width: calc(100% + 24px); }
.watch i { width: 9px; height: 9px; flex-shrink: 0; margin: 0 4px; border-radius: 50%; background: var(--green); }
.watch:not(.active) i { background: var(--label-4); }
.calm { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 10vh 0; }
.calm .icon { color: var(--green); }

.field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 16px; }
.field > span { font-size: 15px; color: var(--label-2); }
.field input, .field select, .field textarea { padding: 12px 15px; border: 0; border-radius: 14px; outline: none; background: var(--fill-3); }
.field input:focus, .field select:focus, .field textarea:focus { box-shadow: 0 0 0 2px var(--accent); }
.field textarea { resize: vertical; }
.field-row { display: grid; grid-template-columns: 1fr 1.5fr; gap: 14px; }
.preview { margin: -4px 0 16px; font-size: 15px; color: var(--label-2); }
.preview :deep(a) { color: var(--accent); }
.sheet-actions { display: flex; justify-content: space-between; }
@media (max-width: 767px) { .field-row { grid-template-columns: minmax(0, 1fr); gap: 0; } .task > button:has(em) { flex-wrap: wrap; gap: 4px 10px; } .task > button:has(em) > span { flex-basis: 100%; } .which { max-width: 170px; } }
</style>
