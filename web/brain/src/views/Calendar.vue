<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { ask, confirmDestructive, toast } from '@ui/dialog.js'
import { lang, t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { go, route } from '../router.js'

// The calendars (notes with a `calendar:` header) as a week: routine blocks, appointments, any event.
// AIs read and change the same events with `calendar` / `save_event`; Apple Calendar subscribes to a feed.

const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const parseDay = s => new Date(`${s.slice(0, 10)}T12:00:00`)
const monday = d => { const x = new Date(d); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x }
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x }
const today = iso(new Date())

const weekStart = ref(iso(monday(route.query.week ? parseDay(route.query.week) : new Date())))
const view = ref(null)
const calendars = ref([])
const error = ref('')
const loading = ref(true)

async function load() {
  error.value = ''
  try {
    const [v, cals] = await Promise.all([get(`/calendar?start=${weekStart.value}&days=7`), get('/calendars')])
    view.value = v
    calendars.value = cals
  } catch (e) { error.value = e.message } finally { loading.value = false }
}
watch(weekStart, w => { go('calendar', { week: w === iso(monday(new Date())) ? undefined : w }, true); load() })
onMounted(async () => {
  await load()
  // On a phone the agenda opens at today, not at Monday.
  await nextTick()
  if (window.matchMedia('(max-width: 820px)').matches) document.querySelector('.ag-day.today')?.scrollIntoView({ block: 'start' })
})

const shift = n => { weekStart.value = iso(addDays(parseDay(weekStart.value), 7 * n)) }
const thisWeek = () => { weekStart.value = iso(monday(new Date())) }
const locale = computed(() => (lang.value === 'es' ? 'es-ES' : 'en-GB'))
const weekLabel = computed(() => {
  const a = parseDay(weekStart.value), b = addDays(a, 6)
  const f = (d, o) => d.toLocaleDateString(locale.value, o)
  return a.getMonth() === b.getMonth()
    ? `${a.getDate()} – ${f(b, { day: 'numeric', month: 'long', year: 'numeric' })}`
    : `${f(a, { day: 'numeric', month: 'short' })} – ${f(b, { day: 'numeric', month: 'short', year: 'numeric' })}`
})
const days = computed(() => Object.entries(view.value?.days || {}).map(([d, v]) => ({
  date: d, ...v,
  timed: v.events.filter(e => !e.all_day),
  allDay: v.events.filter(e => e.all_day),
  name: parseDay(d).toLocaleDateString(locale.value, { weekday: 'short' }),
  num: parseDay(d).getDate(),
  conflictIds: new Set(v.conflicts.flat()),
})))

// ── the week grid ──
const HOUR = 44
const range = computed(() => {
  let lo = 7, hi = 23
  for (const d of days.value) for (const e of d.timed) {
    lo = Math.min(lo, Number(e.start.slice(11, 13)))
    const eh = e.end.slice(0, 10) > e.start.slice(0, 10) ? 24 : Number(e.end.slice(11, 13)) + (e.end.slice(14, 16) !== '00' ? 1 : 0)
    hi = Math.max(hi, eh)
  }
  return { lo, hi: Math.min(24, hi) }
})
const hours = computed(() => Array.from({ length: range.value.hi - range.value.lo }, (_, i) => range.value.lo + i))
const minutes = s => Number(s.slice(11, 13)) * 60 + Number(s.slice(14, 16))
// Side by side when they overlap: each event gets a lane, and the group's lane count sets the width.
function laid(day) {
  const evs = [...day.timed].sort((a, b) => a.start.localeCompare(b.start) || b.end.localeCompare(a.end))
  const out = []
  let group = [], groupEnd = ''
  const flush = () => { const n = Math.max(...group.map(g => g.lane)) + 1; group.forEach(g => out.push({ ...g, lanes: n })); group = []; groupEnd = '' }
  for (const e of evs) {
    if (group.length && e.start >= groupEnd) flush()
    const used = new Set(group.filter(g => g.e.end > e.start).map(g => g.lane))
    let lane = 0
    while (used.has(lane)) lane++
    group.push({ e, lane })
    if (e.end > groupEnd) groupEnd = e.end
  }
  if (group.length) flush()
  return out.map(({ e, lane, lanes }) => {
    const top = (minutes(e.start) - range.value.lo * 60) / 60 * HOUR
    const endMin = e.end.slice(0, 10) > e.start.slice(0, 10) ? 24 * 60 : minutes(e.end)
    // Cascaded like Apple Calendar: the later lanes sit on top, shifted right, so every title stays readable.
    const indent = lanes > 1 ? Math.min(42, 70 / (lanes - 1 || 1)) : 0
    return { e, style: { top: `${top}px`, height: `${Math.max(18, (endMin - minutes(e.start)) / 60 * HOUR - 2)}px`,
      left: `calc(${lane * indent}% + 2px)`, width: `calc(${100 - lane * indent}% - 4px)`, zIndex: 1 + lane, '--c': `var(--${e.color})` } }
  })
}
const nowTop = computed(() => {
  const d = new Date()
  return ((d.getHours() * 60 + d.getMinutes()) - range.value.lo * 60) / 60 * HOUR
})
const hm = s => s.slice(11, 16)

