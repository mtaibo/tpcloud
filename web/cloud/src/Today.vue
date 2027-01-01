<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { toast } from '@ui/dialog.js'
import { locale, t } from '@ui/i18n.js'

// What has to be done today: overdue, due today or already started. With none of those, the next
// few instead. Ticking one keeps it here, crossed out, so a slip is undone with another tap.
const emit = defineEmits(['count'])
const props = defineProps({ shown: { type: Number, default: 5 } })

const tasks = ref(null)
const failed = ref(false)
const ticked = ref([]) // paths finished from here
const fresh = ref('')
const adding = ref(false)

const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const today = iso(new Date())
const daysTo = day => Math.round((new Date(`${day}T12:00`) - new Date(`${today}T12:00`)) / 86400000)

const open = computed(() => (tasks.value || []).filter(x => (x.state === 'todo' || x.state === 'doing') && !x.waiting))
const due = computed(() => open.value.filter(x => x.state === 'doing' || (x.due && x.due <= today)))
const isToday = computed(() => due.value.length > 0 || ticked.value.length > 0 || !open.value.length)
const list = computed(() => {
  const rank = { urgent: 0, high: 1, normal: 2, low: 3 }
  const pending = [...(isToday.value ? due.value : open.value)].sort((a, b) => (a.due || '9').localeCompare(b.due || '9') || rank[a.priority] - rank[b.priority])
  const done = ticked.value.map(p => tasks.value.find(x => x.path === p)).filter(Boolean)
  return [...pending.slice(0, props.shown), ...done]
})
const hidden = computed(() => Math.max(0, (isToday.value ? due.value : open.value).length - props.shown))

function when(x) {
  if (!x.due || x.state === 'done') return ''
  const n = daysTo(x.due)
  if (n === 0) return ''
  if (n === -1) return t('since yesterday', 'era para ayer')
  if (n < 0) return t(`${-n} days late`, `hace ${-n} días`)
  if (n === 1) return t('tomorrow', 'mañana')
  return new Intl.DateTimeFormat(locale(), n < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'short' }).format(new Date(`${x.due}T12:00`))
}

async function load() {
  try {
    tasks.value = (await api('/brain/api/tasks?include_inbox=false')).tasks
    emit('count', due.value.length)
  } catch {
    failed.value = !tasks.value // the panel stays away
  }
}
async function toggle(x) {
  const done = x.state !== 'done'
  const before = x.state
  x.state = done ? 'done' : 'todo'
  ticked.value = done ? [...ticked.value, x.path] : ticked.value.filter(p => p !== x.path)
  try {
    await api('/brain/api/tasks', { method: 'PATCH', body: { path: x.path, state: x.state, version: x.version } })
    await load()
  } catch (e) {
    x.state = before
    ticked.value = ticked.value.filter(p => p !== x.path)
    toast(e.message, 'warning')
    load()
  }
}
async function add() {
  const title = fresh.value.trim()
  if (!title || adding.value) return
  adding.value = true
  try {
    await api('/brain/api/tasks', { method: 'POST', body: { title, due: today } })
    fresh.value = ''
    await load()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    adding.value = false
  }
}
onMounted(load)
</script>

<template>
  <section v-if="!tasks && !failed" class="pane block coming" />
  <section v-else-if="tasks" class="pane block">
    <header><h2>{{ isToday ? t('For today', 'Para hoy') : t('Coming up', 'Lo siguiente') }}</h2><a href="/brain/tasks">{{ hidden ? t(`${hidden} more`, `${hidden} más`) : t('All', 'Todas') }}</a></header>
    <label v-for="x in list" :key="x.path" class="task" :class="{ done: x.state === 'done' }">
      <input type="checkbox" class="tick" :checked="x.state === 'done'" @change="toggle(x)" />
      <span>{{ x.title }}</span>
      <small v-if="when(x)" :class="{ late: x.due < today }">{{ when(x) }}</small>
    </label>
    <p v-if="!list.length" class="none">{{ t('Nothing for today.', 'Nada para hoy.') }}</p>
    <form @submit.prevent="add">
      <Icon name="plus" :size="22" />
      <input v-model="fresh" :placeholder="t('Add something', 'Añadir algo')" :aria-label="t('Add a task for today', 'Añadir una tarea para hoy')" autocomplete="off" />
    </form>
  </section>
</template>

<style scoped>
/* Holds its place while it loads, so nothing jumps. */
.coming { min-height: 340px; }
.task { display: flex; align-items: center; gap: 13px; padding: 8px 0; line-height: 1.3; cursor: pointer; }
.task span { min-width: 0; overflow-wrap: anywhere; }
.task.done span { color: var(--label-2); text-decoration: line-through; }
.task small { margin-left: auto; font-size: 14px; color: var(--label-2); white-space: nowrap; }
.task small.late { color: var(--red); }
.none { padding: 9px 0; color: var(--label-2); }
form { display: flex; align-items: center; gap: 13px; margin-top: 2px; color: var(--label-3); }
form input { flex: 1; min-width: 0; height: 38px; padding: 0; border: 0; outline: 0; background: none; color: var(--label); }
form input::placeholder { color: var(--label-3); }
</style>
