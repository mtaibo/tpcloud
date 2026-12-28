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
import { tintOf } from '../colors.js'
import { render } from '../markdown.js'
import { openNote } from '../router.js'
import { refreshStatus } from '../state.js'

// Tasks, simply (2026-12-12): what's pending grouped by when it's due, one tap to finish it, a line
// to add one, and at the end what the AI is watching for you (the monitors).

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
    const p = m.get(id) || { id, title: x.project ? (x.project_title || x.project.split('/').pop()) : t('General', 'General'), n: 0, tint: x.project ? tintOf(`${x.project}/x`) : 'gray' }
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
    { id: 'overdue', name: t('Overdue', 'Vencidas'), tint: 'red', items: [] },
    { id: 'today', name: t('Today', 'Hoy'), tint: 'orange', items: [] },
    { id: 'week', name: t('Next 7 days', 'Próximos 7 días'), tint: 'blue', items: [] },
    { id: 'later', name: t('Later', 'Más adelante'), tint: 'indigo', items: [] },
    { id: 'none', name: t('No date', 'Sin fecha'), tint: 'gray', items: [] },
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
    <header class="head">
      <h1 class="large-title">{{ t('Tasks', 'Tareas') }}</h1>
      <p class="subheadline secondary">{{ open.length ? t(`${open.length} pending`, `${open.length} pendientes`) : t('All clear', 'Todo al día') }}</p>
    </header>

    <form class="quick" @submit.prevent="addQuick">
      <span class="quick-plus"><Icon name="plus" :size="16" :weight="2.6" /></span>
      <input v-model="quick" :placeholder="t('Add a task…', 'Añadir una tarea…')" :disabled="adding" />
      <button v-if="quick.trim()" type="submit" class="btn btn-prominent small">{{ t('Add', 'Añadir') }}</button>
    </form>

    <nav v-if="projects.length > 1" class="chips">
      <button type="button" class="chip" :class="{ on: project === 'all' }" @click="project = 'all'">{{ t('All', 'Todas') }} <b>{{ open.length }}</b></button>
      <button v-for="p in projects" :key="p.id" type="button" class="chip" :class="{ on: project === p.id }" @click="project = project === p.id ? 'all' : p.id">
        <i :style="{ background: `var(--${p.tint})` }" />{{ p.title }} <b>{{ p.n }}</b>
      </button>
    </nav>

    <p v-if="error" class="callout danger">{{ error }}</p>
    <div v-if="loading" class="loading"><Spinner :size="24" /></div>

    <template v-else>
      <section v-if="data.inbox.length" class="group">
        <h2 class="g-head"><span class="g-dot" style="background: var(--yellow)" />{{ t('Captured, to sort', 'Capturas por ordenar') }}<span class="g-n">{{ data.inbox.length }}</span></h2>
        <div class="card">
          <div v-for="c in data.inbox" :key="c.path" class="row capture">
            <Icon name="tray" :size="18" class="tertiary" />
            <div class="r-main"><p class="r-title">{{ c.title }}</p><p class="r-sub">{{ ago(new Date(c.created).getTime()) }}</p></div>
            <button type="button" class="btn btn-bordered small" @click="edit(c, true)">{{ t('Make a task', 'Hacer tarea') }}</button>
          </div>
        </div>
      </section>

      <section v-for="g in groups" :key="g.id" class="group">
        <h2 class="g-head"><span class="g-dot" :style="{ background: `var(--${g.tint})` }" />{{ g.name }}<span class="g-n">{{ g.items.length }}</span></h2>
        <div class="card">
          <div v-for="x in g.items" :key="x.path" class="row" :class="{ leaving: leaving.has(x.path) }" @click="edit(x)">
            <button type="button" class="check" :class="[x.priority, { on: leaving.has(x.path) }]" :title="t('Done', 'Hecha')" @click.stop="tick(x)">
              <Icon v-if="leaving.has(x.path)" name="checkmark" :size="13" :weight="3" />
            </button>
            <div class="r-main">
              <p class="r-title">
                <span v-if="x.state === 'doing'" class="doing">{{ t('Doing', 'En curso') }}</span>
                <Icon v-if="x.priority === 'urgent' || x.priority === 'high'" name="flag" :size="13" :weight="2.4" :class="x.priority" />
                <span class="r-text">{{ x.title }}</span>
              </p>
              <p class="r-sub">
                <span v-if="x.project" class="r-proj"><i :style="{ background: `var(--${tintOf(`${x.project}/x`)})` }" />{{ x.project_title || x.project.split('/').pop() }}</span>
                <span v-if="x.due" class="r-due" :class="g.id">{{ dueText(x.due) }}</span>
              </p>
            </div>
            <Icon name="chevron-right" :size="14" :weight="2.4" class="chev" />
          </div>
        </div>
      </section>

      <div v-if="!groups.length && !data.inbox.length" class="empty">
        <Icon name="check-circle" :size="44" />
        <p>{{ t('Nothing pending. Enjoy it.', 'Nada pendiente. Disfrútalo.') }}</p>
      </div>

      <section v-if="done.length" class="group">
        <button type="button" class="g-head fold" @click="showDone = !showDone">
          <Icon :name="showDone ? 'chevron-down' : 'chevron-right'" :size="13" :weight="2.6" />{{ t('Done lately', 'Hechas hace poco') }}<span class="g-n">{{ done.length }}</span>
        </button>
        <div v-if="showDone" class="card">
          <div v-for="x in done" :key="x.path" class="row done-row">
            <button type="button" class="check on" :title="t('Reopen', 'Reabrir')" @click="reopen(x)"><Icon name="checkmark" :size="13" :weight="3" /></button>
            <div class="r-main"><p class="r-title">{{ x.title }}</p><p class="r-sub">{{ x.closed }}</p></div>
          </div>
        </div>
      </section>

      <section v-if="monitors.length" class="group watching">
        <h2 class="g-head"><Icon name="eye" :size="15" :weight="2.2" />{{ t('Watching', 'Vigilando') }}<span class="g-n">{{ monitors.length }}</span></h2>
        <p class="footnote secondary g-help">{{ t('The AI checks these every morning and tells you only when something happens.', 'La IA los revisa cada mañana y solo te avisa cuando pasa algo.') }}</p>
        <div class="monitors">
          <article v-for="m in monitors" :key="m.path" class="monitor" :class="m.state" @click="openNote(m.path)">
            <header><span class="m-state" />{{ m.title }}</header>
            <p class="m-cond">{{ m.condition || m.summary }}</p>
            <p v-if="m.last_seen" class="m-seen">«{{ m.last_seen }}»</p>
            <footer>{{ t('Checked', 'Revisado') }} {{ checked(m) }}<template v-if="m.state !== 'active'"> · {{ m.state }}</template></footer>
          </article>
        </div>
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
.tasks { max-width: 760px; margin: 0 auto; padding: 34px 24px 80px; }
.head { margin-bottom: 18px; }
.quick { display: flex; align-items: center; gap: 10px; height: 50px; padding: 0 8px 0 14px; border-radius: 16px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); margin-bottom: 14px; }
.quick:focus-within { box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 55%, transparent); }
.quick-plus { display: grid; place-items: center; width: 24px; height: 24px; border-radius: 50%; background: var(--accent); color: #fff; flex-shrink: 0; }
.quick input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 17px; color: var(--label); outline: none; }
.btn.small { height: 34px; padding: 0 14px; font-size: 14px; }
.chips { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 8px; scrollbar-width: none; }
.chip { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 12px; border-radius: 999px; background: var(--fill-3); font-size: 13.5px; color: var(--label); white-space: nowrap; flex-shrink: 0; }
.chip i { width: 8px; height: 8px; border-radius: 50%; }
.chip b { font-weight: 600; color: var(--label-3); }
.chip.on { background: var(--label); color: var(--bg-elevated); }
.chip.on b { color: inherit; opacity: 0.6; }
.loading { display: grid; place-items: center; padding: 60px; }
.group { margin-top: 22px; }
.g-head { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 600; color: var(--label); margin: 0 4px 8px; }
.g-head.fold { background: none; color: var(--label-2); }
.g-dot { width: 8px; height: 8px; border-radius: 50%; }
.g-n { font-weight: 500; color: var(--label-3); }
.g-help { margin: -4px 4px 10px; }
.card { background: var(--cell); border-radius: 18px; box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.row { display: flex; align-items: center; gap: 12px; padding: 11px 14px; cursor: default; transition: opacity 0.35s, transform 0.35s var(--ease, ease); }
.row { --inset: 48px; }
.row:hover { background: var(--fill-4); }
.row.leaving { opacity: 0; transform: translateX(16px); }
.check { flex-shrink: 0; display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; box-shadow: inset 0 0 0 1.6px var(--label-3); color: #fff; transition: background 0.2s, box-shadow 0.2s; }
.check.urgent { box-shadow: inset 0 0 0 1.8px var(--red); }
.check.high { box-shadow: inset 0 0 0 1.8px var(--orange); }
.check:hover { background: var(--fill-3); }
.check.on { background: var(--accent); box-shadow: none; }
.r-main { flex: 1; min-width: 0; }
.r-title { font-size: 16px; color: var(--label); display: flex; align-items: center; gap: 6px; }
/* The mark sits on the first line and keeps its size, however long the title is. */
.r-title { align-items: flex-start; }
.r-title :deep(.icon), .doing { flex-shrink: 0; margin-top: 3px; }
.doing { margin-top: 1px; }
.r-text { min-width: 0; overflow-wrap: anywhere; }
.r-title .urgent { color: var(--red); } .r-title .high { color: var(--orange); }
.doing { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px; padding: 2px 6px; border-radius: 6px; background: color-mix(in srgb, var(--accent) 16%, transparent); color: var(--accent); }
.r-sub { display: flex; gap: 10px; margin-top: 2px; font-size: 13px; color: var(--label-2); }
.r-proj { display: inline-flex; align-items: center; gap: 5px; }
.r-proj i { width: 7px; height: 7px; border-radius: 50%; }
.r-due.overdue { color: var(--red); font-weight: 600; }
.r-due.today { color: var(--orange); font-weight: 600; }
.chev { color: var(--label-3); opacity: 0; }
.row:hover .chev { opacity: 1; }
.done-row .r-title { color: var(--label-2); text-decoration: line-through; text-decoration-color: var(--label-3); }
.empty { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 50px 0; color: var(--label-3); }
.monitors { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.monitor { padding: 14px 16px; border-radius: 18px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); display: flex; flex-direction: column; gap: 6px; cursor: default; }
.monitor:hover { background: var(--fill-4); }
.monitor header { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 600; color: var(--label); }
.m-state { width: 8px; height: 8px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 22%, transparent); }
.monitor.paused .m-state { background: var(--gray); box-shadow: none; }
.monitor.done .m-state { background: var(--blue); box-shadow: none; }
.m-cond { font-size: 14px; color: var(--label); }
.m-seen { font-size: 13px; color: var(--label-2); font-style: italic; }
.monitor footer { font-size: 12px; color: var(--label-3); }
.field { display: flex; flex-direction: column; gap: 6px; margin: 0 16px 14px; }
.field > span { font-size: 13px; color: var(--label-2); }
.field input, .field select, .field textarea { font: inherit; font-size: 16px; padding: 10px 12px; border-radius: 12px; border: 0; background: var(--fill-3); color: var(--label); outline: none; }
.field textarea { resize: vertical; font-size: 15px; }
.field-row { display: grid; grid-template-columns: 1fr 1.4fr; }
.preview { margin: -4px 16px 14px; font-size: 14px; color: var(--label-2); }
.preview :deep(a) { color: var(--accent); }
.sheet-actions { display: flex; justify-content: space-between; margin: 0 8px 8px; }
.danger { color: var(--red); }
@media (max-width: 767px) {
  .tasks { padding: 20px 16px 40px; }
  .field-row { grid-template-columns: minmax(0, 1fr); }
  .chips { margin: 0 -16px 8px; padding: 0 16px 4px; }
  .chip { height: 34px; }
  .check { width: 26px; height: 26px; }
  .row { --inset: 52px; }
  .chev { opacity: 1; }
  .field { margin: 0 0 14px; }
  .preview { margin: -4px 0 14px; }
  .sheet-actions { margin: 0 0 8px; }
}
</style>