// ── one event ──
const shown = ref(null)
const KINDS = ['study', 'gym', 'class', 'exam', 'work', 'medical', 'appointment', 'social', 'errand', 'rest', 'routine', 'travel', 'other']
const KIND_ES = { study: 'estudio', gym: 'gimnasio', class: 'clase', exam: 'examen', work: 'trabajo', medical: 'médico', appointment: 'cita', social: 'social', errand: 'recado', rest: 'descanso', routine: 'rutina', travel: 'viaje', other: 'otro' }
const kindName = k => t(k, KIND_ES[k] || k)
const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
const DAY_LABEL = { mon: t('Mo', 'L'), tue: t('Tu', 'M'), wed: t('We', 'X'), thu: t('Th', 'J'), fri: t('Fr', 'V'), sat: t('Sa', 'S'), sun: t('Su', 'D') }
function repeatText(r) {
  if (!r) return ''
  const every = r.every > 1 ? t(`every ${r.every} `, `cada ${r.every} `) : ''
  const base = { daily: t('days', 'días'), weekly: t('weeks', 'semanas'), monthly: t('months', 'meses') }[r.freq]
  const plain = { daily: t('Every day', 'Cada día'), weekly: t('Every week', 'Cada semana'), monthly: t('Every month', 'Cada mes') }[r.freq]
  let s = every ? `${t('Every', 'Cada')} ${r.every} ${base}` : plain
  if (r.days?.length) s += ` · ${r.days.map(d => DAY_LABEL[d]).join(' ')}`
  if (r.until) s += ` · ${t('until', 'hasta')} ${parseDay(r.until).toLocaleDateString(locale.value, { day: 'numeric', month: 'short' })}`
  return s
}
const cap = s => s.charAt(0).toUpperCase() + s.slice(1)
function whenText(e) {
  const d = parseDay(e.start).toLocaleDateString(locale.value, { weekday: 'long', day: 'numeric', month: 'long' })
  if (e.all_day) return cap(e.start === e.end ? `${d} · ${t('all day', 'todo el día')}` : `${d} → ${parseDay(e.end).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' })}`)
  return cap(`${d} · ${hm(e.start)}–${hm(e.end)}`)
}

async function chooseScope(e, verb) {
  if (!e.repeat) return 'all'
  return ask({
    title: verb === 'delete' ? t('Delete a repeating event', 'Eliminar un evento que se repite') : t('Change a repeating event', 'Cambiar un evento que se repite'),
    message: e.title,
    actions: [
      { label: t('Only this one', 'Solo este'), value: 'this' },
      { label: t('This and the following', 'Este y los siguientes'), value: 'following' },
      { label: t('All of them', 'Todos'), value: 'all', role: verb === 'delete' ? 'destructive' : undefined },
      { label: t('Cancel', 'Cancelar'), role: 'cancel', value: null },
    ],
  })
}
async function removeEvent(e) {
  const scope = e.repeat ? await chooseScope(e, 'delete') : (await confirmDestructive(t('Delete this event?', '¿Eliminar este evento?'), e.title) ? 'all' : null)
  if (!scope) return
  try {
    await send('DELETE', `/calendar/events/${encodeURIComponent(scope === 'all' ? e.id : e.occ)}?scope=${scope}`)
    toast(e.virtual ? t('Queued in Grade', 'Enviado a Grade') : t('Deleted', 'Eliminado'))
    shown.value = null
    await load()
  } catch (err) { toast(err.message, 'warning') }
}

