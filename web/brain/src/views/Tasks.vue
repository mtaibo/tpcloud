<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import { ask, toast } from '@ui/dialog.js'
import { locale, t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { tintOf } from '../colors.js'
import { render } from '../markdown.js'
import { openNote, route } from '../router.js'
import { refreshStatus } from '../state.js'

const loading = ref(true)
const error = ref('')
const data = ref({ tasks: [], inbox: [], counts: { todo: 0, doing: 0, done: 0, cancelled: 0, open: 0, inbox: 0 }, projects: [] })

const tab = ref(route.query?.tab === 'inbox' ? 'inbox' : route.query?.tab === 'done' ? 'done' : 'open')
const selectedProject = ref(route.query?.project || 'all')
const query = ref('')
const grouped = ref(true)
const expanded = reactive(new Set(route.query?.open ? [route.query.open] : []))
const busyPath = ref('')

// Quick capture into tasks/inbox/
const captureText = ref('')
const capturing = ref(false)

// Task editor / creation sheet
const sheetOpen = ref(false)
const saving = ref(false)
const form = reactive({
  path: '',
  version: '',
  inbox_note: '',
  title: '',
  project: '',
  priority: 'normal',
  state: 'todo',
  due: '',
  summary: '',
  body: '',
})

const tabOptions = computed(() => {
  const c = data.value.counts || {}
  return [
    { value: 'open', label: `${t('Pending', 'Pendientes')} (${c.open || 0})` },
    { value: 'inbox', label: `${t('AI Inbox', 'Inbox IA')} (${c.inbox || 0})` },
    { value: 'done', label: `${t('Done', 'Hechas')} (${(c.done || 0) + (c.cancelled || 0)})` },
  ]
})

const priorityOptions = computed(() => [
  { value: 'urgent', label: t('Urgent', 'Urgente') },
  { value: 'high', label: t('High', 'Alta') },
  { value: 'normal', label: t('Normal', 'Normal') },
  { value: 'low', label: t('Low', 'Baja') },
])

const stateOptions = computed(() => [
  { value: 'todo', label: t('To do', 'Pendiente') },
  { value: 'doing', label: t('In progress', 'En curso') },
  { value: 'done', label: t('Done', 'Hecha') },
])

const PRIORITY_META = {
  urgent: { label: ['Urgent', 'Urgente'], tint: 'red' },
  high: { label: ['High', 'Alta'], tint: 'orange' },
  normal: { label: ['Normal', 'Normal'], tint: 'purple' },
  low: { label: ['Low', 'Baja'], tint: 'gray' },
}

const projectGroups = computed(() => {
  const list = data.value.projects || []
  const byKind = {
    projects: { label: t('Projects', 'Proyectos'), items: [] },
    udc: { label: t('University', 'Universidad'), items: [] },
    me: { label: t('Personal', 'Personal'), items: [] },
    topics: { label: t('Topics', 'Temas'), items: [] },
  }
  for (const p of list) {
    if (byKind[p.kind]) byKind[p.kind].items.push(p)
  }
  return Object.values(byKind).filter(g => g.items.length)
})

const tasksInTab = computed(() => {
  const all = data.value.tasks || []
  if (tab.value === 'done') return all.filter(x => x.state === 'done' || x.state === 'cancelled')
  return all.filter(x => x.state === 'todo' || x.state === 'doing')
})

const projectFilters = computed(() => {
  const map = new Map()
  let unlinked = 0
  for (const item of tasksInTab.value) {
    if (!item.project) {
      unlinked += 1
      continue
    }
    const existing = map.get(item.project)
    if (existing) existing.count += 1
    else map.set(item.project, { id: item.project, title: item.project_title || item.project.split('/').pop(), count: 1, tint: tintOf(`${item.project}/x`) })
  }
  const list = [...map.values()].sort((a, b) => b.count - a.count || a.title.localeCompare(b.title))
  if (unlinked) list.push({ id: '_none', title: t('General', 'General'), count: unlinked, tint: 'gray' })
  return list
})

const filteredTasks = computed(() => {
  const q = query.value.trim().toLowerCase()
  return tasksInTab.value.filter(item => {
    if (selectedProject.value === '_none' && item.project) return false
    if (selectedProject.value !== 'all' && selectedProject.value !== '_none' && item.project !== selectedProject.value) return false
    if (!q) return true
    return (
      item.title.toLowerCase().includes(q)
      || (item.summary || '').toLowerCase().includes(q)
      || (item.project_title || '').toLowerCase().includes(q)
      || (item.body || '').toLowerCase().includes(q)
    )
  })
})

const groupedTasks = computed(() => {
  const map = new Map()
  for (const item of filteredTasks.value) {
    const key = item.project || '_none'
    if (!map.has(key)) {
      map.set(key, {
        id: key,
        title: item.project ? (item.project_title || item.project.split('/').pop()) : t('General', 'General'),
        note: item.project_note || null,
        tint: item.project ? tintOf(`${item.project}/x`) : 'gray',
        items: [],
      })
    }
    map.get(key).items.push(item)
  }
  return [...map.values()]
})

function daysTo(day) {
  const ms = new Date(`${day}T23:59:59`).getTime() - Date.now()
  return Math.ceil(ms / 86400000)
}
function dueLabel(day) {
  const n = daysTo(day)
  if (n < 0) return t('overdue', 'vencida')
  if (n === 0) return t('today', 'hoy')
  if (n === 1) return t('tomorrow', 'mañana')
  const fmt = new Intl.DateTimeFormat(locale(), { day: 'numeric', month: 'short' }).format(new Date(`${day}T12:00`))
  return n <= 7 ? `${fmt} · ${t(`in ${n}d`, `en ${n}d`)}` : fmt
}
function dueTint(day) {
  const n = daysTo(day)
  return n <= 1 ? 'red' : n <= 5 ? 'orange' : 'green'
}

async function load() {
  try {
    data.value = await get('/tasks')
    error.value = ''
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function submitCapture() {
  const text = captureText.value.trim()
  if (!text || capturing.value) return
  capturing.value = true
  try {
    await send('POST', '/tasks/inbox', { text })
    captureText.value = ''
    toast(t('Saved to the AI task inbox', 'Guardado en el Inbox IA de tareas'))
    await Promise.all([load(), refreshStatus()])
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    capturing.value = false
  }
}

function onCaptureKey(e) {
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault()
    submitCapture()
  }
}

async function toggleDone(task) {
  if (busyPath.value) return
  busyPath.value = task.path
  const next = task.state === 'done' ? 'todo' : 'done'
  try {
    await send('PATCH', '/tasks', { path: task.path, state: next, version: task.version })
    toast(next === 'done' ? t('Task completed', 'Tarea completada') : t('Reopened', 'Reabierta'))
    await Promise.all([load(), refreshStatus()])
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busyPath.value = ''
  }
}

async function toggleDoing(task) {
  if (busyPath.value) return
  busyPath.value = task.path
  const next = task.state === 'doing' ? 'todo' : 'doing'
  try {
    await send('PATCH', '/tasks', { path: task.path, state: next, version: task.version })
    await Promise.all([load(), refreshStatus()])
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busyPath.value = ''
  }
}

function toggleExpand(path) {
  if (expanded.has(path)) expanded.delete(path)
  else expanded.add(path)
}

function openNew(fromCapture = null) {
  form.path = ''
  form.version = ''
  form.inbox_note = fromCapture?.path || ''
  form.title = fromCapture?.title || ''
  form.project = selectedProject.value !== 'all' && selectedProject.value !== '_none' ? selectedProject.value : ''
  form.priority = 'normal'
  form.state = 'todo'
  form.due = ''
  form.summary = fromCapture?.summary || ''
  form.body = fromCapture?.body || ''
  sheetOpen.value = true
}

function openEdit(task) {
  form.path = task.path
  form.version = task.version
  form.inbox_note = ''
  form.title = task.title
  form.project = task.project || ''
  form.priority = task.priority || 'normal'
  form.state = task.state === 'cancelled' ? 'done' : (task.state || 'todo')
  form.due = task.due || ''
  form.summary = task.summary || ''
  form.body = task.body || ''
  sheetOpen.value = true
}

async function saveForm() {
  if (!form.title.trim() || saving.value) return
  saving.value = true
  try {
    if (form.path) {
      await send('PATCH', '/tasks', {
        path: form.path,
        version: form.version,
        title: form.title.trim(),
        project: form.project || null,
        priority: form.priority,
        state: form.state,
        due: form.due || null,
        summary: form.summary.trim(),
        body: form.body,
      })
      toast(t('Task updated', 'Tarea actualizada'))
    } else {
      await send('POST', '/tasks', {
        title: form.title.trim(),
        project: form.project || null,
        priority: form.priority,
        state: form.state,
        due: form.due || null,
        summary: form.summary.trim() || null,
        body: form.body,
        inbox_note: form.inbox_note || null,
      })
      toast(form.inbox_note ? t('Converted into a task', 'Convertida en tarea') : t('Task created', 'Tarea creada'))
    }
    sheetOpen.value = false
    await Promise.all([load(), refreshStatus()])
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    saving.value = false
  }
}

async function removeNote(item, isInbox = false) {
  const ok = await ask({
    title: isInbox ? t('Delete capture?', '¿Borrar captura?') : t('Delete task?', '¿Borrar tarea?'),
    message: t('It stays in git history and can be restored from Notes.', 'Se conserva en el historial git y se puede restaurar.'),
    confirm: t('Delete', 'Borrar'),
    destructive: true,
  })
  if (!ok) return
  try {
    await send('DELETE', `/note?path=${encodeURIComponent(item.path)}&version=${encodeURIComponent(item.version)}`)
    expanded.delete(item.path)
    toast(t('Deleted', 'Borrada'))
    await Promise.all([load(), refreshStatus()])
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function copyAiPrompt() {
  const prompt = t(
    'Review the raw captures in `tasks/inbox/` of my Brain (call `tasks`), turn each one into a well-explained task in `tasks/` with `save_task` linked to the right project/branch (and set priority/due only if clear), and remove the processed capture with `inbox_note`.',
    'Revisa las capturas pendientes en `tasks/inbox/` de mi Brain (usa `tasks`), convierte cada una en una tarea bien explicada en `tasks/` con `save_task` enlazada a su proyecto/rama correspondiente (pon prioridad y fecha solo si procede) y elimina la captura procesada con `inbox_note`.'
  )
  try {
    await navigator.clipboard.writeText(prompt)
    toast(t('Prompt copied for any AI', 'Prompt copiado para cualquier IA'))
  } catch {
    toast(prompt)
  }
}

function onBodyClick(e) {
  const a = e.target.closest('a[data-note]')
  if (!a) return
  e.preventDefault()
  const refNote = decodeURIComponent(a.getAttribute('data-note') || '')
  if (refNote) openNote(refNote)
}

watch(tab, () => {
  selectedProject.value = 'all'
})

onMounted(load)
</script>

<template>
  <div class="tasks-page">
    <header class="head">
      <div>
        <h1 class="large-title">{{ t('Tasks', 'Tareas') }}</h1>
        <p class="subheadline secondary">
          {{ t('Actionable reminders linked to your projects, plus a raw inbox for AIs to sort.', 'Recordatorios y tareas enlazadas a tus proyectos, más un inbox libre para que una IA las organice.') }}
        </p>
      </div>
      <button type="button" class="btn btn-prominent add-btn" @click="openNew()">
        <Icon name="plus" :size="18" :weight="2.4" />
        <span>{{ t('New task', 'Nueva tarea') }}</span>
      </button>
    </header>

    <!-- Quick capture bar -> tasks/inbox/ -->
    <section class="capture card">
      <div class="cap-top">
        <span class="cap-badge"><Icon name="tray" :size="15" :weight="2.1" />{{ t('Quick capture → AI Inbox', 'Captura rápida → Inbox IA') }}</span>
        <button
          v-if="data.counts.inbox"
          type="button"
          class="cap-waiting"
          @click="tab = 'inbox'"
        >
          {{ t(`${data.counts.inbox} waiting for AI`, `${data.counts.inbox} sin procesar por IA`) }}
          <Icon name="chevron-right" :size="13" :weight="2.2" />
        </button>
      </div>
      <div class="cap-row">
        <textarea
          v-model="captureText"
          rows="2"
          :placeholder="t('Write anything quickly in plain text… an AI will later turn it into a proper task linked to the right project.', 'Escribe algo rápido en texto libre… luego una IA lo procesará y lo meterá bien como tarea en su proyecto.')"
          @keydown="onCaptureKey"
        />
        <button
          type="button"
          class="btn btn-prominent cap-send"
          :disabled="!captureText.trim() || capturing"
          @click="submitCapture"
        >
          <Spinner v-if="capturing" :size="16" style="color: #fff" />
          <template v-else>{{ t('Add to inbox', 'Al inbox') }}</template>
        </button>
      </div>
      <p class="cap-hint">{{ t('Saved in tasks/inbox/ · Press ⌘+Enter to save fast', 'Se guarda en tasks/inbox/ · Pulsa ⌘+Enter para guardar rápido') }}</p>
    </section>

    <!-- Tabs -->
    <div class="bar">
      <Segmented v-model="tab" :options="tabOptions" class="seg" />
    </div>

    <p v-if="error" class="callout danger">{{ error }}</p>
    <div v-if="loading" class="loading"><Spinner :size="24" /></div>

    <!-- INBOX TAB -->
    <section v-else-if="tab === 'inbox'" class="inbox-view">
      <div class="inbox-banner">
        <div class="ib-text">
          <h2>{{ t('Waiting for an AI to process', 'Pendiente de procesar por una IA') }}</h2>
          <p>
            {{ t(
              'Anything you write here lives in tasks/inbox/ as plain Markdown. Any AI connected to Brain sees it automatically in overview/tasks and turns it into a well-explained task linked to its project.',
              'Todo lo que escribes aquí vive en tasks/inbox/ como texto plano. Cualquier IA conectada a Brain lo ve al instante en overview/tasks y lo convierte en una tarea bien explicada enlazada a su proyecto.'
            ) }}
          </p>
        </div>
        <button type="button" class="btn btn-bordered small copy-btn" @click="copyAiPrompt">
          <Icon name="copy" :size="15" :weight="2" />
          <span>{{ t('Copy AI prompt', 'Copiar prompt para IA') }}</span>
        </button>
      </div>

      <div v-if="!data.inbox.length" class="empty">
        <Icon name="tray" :size="40" />
        <p>{{ t('Task inbox is empty. Everything has been processed.', 'El inbox de tareas está vacío. Todo está procesado.') }}</p>
      </div>

      <article v-for="cap in data.inbox" :key="cap.path" class="card inbox-card">
        <div class="ic-head">
          <span class="ic-dot" />
          <h3>{{ cap.title }}</h3>
          <span class="ic-date">{{ cap.created || cap.updated }}</span>
        </div>
        <p class="ic-body">{{ cap.body || cap.summary }}</p>
        <div class="ic-actions">
          <button type="button" class="btn btn-bordered small" @click="openNew(cap)">
            <Icon name="check-circle" :size="14" :weight="2.1" />
            <span>{{ t('Convert to task', 'Convertir a tarea') }}</span>
          </button>
          <button type="button" class="btn btn-plain small" @click="openNote(cap.path)">
            {{ t('Open note', 'Abrir nota') }}
          </button>
          <button type="button" class="btn btn-plain small danger" @click="removeNote(cap, true)">
            {{ t('Delete', 'Borrar') }}
          </button>
        </div>
      </article>
    </section>

    <!-- TASKS TAB (open / done) -->
    <section v-else class="tasks-view">
      <!-- Project filter pills + search/group controls -->
      <div class="controls">
        <div class="chips">
          <button
            type="button"
            class="chip"
            :class="{ active: selectedProject === 'all' }"
            @click="selectedProject = 'all'"
          >
            {{ t('All', 'Todas') }}
            <small>{{ tasksInTab.length }}</small>
          </button>
          <button
            v-for="p in projectFilters"
            :key="p.id"
            type="button"
            class="chip"
            :class="{ active: selectedProject === p.id }"
            @click="selectedProject = p.id"
          >
            <i :style="{ background: `var(--${p.tint})` }" />
            <span>{{ p.title }}</span>
            <small>{{ p.count }}</small>
          </button>
        </div>

        <div class="sub-controls">
          <label class="filter-search">
            <Icon name="magnifyingglass" :size="15" :weight="2.1" class="tertiary" />
            <input v-model="query" type="search" :placeholder="t('Filter tasks…', 'Filtrar tareas…')" />
          </label>
          <button
            type="button"
            class="group-toggle"
            :class="{ active: grouped }"
            @click="grouped = !grouped"
          >
            <Icon :name="grouped ? 'folder' : 'list'" :size="15" :weight="2" />
            <span>{{ grouped ? t('By project', 'Por proyecto') : t('Flat list', 'Lista única') }}</span>
          </button>
        </div>
      </div>

      <div v-if="!filteredTasks.length" class="empty">
        <Icon name="check-circle" :size="40" />
        <p v-if="tab === 'open'">{{ t('Nothing pending here. Enjoy the calm.', 'No hay nada pendiente aquí.') }}</p>
        <p v-else>{{ t('No completed tasks yet.', 'Aún no hay tareas completadas.') }}</p>
      </div>

      <!-- Grouped by project -->
      <template v-else-if="grouped && selectedProject === 'all'">
        <div v-for="grp in groupedTasks" :key="grp.id" class="group-block">
          <div class="group-head">
            <i :style="{ background: `var(--${grp.tint})` }" />
            <h2>{{ grp.title }}</h2>
            <span class="group-count">{{ grp.items.length }}</span>
            <button v-if="grp.note" type="button" class="group-link" @click="openNote(grp.note)">
              {{ t('Open project', 'Abrir proyecto') }}
              <Icon name="chevron-right" :size="13" :weight="2.2" />
            </button>
          </div>

          <div class="task-list card">
            <div v-for="task in grp.items" :key="task.path" class="task-row" :class="{ isDone: task.state === 'done', isOpen: expanded.has(task.path) }">
              <div class="task-main">
                <button
                  type="button"
                  class="check"
                  :class="[task.priority, { checked: task.state === 'done' }]"
                  :disabled="busyPath === task.path"
                  :aria-label="task.state === 'done' ? t('Reopen task', 'Reabrir tarea') : t('Complete task', 'Completar tarea')"
                  @click.stop="toggleDone(task)"
                >
                  <Icon v-if="task.state === 'done'" name="checkmark" :size="13" :weight="3" />
                </button>

                <button type="button" class="task-content" @click="toggleExpand(task.path)">
                  <div class="task-title-line">
                    <span class="task-title">{{ task.title }}</span>
                    <span v-if="task.state === 'doing'" class="tag-pill doing">{{ t('In progress', 'En curso') }}</span>
                    <span v-if="task.priority === 'urgent' || task.priority === 'high'" class="tag-pill" :class="PRIORITY_META[task.priority].tint">
                      {{ t(...PRIORITY_META[task.priority].label) }}
                    </span>
                    <span v-if="task.due" class="tag-pill" :class="task.state === 'done' ? 'gray' : dueTint(task.due)">
                      <Icon name="calendar" :size="11" :weight="2.2" />
                      {{ dueLabel(task.due) }}
                    </span>
                  </div>
                  <p v-if="task.summary" class="task-summary">{{ task.summary }}</p>
                </button>

                <button type="button" class="expand-btn" @click="toggleExpand(task.path)">
                  <Icon :name="expanded.has(task.path) ? 'chevron-up' : 'chevron-down'" :size="15" :weight="2.2" />
                </button>
              </div>

              <div v-if="expanded.has(task.path)" class="task-detail">
                <div class="md" v-html="render(task.body || task.summary || '')" @click="onBodyClick" />
                <div class="detail-actions">
                  <button v-if="task.state !== 'done'" type="button" class="btn btn-bordered small" @click="toggleDoing(task)">
                    {{ task.state === 'doing' ? t('Move to pending', 'Pasar a pendiente') : t('Mark in progress', 'Marcar en curso') }}
                  </button>
                  <button type="button" class="btn btn-bordered small" @click="openEdit(task)">
                    <Icon name="pencil" :size="13" :weight="2" />
                    <span>{{ t('Edit', 'Editar') }}</span>
                  </button>
                  <button type="button" class="btn btn-plain small" @click="openNote(task.path)">
                    {{ t('Open note', 'Abrir nota') }}
                  </button>
                  <button v-if="task.project_note" type="button" class="btn btn-plain small" @click="openNote(task.project_note)">
                    {{ task.project_title }}
                  </button>
                  <button type="button" class="btn btn-plain small danger" @click="removeNote(task)">
                    {{ t('Delete', 'Borrar') }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- Flat list (when ungrouped or filtered to a single project) -->
      <div v-else class="task-list card">
        <div v-for="task in filteredTasks" :key="task.path" class="task-row" :class="{ isDone: task.state === 'done', isOpen: expanded.has(task.path) }">
          <div class="task-main">
            <button
              type="button"
              class="check"
              :class="[task.priority, { checked: task.state === 'done' }]"
              :disabled="busyPath === task.path"
              :aria-label="task.state === 'done' ? t('Reopen task', 'Reabrir tarea') : t('Complete task', 'Completar tarea')"
              @click.stop="toggleDone(task)"
            >
              <Icon v-if="task.state === 'done'" name="checkmark" :size="13" :weight="3" />
            </button>

            <button type="button" class="task-content" @click="toggleExpand(task.path)">
              <div class="task-title-line">
                <span class="task-title">{{ task.title }}</span>
                <span v-if="task.state === 'doing'" class="tag-pill doing">{{ t('In progress', 'En curso') }}</span>
                <span v-if="task.priority === 'urgent' || task.priority === 'high'" class="tag-pill" :class="PRIORITY_META[task.priority].tint">
                  {{ t(...PRIORITY_META[task.priority].label) }}
                </span>
                <span v-if="task.due" class="tag-pill" :class="task.state === 'done' ? 'gray' : dueTint(task.due)">
                  <Icon name="calendar" :size="11" :weight="2.2" />
                  {{ dueLabel(task.due) }}
                </span>
                <span
                  v-if="task.project"
                  class="proj-pill"
                  @click.stop="task.project_note && openNote(task.project_note)"
                >
                  <i :style="{ background: `var(--${tintOf(task.project + '/x')})` }" />
                  {{ task.project_title || task.project }}
                </span>
              </div>
              <p v-if="task.summary" class="task-summary">{{ task.summary }}</p>
            </button>

            <button type="button" class="expand-btn" @click="toggleExpand(task.path)">
              <Icon :name="expanded.has(task.path) ? 'chevron-up' : 'chevron-down'" :size="15" :weight="2.2" />
            </button>
          </div>

          <div v-if="expanded.has(task.path)" class="task-detail">
            <div class="md" v-html="render(task.body || task.summary || '')" @click="onBodyClick" />
            <div class="detail-actions">
              <button v-if="task.state !== 'done'" type="button" class="btn btn-bordered small" @click="toggleDoing(task)">
                {{ task.state === 'doing' ? t('Move to pending', 'Pasar a pendiente') : t('Mark in progress', 'Marcar en curso') }}
              </button>
              <button type="button" class="btn btn-bordered small" @click="openEdit(task)">
                <Icon name="pencil" :size="13" :weight="2" />
                <span>{{ t('Edit', 'Editar') }}</span>
              </button>
              <button type="button" class="btn btn-plain small" @click="openNote(task.path)">
                {{ t('Open note', 'Abrir nota') }}
              </button>
              <button v-if="task.project_note" type="button" class="btn btn-plain small" @click="openNote(task.project_note)">
                {{ task.project_title }}
              </button>
              <button type="button" class="btn btn-plain small danger" @click="removeNote(task)">
                {{ t('Delete', 'Borrar') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Create / Edit Task Sheet -->
    <Sheet
      v-model:open="sheetOpen"
      :title="form.path ? t('Edit task', 'Editar tarea') : (form.inbox_note ? t('Convert to task', 'Convertir a tarea') : t('New task', 'Nueva tarea'))"
      :confirmable="true"
      :can-confirm="!!form.title.trim()"
      :busy="saving"
      @confirm="saveForm"
    >
      <div class="form">
        <label class="field">
          <span>{{ t('Title', 'Título') }}</span>
          <input v-model="form.title" type="text" :placeholder="t('What needs to be done?', '¿Qué hay que hacer?')" />
        </label>

        <div class="field-grid">
          <label class="field">
            <span>{{ t('Project / Area', 'Proyecto / Área') }}</span>
            <select v-model="form.project">
              <option value="">{{ t('None (general)', 'Ninguno (general)') }}</option>
              <optgroup v-for="g in projectGroups" :key="g.label" :label="g.label">
                <option v-for="p in g.items" :key="p.id" :value="p.id">{{ p.title }}</option>
              </optgroup>
            </select>
          </label>

          <label class="field">
            <span>{{ t('Due date', 'Fecha límite') }}</span>
            <div class="date-row">
              <input v-model="form.due" type="date" />
              <button v-if="form.due" type="button" class="clear-date" @click="form.due = ''"><Icon name="xmark" :size="14" :weight="2.4" /></button>
            </div>
          </label>
        </div>

        <div class="field">
          <span>{{ t('Priority', 'Prioridad') }}</span>
          <Segmented v-model="form.priority" :options="priorityOptions" />
        </div>

        <div class="field">
          <span>{{ t('State', 'Estado') }}</span>
          <Segmented v-model="form.state" :options="stateOptions" />
        </div>

        <label class="field">
          <span>{{ t('One-line summary', 'Resumen en una línea') }}</span>
          <input v-model="form.summary" type="text" :placeholder="t('Short summary shown in the list', 'Resumen breve para la lista')" />
        </label>

        <label class="field">
          <span>{{ t('Details (Markdown)', 'Explicación detallada (Markdown)') }}</span>
          <textarea v-model="form.body" rows="6" :placeholder="t('Context, files, criteria, links…', 'Contexto, archivos implicados, pasos, enlaces…')" />
        </label>
      </div>
    </Sheet>
  </div>
</template>

<style scoped>
.tasks-page { max-width: 980px; margin: 0 auto; padding: 34px 24px 80px; }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
.head .subheadline { margin-top: 4px; max-width: 620px; }
.add-btn { height: 40px; padding: 0 16px; font-size: 14.5px; display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; }

.card { background: var(--cell); border-radius: 22px; box-shadow: 0 0 0 0.5px var(--separator); }

/* Quick capture */
.capture { padding: 14px 16px 12px; margin-bottom: 18px; }
.cap-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.cap-badge { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 700; color: var(--accent); }
.cap-waiting { display: inline-flex; align-items: center; gap: 3px; font-size: 12.5px; font-weight: 600; color: var(--orange); background: color-mix(in srgb, var(--orange) 13%, transparent); padding: 4px 10px; border-radius: 999px; }
.cap-row { display: flex; gap: 10px; align-items: flex-end; }
.cap-row textarea { flex: 1; min-width: 0; resize: vertical; min-height: 46px; padding: 10px 13px; border-radius: 14px; border: 0; background: var(--fill-4); color: var(--label); font: inherit; font-size: 15px; line-height: 1.38; outline: none; }
.cap-row textarea:focus { box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 45%, transparent); }
.cap-send { height: 42px; padding: 0 16px; font-size: 14px; flex-shrink: 0; }
.cap-hint { margin-top: 7px; font-size: 12px; color: var(--label-3); }

/* Tabs */
.bar { margin-bottom: 18px; }
.seg { max-width: 480px; }
.loading { display: grid; place-items: center; padding: 54px; }

/* Filters */
.controls { display: flex; flex-direction: column; gap: 10px; margin-bottom: 18px; }
.chips { display: flex; gap: 7px; flex-wrap: wrap; }
.chip { display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 12px; border-radius: 999px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); font-size: 13px; font-weight: 500; color: var(--label); transition: background 0.15s; }
.chip:hover { background: var(--fill-4); }
.chip.active { background: var(--accent); color: #fff; box-shadow: none; }
.chip.active small { color: rgba(255, 255, 255, 0.85); }
.chip.active i { background: #fff !important; }
.chip i { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.chip small { font-size: 11.5px; color: var(--label-3); font-weight: 600; }

.sub-controls { display: flex; align-items: center; gap: 10px; }
.filter-search { flex: 1; display: flex; align-items: center; gap: 8px; height: 36px; padding: 0 12px; border-radius: 11px; background: var(--fill-4); }
.filter-search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 14px; color: var(--label); outline: none; }
.group-toggle { display: inline-flex; align-items: center; gap: 6px; height: 36px; padding: 0 12px; border-radius: 11px; background: var(--fill-4); font-size: 13px; font-weight: 600; color: var(--label-2); flex-shrink: 0; }
.group-toggle.active { color: var(--accent); background: color-mix(in srgb, var(--accent) 12%, transparent); }

/* Groups */
.group-block { margin-bottom: 20px; }
.group-head { display: flex; align-items: center; gap: 8px; padding: 0 6px 8px; }
.group-head i { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
.group-head h2 { font-size: 15px; font-weight: 700; letter-spacing: -0.2px; }
.group-count { font-size: 12.5px; font-weight: 600; color: var(--label-3); }
.group-link { margin-left: auto; display: inline-flex; align-items: center; gap: 2px; font-size: 12.5px; font-weight: 600; color: var(--accent); }

/* Task rows */
.task-list { overflow: hidden; }
.task-row + .task-row { border-top: 0.5px solid var(--separator); }
.task-main { display: flex; align-items: flex-start; gap: 12px; padding: 13px 16px; }
.task-row.isDone .task-title { text-decoration: line-through; color: var(--label-3); }
.task-row.isDone .task-summary { color: var(--label-3); }

.check {
  width: 22px; height: 22px; margin-top: 1px; border-radius: 50%; flex-shrink: 0;
  border: 2px solid var(--accent); background: transparent; color: #fff;
  display: grid; place-items: center; transition: transform 0.15s, background 0.15s, border-color 0.15s;
}
.check:active { transform: scale(0.9); }
.check.urgent { border-color: var(--red); }
.check.high { border-color: var(--orange); }
.check.low { border-color: var(--label-3); }
.check.checked { background: var(--green); border-color: var(--green); }

.task-content { flex: 1; min-width: 0; text-align: left; color: var(--label); display: flex; flex-direction: column; gap: 4px; }
.task-title-line { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.task-title { font-size: 15.5px; font-weight: 600; letter-spacing: -0.2px; }
.task-summary { font-size: 13.5px; color: var(--label-2); line-height: 1.38; }

.tag-pill {
  display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px;
  font-size: 11.5px; font-weight: 600;
}
.tag-pill.red { background: color-mix(in srgb, var(--red) 14%, transparent); color: var(--red); }
.tag-pill.orange { background: color-mix(in srgb, var(--orange) 15%, transparent); color: var(--orange); }
.tag-pill.green { background: color-mix(in srgb, var(--green) 14%, transparent); color: var(--green); }
.tag-pill.doing { background: color-mix(in srgb, var(--blue) 14%, transparent); color: var(--blue); }
.tag-pill.gray { background: var(--fill-3); color: var(--label-2); }

.proj-pill {
  display: inline-flex; align-items: center; gap: 5px; padding: 2px 8px; border-radius: 999px;
  background: var(--fill-4); font-size: 11.5px; font-weight: 600; color: var(--label-2);
}
.proj-pill:hover { background: var(--fill-3); color: var(--label); }
.proj-pill i { width: 7px; height: 7px; border-radius: 50%; }

.expand-btn { width: 28px; height: 28px; display: grid; place-items: center; border-radius: 8px; color: var(--label-3); flex-shrink: 0; }
.expand-btn:hover { background: var(--fill-4); color: var(--label); }

.task-detail { padding: 4px 16px 15px 50px; }
.md { font-size: 14px; line-height: 1.55; color: var(--label-2); }
.md :deep(h1), .md :deep(h2), .md :deep(h3) { font-size: 14.5px; font-weight: 700; color: var(--label); margin: 10px 0 4px; }
.md :deep(h1):first-child { display: none; }
.md :deep(p) { margin: 6px 0; }
.md :deep(ul), .md :deep(ol) { padding-left: 18px; margin: 6px 0; }
.md :deep(li) { margin: 3px 0; }
.md :deep(code) { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 12.5px; background: var(--fill-4); padding: 1px 5px; border-radius: 5px; color: var(--label); }
.md :deep(a) { color: var(--accent); text-decoration: none; font-weight: 500; }
.md :deep(a:hover) { text-decoration: underline; }

.detail-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.btn.small { height: 32px; padding: 0 12px; font-size: 13px; display: inline-flex; align-items: center; gap: 5px; }

/* Inbox tab */
.inbox-banner {
  display: flex; align-items: center; justify-content: space-between; gap: 16px;
  padding: 16px 18px; margin-bottom: 16px; border-radius: 20px;
  background: color-mix(in srgb, var(--accent) 9%, var(--cell));
  box-shadow: 0 0 0 0.5px color-mix(in srgb, var(--accent) 26%, var(--separator));
}
.ib-text h2 { font-size: 15.5px; font-weight: 700; margin-bottom: 4px; }
.ib-text p { font-size: 13.5px; color: var(--label-2); line-height: 1.42; }
.copy-btn { flex-shrink: 0; }

.inbox-card { padding: 15px 18px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 8px; }
.ic-head { display: flex; align-items: center; gap: 9px; }
.ic-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--orange); flex-shrink: 0; }
.ic-head h3 { flex: 1; font-size: 15.5px; font-weight: 600; }
.ic-date { font-size: 12px; color: var(--label-3); }
.ic-body { font-size: 14.5px; color: var(--label-2); line-height: 1.48; white-space: pre-wrap; }
.ic-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; }

.empty { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 10vh 0; color: var(--label-3); text-align: center; }

/* Sheet form */
.form { display: flex; flex-direction: column; gap: 14px; }
.field { display: flex; flex-direction: column; gap: 6px; }
.field > span { font-size: 12.5px; font-weight: 600; color: var(--label-2); }
.field input[type="text"], .field input[type="date"], .field select, .field textarea {
  width: 100%; padding: 10px 12px; border-radius: 12px; border: 0; background: var(--fill-4);
  color: var(--label); font: inherit; font-size: 15px; outline: none;
}
.field textarea { resize: vertical; line-height: 1.45; }
.field-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.date-row { display: flex; align-items: center; gap: 6px; }
.clear-date { width: 32px; height: 32px; border-radius: 10px; background: var(--fill-3); color: var(--label-2); display: grid; place-items: center; flex-shrink: 0; }

@media (max-width: 720px) {
  .tasks-page { padding: 24px 14px 100px; }
  .head { flex-direction: column; align-items: stretch; }
  .add-btn { align-self: flex-start; }
  .cap-row { flex-direction: column; align-items: stretch; }
  .inbox-banner { flex-direction: column; align-items: flex-start; }
  .field-grid { grid-template-columns: 1fr; }
  .task-detail { padding-left: 16px; }
}
</style>