// ── create / edit ──
const editing = ref(false)
const busy = ref(false)
const form = reactive({})
const writable = computed(() => calendars.value.filter(c => c.writable && !c.virtual))
const hasGrade = computed(() => calendars.value.some(c => c.virtual))
function blank(day = today, hour = 10) {
  return { id: null, occ: null, scope: 'all', repeating: false, virtual: false, gradeType: null, calendar: writable.value[0]?.path || '', title: '', kind: 'other',
    all_day: false, date: day, from: `${String(hour).padStart(2, '0')}:00`, to: `${String(hour + 1).padStart(2, '0')}:00`, endDate: day,
    location: '', notes: '', checkpoint: false, freq: '', every: 1, days: [], until: '' }
}
function startNew(day, hour) {
  Object.assign(form, blank(day, Math.max(0, Math.min(22, hour))))
  editing.value = true
}
async function startEdit(e) {
  const scope = e.virtual ? (e.grade?.type === 'class' ? 'this' : 'all') : await chooseScope(e, 'edit')
  if (!scope) return
  Object.assign(form, blank(), {
    id: e.id, occ: e.occ, scope, repeating: !!e.repeat, virtual: !!e.virtual, gradeType: e.grade?.type || null, calendar: e.calendar_path, title: e.title, kind: e.kind, all_day: e.all_day,
    date: e.start.slice(0, 10), from: e.all_day ? '10:00' : hm(e.start), to: e.all_day ? '11:00' : hm(e.end), endDate: e.end.slice(0, 10),
    location: e.location, notes: e.notes, checkpoint: e.checkpoint,
    freq: e.repeat?.freq || '', every: e.repeat?.every || 1, days: [...(e.repeat?.days || [])], until: e.repeat?.until || '',
  })
  shown.value = null
  editing.value = true
}
const toggleDay = d => { form.days = form.days.includes(d) ? form.days.filter(x => x !== d) : [...form.days, d] }
async function save() {
  busy.value = true
  const body = {
    title: form.title.trim(), kind: form.kind, all_day: form.all_day, location: form.location, notes: form.notes, checkpoint: form.checkpoint,
    start: form.all_day ? form.date : `${form.date} ${form.from}`,
    end: form.all_day ? form.endDate : form.to,
  }
  if (!form.virtual && (!form.id || form.scope !== 'this')) {
    body.repeat = form.freq ? { freq: form.freq, every: Number(form.every) || 1, ...(form.freq === 'weekly' && form.days.length ? { days: form.days } : {}), ...(form.until ? { until: form.until } : {}) } : {}
  }
  try {
    if (!form.id) await send('POST', '/calendar/events', { ...body, calendar: form.calendar })
    else {
      const id = form.scope === 'all' ? form.id : form.occ
      await send('PATCH', `/calendar/events/${encodeURIComponent(id)}`, { ...body, scope: form.scope, ...(!form.virtual && form.scope === 'all' ? { calendar: form.calendar } : {}) })
    }
    toast(form.virtual ? t('Queued in Grade', 'Enviado a Grade') : t('Saved', 'Guardado'))
    editing.value = false
    await load()
  } catch (e) { toast(e.message, 'warning') } finally { busy.value = false }
}
const freqOptions = computed(() => [
  { value: '', label: t('Once', 'Una vez') }, { value: 'daily', label: t('Daily', 'Diario') },
  { value: 'weekly', label: t('Weekly', 'Semanal') }, { value: 'monthly', label: t('Monthly', 'Mensual') },
])

// ── the calendars themselves (each is a note in me/calendars, made here) ──
const COLORS = ['purple', 'blue', 'green', 'orange', 'red', 'pink', 'teal', 'indigo', 'yellow', 'mint', 'cyan', 'gray']
const managing = ref(false)
const calForm = reactive({ path: null, title: '', color: 'purple', private: false })
const calEditing = ref(false)
function newCalendar() {
  Object.assign(calForm, { path: null, title: '', color: COLORS.find(c => !calendars.value.some(x => x.color === c)) || 'blue', private: false })
  calEditing.value = true
  managing.value = true
}
function editCalendar(c) {
  Object.assign(calForm, { path: c.path, title: c.title, color: c.color, private: c.sensitivity === 'private' })
  calEditing.value = true
}
async function saveCalendar() {
  busy.value = true
  try {
    if (calForm.path) await send('PATCH', '/calendars', { ...calForm })
    else await send('POST', '/calendars', { title: calForm.title, color: calForm.color, private: calForm.private })
    toast(t('Saved', 'Guardado'))
    calEditing.value = false
    await load()
  } catch (e) { toast(e.message, 'warning') } finally { busy.value = false }
}

// ── subscribe (Apple Calendar) ──
const subscribing = ref(false)
const feeds = ref([])
const newFeed = ref(null)
const includeGrade = ref(false)
async function openSubscribe() {
  newFeed.value = null
  includeGrade.value = false
  subscribing.value = true
  feeds.value = await get('/calendar/feeds')
}
async function createFeed() {
  try {
    newFeed.value = await send('POST', '/calendar/feeds', { name: 'TPCloud', calendars: [], include_grade: includeGrade.value })
    feeds.value = await get('/calendar/feeds')
  } catch (e) { toast(e.message, 'warning') }
}
async function revokeFeed(f) {
  if (!(await confirmDestructive(t('Stop this link?', '¿Desactivar este enlace?'), t('Calendars subscribed with it stop updating and empty.', 'Los calendarios suscritos con él dejan de actualizarse y se vacían.'), t('Stop', 'Desactivar')))) return
  await send('DELETE', `/calendar/feeds/${f.id}`)
  feeds.value = await get('/calendar/feeds')
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t('Copied', 'Copiado')) } catch { toast(text) }
}
</script>

<template>
  <div class="cal">
    <header class="cal-head">
      <h1 class="title-2">{{ t('Calendar', 'Calendario') }}</h1>
      <span class="week-label">{{ weekLabel }}</span>
      <div class="nav">
        <button type="button" class="icon-btn glass" :title="t('Previous week', 'Semana anterior')" @click="shift(-1)"><Icon name="chevron-left" :size="16" :weight="2.4" /></button>
        <button type="button" class="btn btn-glass small" @click="thisWeek">{{ t('Today', 'Hoy') }}</button>
        <button type="button" class="icon-btn glass" :title="t('Next week', 'Semana siguiente')" @click="shift(1)"><Icon name="chevron-right" :size="16" :weight="2.4" /></button>
      </div>
      <button type="button" class="btn btn-glass small" :aria-label="t('Calendars', 'Calendarios')" @click="calEditing = false; managing = true"><Icon name="list" :size="16" /><span>{{ t('Calendars', 'Calendarios') }}</span></button>
      <button type="button" class="btn btn-glass small" :aria-label="t('Subscribe', 'Suscribirse')" @click="openSubscribe"><Icon name="calendar" :size="16" /><span>{{ t('Subscribe', 'Suscribirse') }}</span></button>
      <button type="button" class="icon-btn glass" :title="t('New event', 'Nuevo evento')" :disabled="!writable.length" @click="startNew(today, 10)"><Icon name="plus" :size="18" :weight="2.2" /></button>
    </header>
    <div v-if="calendars.length" class="legend">
      <span v-for="c in calendars" :key="c.path" class="leg"><i :style="{ background: `var(--${c.color})` }" />{{ c.title }}<span class="tertiary"> · {{ c.count }}</span></span>
    </div>

    <div v-if="loading" class="centre"><Spinner /></div>
    <p v-else-if="error" class="callout danger pad">{{ error }}</p>
    <div v-else-if="!calendars.length" class="centre empty">
      <Icon name="calendar" :size="38" class="tertiary" />
      <p class="secondary">{{ t('No calendars yet. Your AIs create and fill them (ask Alfred); you can also make one here.', 'Aún no hay calendarios. Los crean y llenan tus IA (pídeselo a Alfred); también puedes crear uno aquí.') }}</p>
      <button type="button" class="btn btn-prominent" @click="newCalendar"><Icon name="plus" :size="16" />{{ t('New calendar', 'Nuevo calendario') }}</button>
    </div>
    <template v-else>
      <!-- Wide: the week -->
      <div class="week">
        <div class="days-head">
          <div class="gutter" />
          <div v-for="d in days" :key="d.date" class="day-name" :class="{ today: d.date === today }">
            <span>{{ d.name }}</span><b>{{ d.num }}</b>
          </div>
        </div>
        <div v-if="days.some(d => d.allDay.length || d.due.length)" class="allday">
          <div class="gutter footnote tertiary">{{ t('all day', 'todo el día') }}</div>
          <div v-for="d in days" :key="d.date" class="allday-col">
            <button v-for="e in d.allDay" :key="e.occ + d.date" type="button" class="chip-ev" :style="{ '--c': `var(--${e.color})` }" @click="shown = e">{{ e.title }}</button>
            <span v-for="x in d.due" :key="x.path" class="chip-due" :title="x.path" @click="go('notes', { path: x.path })"><Icon name="check-circle" :size="11" />{{ x.title }}</span>
          </div>
        </div>
        <div class="grid" :style="{ height: `${hours.length * HOUR}px` }">
          <div class="gutter">
            <span v-for="h in hours" :key="h" class="hour" :style="{ top: `${(h - range.lo) * HOUR}px` }">{{ String(h).padStart(2, '0') }}:00</span>
          </div>
          <div v-for="d in days" :key="d.date" class="col" :class="{ today: d.date === today }" @dblclick.self="startNew(d.date, Math.floor($event.offsetY / HOUR) + range.lo)">
            <div v-for="h in hours" :key="h" class="line" :style="{ top: `${(h - range.lo) * HOUR}px` }" />
            <div v-if="d.date === today && nowTop > 0" class="now" :style="{ top: `${nowTop}px` }" />
            <button v-for="b in laid(d)" :key="b.e.occ" type="button" class="ev" :class="{ clash: d.conflictIds.has(b.e.occ), short: parseFloat(b.style.height) < 34 }" :style="b.style" @click="shown = b.e">
              <span class="ev-title">{{ b.e.title }}</span>
              <span class="ev-time">{{ hm(b.e.start) }}–{{ hm(b.e.end) }}<template v-if="b.e.location"> · {{ b.e.location }}</template></span>
            </button>
          </div>
        </div>
      </div>

      <!-- Narrow: an agenda -->
      <div class="agenda">
        <section v-for="d in days" :key="d.date" class="ag-day" :class="{ today: d.date === today }">
          <h2>{{ cap(parseDay(d.date).toLocaleDateString(locale, { weekday: 'long', day: 'numeric', month: 'long' })) }}</h2>
          <p v-if="!d.events.length && !d.due.length" class="footnote tertiary">{{ t('Nothing', 'Nada') }}</p>
          <button v-for="e in d.events" :key="e.occ + d.date" type="button" class="ag-ev" :class="{ clash: d.conflictIds.has(e.occ) }" :style="{ '--c': `var(--${e.color})` }" @click="shown = e">
            <span class="ag-time">{{ e.all_day ? t('all day', 'todo el día') : `${hm(e.start)}–${hm(e.end)}` }}</span>
            <span class="ag-title">{{ e.title }}<span v-if="e.location" class="secondary"> · {{ e.location }}</span></span>
          </button>
          <p v-for="x in d.due" :key="x.path" class="ag-due footnote"><Icon name="check-circle" :size="12" /> {{ x.title }}</p>
        </section>
      </div>
    </template>

    <!-- An event -->
    <Sheet :open="!!shown" :title="shown?.title || ''" @update:open="v => { if (!v) shown = null }">
      <template v-if="shown">
        <div class="ev-detail">
          <p class="ev-when"><i :style="{ background: `var(--${shown.color})` }" />{{ whenText(shown) }}</p>
          <p v-if="shown.repeat" class="secondary"><Icon name="history" :size="14" /> {{ repeatText(shown.repeat) }}</p>
          <p class="secondary">{{ shown.calendar }} · {{ kindName(shown.kind) }}<template v-if="shown.checkpoint"> · {{ t('Alfred checks in', 'Alfred pregunta') }}</template></p>
          <p v-if="shown.location"><Icon name="location" :size="14" /> {{ shown.location }}</p>
          <p v-if="shown.notes" class="notes">{{ shown.notes }}</p>
          <p class="footnote tertiary">{{ t('By', 'Por') }} {{ shown.by }}</p>
        </div>
        <div v-if="!shown.virtual || calendars.find(c => c.virtual)?.writable" class="ev-actions">
          <button type="button" class="btn btn-glass small" @click="startEdit(shown)"><Icon name="pencil" :size="15" />{{ t('Edit', 'Editar') }}</button>
          <button type="button" class="btn btn-glass small danger" @click="removeEvent(shown)"><Icon name="trash" :size="15" />{{ t('Delete', 'Eliminar') }}</button>
        </div>
        <p v-else class="footnote secondary">{{ t('Turn on «Permitir cambios» in Grade to edit Grade events from here.', 'Activa «Permitir cambios» en Grade para editar eventos de Grade desde aquí.') }}</p>
      </template>
    </Sheet>

    <!-- New / edit -->
    <Sheet v-model:open="editing" :title="form.id ? (form.virtual ? t('Edit in Grade', 'Editar en Grade') : t('Edit event', 'Editar evento')) : t('New event', 'Nuevo evento')" confirmable
      :can-confirm="!!form.title?.trim() && !!form.calendar" :busy="busy" @confirm="save">
      <p v-if="form.virtual" class="footnote secondary pad">{{ form.gradeType === 'class' ? t('Changes only this day’s class in Grade (synced on next open, undoable there).', 'Cambia solo la clase de este día en Grade (se aplica al abrir la app y se puede deshacer allí).') : t('Updates the date in Grade (synced on next open, undoable there).', 'Actualiza la fecha en Grade (se aplica al abrir la app y se puede deshacer allí).') }}</p>
      <label class="field"><span>{{ t('Title', 'Título') }}</span><input v-model="form.title" :disabled="form.virtual" :placeholder="t('Dentist', 'Dentista')" /></label>
      <div v-if="!form.virtual" class="two">
        <label class="field"><span>{{ t('Calendar', 'Calendario') }}</span>
          <select v-model="form.calendar" :disabled="form.id && form.scope !== 'all'"><option v-for="c in writable" :key="c.path" :value="c.path">{{ c.title }}</option></select></label>
        <label class="field"><span>{{ t('Kind', 'Tipo') }}</span>
          <select v-model="form.kind"><option v-for="k in KINDS" :key="k" :value="k">{{ kindName(k) }}</option></select></label>
      </div>
      <div v-if="!form.virtual" class="field row-toggle"><span>{{ t('All day', 'Todo el día') }}</span><Toggle v-model="form.all_day" /></div>
      <div class="two">
        <label class="field"><span>{{ form.all_day ? t('From', 'Desde') : t('Day', 'Día') }}</span><input v-model="form.date" type="date" :disabled="form.virtual && form.gradeType === 'class'" /></label>
        <label v-if="form.all_day" class="field"><span>{{ t('To', 'Hasta') }}</span><input v-model="form.endDate" type="date" /></label>
      </div>
      <div v-if="!form.all_day" class="two">
        <label class="field"><span>{{ t('Starts', 'Empieza') }}</span><input v-model="form.from" type="time" /></label>
        <label class="field"><span>{{ t('Ends', 'Acaba') }}</span><input v-model="form.to" type="time" /></label>
      </div>
      <label v-if="!form.virtual || form.gradeType === 'class'" class="field"><span>{{ t('Where', 'Dónde') }}</span><input v-model="form.location" /></label>
      <label v-if="!form.virtual || form.gradeType === 'class'" class="field"><span>{{ t('Notes', 'Notas') }}</span><textarea v-model="form.notes" rows="2" /></label>
      <div v-if="!form.virtual" class="field row-toggle"><span>{{ t('Alfred checks in when it starts', 'Alfred pregunta cuando empieza') }}</span><Toggle v-model="form.checkpoint" /></div>
      <template v-if="!form.virtual && (!form.id || form.scope !== 'this')">
        <div class="field"><span>{{ t('Repeats', 'Se repite') }}</span><Segmented v-model="form.freq" :options="freqOptions" /></div>
        <div v-if="form.freq === 'weekly'" class="field"><span>{{ t('On', 'Los') }}</span>
          <div class="days"><button v-for="d in DAYS" :key="d" type="button" :class="{ on: form.days.includes(d) }" @click="toggleDay(d)">{{ DAY_LABEL[d] }}</button></div></div>
        <div v-if="form.freq" class="two">
          <label class="field"><span>{{ t('Every', 'Cada') }}</span><input v-model.number="form.every" type="number" min="1" max="52" /></label>
          <label class="field"><span>{{ t('Until (optional)', 'Hasta (opcional)') }}</span><input v-model="form.until" type="date" /></label>
        </div>
      </template>
      <p v-if="!form.virtual && form.id && form.scope !== 'all'" class="footnote secondary">{{ form.scope === 'this' ? t('Only this day changes.', 'Solo cambia este día.') : t('Changes from this day on; earlier ones stay as they were.', 'Cambia desde este día; los anteriores se quedan como estaban.') }}</p>
    </Sheet>

    <!-- Calendars -->
    <Sheet v-model:open="managing" :title="calEditing ? (calForm.path ? t('Edit calendar', 'Editar calendario') : t('New calendar', 'Nuevo calendario')) : t('Calendars', 'Calendarios')"
      :confirmable="calEditing" :can-confirm="!!calForm.title.trim()" :busy="busy" @confirm="saveCalendar">
      <template v-if="!calEditing">
        <ul class="cal-list">
          <li v-for="c in calendars" :key="c.path">
            <button type="button" :disabled="!c.writable || c.virtual" @click="editCalendar(c)">
              <i :style="{ background: `var(--${c.color})` }" />
              <span class="cl-title">{{ c.title }}<Icon v-if="c.sensitivity === 'private'" name="lock" :size="12" class="lock-i" /></span>
              <span class="footnote tertiary">{{ c.virtual ? t('from Grade', 'desde Grade') : `${c.count} ${t('events', 'eventos')}` }}</span>
              <Icon v-if="!c.virtual" name="chevron-right" :size="12" :weight="2.6" class="tertiary" />
            </button>
          </li>
        </ul>
        <button type="button" class="btn btn-glass" @click="newCalendar"><Icon name="plus" :size="16" />{{ t('New calendar', 'Nuevo calendario') }}</button>
      </template>
      <template v-else>
        <label class="field"><span>{{ t('Name', 'Nombre') }}</span><input v-model="calForm.title" :placeholder="t('Routine', 'Rutina')" /></label>
        <div class="field"><span>{{ t('Colour', 'Color') }}</span>
          <div class="swatches"><button v-for="c in COLORS" :key="c" type="button" :class="{ on: calForm.color === c }" :style="{ background: `var(--${c})` }" :title="c" @click="calForm.color = c" /></div></div>
        <div class="field row-toggle"><span>{{ t('Private (only AIs allowed to see private notes)', 'Privado (solo las IA que pueden ver notas privadas)') }}</span><Toggle v-model="calForm.private" /></div>
        <p class="footnote secondary">{{ t('It lives as a note in me/calendars, so the AIs that see that branch see it too.', 'Vive como una nota en me/calendars, así que las IA que ven esa rama lo ven también.') }}</p>
      </template>
    </Sheet>

    <!-- Subscribe -->
    <Sheet v-model:open="subscribing" :title="t('Subscribe', 'Suscribirse')">
      <p class="footnote secondary pad">{{ t('A private link for Apple Calendar (or any calendar app). Whoever has it sees your calendars, private ones included, so keep it like a password. It refreshes on its own; the alerts come from Alfred, not from the calendar.', 'Un enlace privado para Calendario de Apple (o cualquier app de calendario). Quien lo tenga ve tus calendarios, también los privados, así que guárdalo como una contraseña. Se actualiza solo; los avisos te los da Alfred, no el calendario.') }}</p>
      <div v-if="hasGrade && !newFeed" class="field row-toggle pad">
        <span>{{ t('Include Grade in this link', 'Incluir Grade en este enlace') }}<small class="footnote tertiary block">{{ t('Leave off if you already subscribe to Grade’s own calendars.', 'Déjalo desactivado si ya estás suscrito a los calendarios propios de Grade.') }}</small></span>
        <Toggle v-model="includeGrade" />
      </div>
      <div v-if="newFeed" class="newfeed">
        <a class="btn btn-prominent" :href="newFeed.webcal">{{ t('Add to Calendar', 'Añadir a Calendario') }}</a>
        <div class="code"><pre>{{ newFeed.url }}</pre><button type="button" class="btn btn-plain small" @click="copy(newFeed.url)">{{ t('Copy', 'Copiar') }}</button></div>
        <p class="footnote tertiary">{{ t('Shown only now.', 'Solo se muestra ahora.') }}</p>
      </div>
      <button v-else type="button" class="btn btn-prominent" @click="createFeed">{{ t('Create a link', 'Crear un enlace') }}</button>
      <ul v-if="feeds.length" class="feeds">
        <li v-for="f in feeds" :key="f.id">
          <span><b>{{ f.name }}</b><span v-if="f.calendars?.includes('grade')" class="footnote secondary"> · Grade</span><span class="footnote secondary"> · {{ f.last_fetch ? t('last read', 'leído') + ' ' + new Date(f.last_fetch * 1000).toLocaleString(locale) : t('never read', 'sin leer aún') }}</span></span>
          <button type="button" class="btn btn-plain small danger" @click="revokeFeed(f)">{{ t('Stop', 'Desactivar') }}</button>
        </li>
      </ul>
    </Sheet>
  </div>
</template>

<style scoped>
.cal { display: flex; flex-direction: column; min-height: 100dvh; padding: 18px 22px 40px; gap: 10px; }
.cal-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.week-label { font-size: 15px; color: var(--label-2); font-weight: 500; }
.nav { display: flex; gap: 6px; align-items: center; margin-left: auto; }
.icon-btn { width: 34px; height: 34px; }
.btn.small { height: 32px; padding: 0 13px; font-size: 14px; gap: 6px; }
.legend { display: flex; gap: 14px; flex-wrap: wrap; font-size: 13px; }
.leg { display: inline-flex; align-items: center; gap: 6px; }
.leg i { width: 9px; height: 9px; border-radius: 50%; }
.centre { flex: 1; display: grid; place-items: center; }
.empty { display: flex; flex-direction: column; gap: 10px; max-width: 420px; margin: 60px auto; text-align: center; }
.pad { margin: 0 0 12px; }

.week { display: flex; flex-direction: column; border-radius: 16px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.days-head, .allday { display: grid; grid-template-columns: 52px repeat(7, 1fr); border-bottom: 0.5px solid var(--separator); }
.day-name { display: flex; align-items: baseline; justify-content: center; gap: 6px; padding: 9px 0; font-size: 13px; color: var(--label-2); text-transform: capitalize; }
.day-name b { font-size: 17px; color: var(--label); font-weight: 600; }
.day-name.today b { color: #fff; background: var(--red); border-radius: 999px; min-width: 26px; padding: 1px 7px; text-align: center; }
.allday .gutter { display: grid; place-items: center; font-size: 10px; line-height: 1.15; text-align: center; padding: 0 4px; }
.allday-col { display: flex; flex-direction: column; gap: 3px; padding: 4px 3px; border-left: 0.5px solid var(--separator); min-width: 0; }
.chip-ev { text-align: left; padding: 2px 7px; border-radius: 6px; font-size: 12px; font-weight: 600; color: var(--label); background: color-mix(in srgb, var(--c) 22%, var(--cell)); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chip-due { display: flex; align-items: center; gap: 4px; padding: 1px 6px; font-size: 11.5px; color: var(--label-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: default; }
.grid { position: relative; display: grid; grid-template-columns: 52px repeat(7, 1fr); overflow: hidden; }
.gutter { position: relative; }
.hour { position: absolute; right: 8px; transform: translateY(-50%); font-size: 11px; color: var(--label-3); font-variant-numeric: tabular-nums; }
.hour:first-child { transform: none; }
.col { position: relative; border-left: 0.5px solid var(--separator); }
.col.today { background: color-mix(in srgb, var(--accent) 4%, transparent); }
.line { position: absolute; left: 0; right: 0; border-top: 0.5px solid var(--separator); opacity: 0.6; pointer-events: none; }
.now { position: absolute; left: 0; right: 0; border-top: 2px solid var(--red); z-index: 2; pointer-events: none; }
.now::before { content: ''; position: absolute; left: -4px; top: -5px; width: 8px; height: 8px; border-radius: 50%; background: var(--red); }
.ev { position: absolute; display: flex; flex-direction: column; gap: 1px; padding: 3px 6px; border-radius: 7px; text-align: left; overflow: hidden;
  background: color-mix(in srgb, var(--c) 20%, var(--cell)); border-left: 3px solid var(--c); color: var(--label); z-index: 1; }
.ev:hover { background: color-mix(in srgb, var(--c) 30%, var(--cell)); }
.ev[style*="z-index: 2"], .ev[style*="z-index: 3"] { box-shadow: 0 0 0 1.5px var(--cell); }
.ev.clash { outline: 1.5px solid var(--red); outline-offset: -1.5px; }
.ev-title { font-size: 12px; font-weight: 600; line-height: 1.25; overflow: hidden; text-overflow: ellipsis; }
.ev-time { font-size: 11px; color: var(--label-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ev.short { flex-direction: row; gap: 6px; align-items: center; padding-top: 1px; }
.ev.short .ev-title { white-space: nowrap; flex: 0 1 auto; min-width: 0; }
.ev.short .ev-time { flex: 1 1 0; min-width: 0; }

.agenda { display: none; flex-direction: column; gap: 16px; }
.ag-day h2 { font-size: 15px; font-weight: 700; margin-bottom: 6px; }
.ag-day.today h2 { color: var(--red); }
.ag-ev { display: flex; gap: 10px; width: 100%; padding: 9px 12px; margin-bottom: 5px; border-radius: 12px; text-align: left; color: var(--label);
  background: color-mix(in srgb, var(--c) 14%, var(--cell)); border-left: 3px solid var(--c); }
.ag-ev.clash { box-shadow: inset 0 0 0 1.5px var(--red); }
.ag-time { flex: none; width: 92px; font-size: 13px; color: var(--label-2); font-variant-numeric: tabular-nums; }
.ag-title { font-size: 15px; font-weight: 500; }
.ag-due { display: flex; align-items: center; gap: 5px; color: var(--label-2); padding: 2px 4px; }

.ev-detail { display: flex; flex-direction: column; gap: 8px; padding: 4px 4px 14px; font-size: 15px; }
.ev-when { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.ev-when i { width: 10px; height: 10px; border-radius: 50%; flex: none; }
.ev-detail .notes { white-space: pre-wrap; }
.ev-actions { display: flex; gap: 8px; }
.danger { color: var(--red); }
.field { display: flex; flex-direction: column; gap: 7px; margin: 0 0 14px; }
.field > span { font-size: 13px; font-weight: 600; color: var(--label-2); padding: 0 4px; }
.field input, .field textarea, .field select { width: 100%; padding: 10px 13px; border: 0; border-radius: 12px; background: var(--cell); font: inherit; font-size: 15px; color: var(--label); outline: none; box-shadow: 0 0 0 0.5px var(--separator); }
.row-toggle { flex-direction: row; align-items: center; justify-content: space-between; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.days { display: flex; gap: 6px; }
.days button { width: 36px; height: 36px; border-radius: 50%; background: var(--fill-3); font-weight: 600; color: var(--label); }
.days button.on { background: var(--accent); color: #fff; }
.newfeed { display: flex; flex-direction: column; gap: 10px; }
.code { display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 12px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); }
.code pre { flex: 1; min-width: 0; overflow-x: auto; font: 12px ui-monospace, "SF Mono", Menlo, monospace; }
.cal-list { list-style: none; margin: 0 0 14px; padding: 0; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.cal-list li + li { border-top: 0.5px solid var(--separator); }
.cal-list button { display: flex; align-items: center; gap: 10px; width: 100%; padding: 12px 14px; text-align: left; color: var(--label); }
.cal-list button:disabled { opacity: 0.6; }
.cal-list i { width: 12px; height: 12px; border-radius: 50%; flex: none; }
.cl-title { flex: 1; font-size: 15px; font-weight: 500; }
.lock-i { margin-left: 5px; color: var(--orange); vertical-align: -1px; }
.swatches { display: flex; gap: 10px; flex-wrap: wrap; }
.swatches button { width: 30px; height: 30px; border-radius: 50%; box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.08); }
.swatches button.on { box-shadow: 0 0 0 2px var(--bg-elevated), 0 0 0 4px var(--label); }
.feeds { list-style: none; margin: 16px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.feeds li { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 14px; }
.block { display: block; margin-top: 2px; font-weight: 400; }

@media (max-width: 820px) {
  .cal { padding: 0 16px calc(100px + env(safe-area-inset-bottom)); }
  /* The title and the week stay on top while the agenda scrolls. */
  .cal-head {
    position: sticky; top: 0; z-index: 4;
    display: grid; grid-template-columns: 1fr auto auto auto; gap: 10px 8px;
    margin: 0 -16px; padding: calc(16px + env(safe-area-inset-top)) 16px 10px;
    background: color-mix(in srgb, var(--bg) 86%, transparent);
    -webkit-backdrop-filter: blur(20px); backdrop-filter: blur(20px);
  }
  .cal-head h1 { order: 1; font-size: 28px; line-height: 36px; }
  .cal-head > .btn { order: 1; width: 38px; height: 38px; min-height: 0; padding: 0; }
  .cal-head > .btn span { display: none; }
  .cal-head > .icon-btn { order: 1; width: 38px; height: 38px; }
  .week-label { order: 2; align-self: center; }
  .nav { order: 2; grid-column: 2 / -1; justify-self: end; }
  .legend { flex-wrap: nowrap; overflow-x: auto; white-space: nowrap; margin: 0 -16px; padding: 2px 16px; scrollbar-width: none; }
  .legend::-webkit-scrollbar { display: none; }
  .ag-day { scroll-margin-top: calc(118px + env(safe-area-inset-top)); }
  .ag-ev { padding: 11px 12px; }
  .days { justify-content: space-between; }
  .days button { width: 40px; height: 40px; }
  .week { display: none; }
  .agenda { display: flex; }
}
</style>
