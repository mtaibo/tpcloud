<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '@ui/api.js'
import { locale, t } from '@ui/i18n.js'

// The week ahead from Brain's calendar: seven days to pick from, and what the picked one holds.
const SHOWN = 5
const days = ref([])
const chosen = ref('')

const format = (day, options) => new Intl.DateTimeFormat(locale(), options).format(new Date(`${day}T12:00`))
const day = computed(() => days.value.find(d => d.date === chosen.value))
const things = computed(() => day.value ? [
  ...day.value.due.map(x => ({ key: x.path, title: x.title, when: t('Task', 'Tarea'), color: 'red', due: true })),
  ...day.value.events.map(e => ({ key: e.occ, title: e.title, when: e.all_day ? t('All day', 'Todo el día') : `${e.start.slice(11, 16)} – ${e.end.slice(11, 16)}`, color: e.color || 'blue', past: !e.all_day && new Date(e.end) < new Date() })),
] : [])
const name = computed(() => {
  const i = days.value.findIndex(d => d.date === chosen.value)
  if (i === 0) return t('Today', 'Hoy')
  if (i === 1) return t('Tomorrow', 'Mañana')
  const text = format(chosen.value, { weekday: 'long', day: 'numeric' })
  return text.charAt(0).toUpperCase() + text.slice(1)
})
const colors = d => [...new Set([...(d.due.length ? ['red'] : []), ...d.events.map(e => e.color || 'blue')])].slice(0, 4)

onMounted(async () => {
  const now = new Date()
  const start = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  try {
    const view = await api(`/brain/api/calendar?start=${start}&days=7`)
    days.value = Object.entries(view.days).map(([date, d]) => ({ date, ...d }))
    chosen.value = days.value[0]?.date || ''
  } catch { /* the panel stays away */ }
})
</script>

<template>
  <section v-if="days.length" class="pane block">
    <header><h2>{{ t('Your week', 'Tu semana') }}</h2><a href="/brain/calendar">{{ t('Calendar', 'Calendario') }}</a></header>
    <div class="days" role="tablist">
      <button v-for="d in days" :key="d.date" type="button" role="tab" :aria-selected="d.date === chosen" :aria-label="format(d.date, { weekday: 'long', day: 'numeric', month: 'long' })" @click="chosen = d.date">
        <small>{{ format(d.date, { weekday: 'short' }).replace('.', '') }}</small>
        <b>{{ Number(d.date.slice(8)) }}</b>
        <span><i v-for="c in colors(d)" :key="c" :style="{ background: `var(--${c})` }" /></span>
      </button>
    </div>
    <div class="list" role="tabpanel">
      <p class="name">{{ name }}</p>
      <a v-for="x in things.slice(0, SHOWN)" :key="x.key" :href="x.due ? '/brain/tasks' : '/brain/calendar'" class="thing" :class="{ past: x.past }">
        <i :style="{ background: `var(--${x.color})` }" /><span>{{ x.title }}</span><small>{{ x.when }}</small>
      </a>
      <p v-if="!things.length" class="free">{{ t('Nothing planned.', 'Sin planes.') }}</p>
      <a v-if="things.length > SHOWN" href="/brain/calendar" class="free">{{ t(`and ${things.length - SHOWN} more`, `y ${things.length - SHOWN} más`) }}</a>
    </div>
  </section>
</template>

<style scoped>
.days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; margin: 0 -6px; }
.days button { display: flex; flex-direction: column; align-items: center; gap: 3px; padding: 9px 0 8px; border-radius: 14px; transition: background-color 0.15s; }
.days button:hover { background: var(--fill-4); }
.days small { font-size: 13px; color: var(--label-2); }
.days b { font-size: 20px; font-weight: 600; letter-spacing: -0.02em; }
.days span { display: flex; gap: 3px; height: 6px; }
.days i { width: 6px; height: 6px; border-radius: 50%; }
.days [aria-selected="true"] { background: var(--fill-3); }
.days button:first-child b { color: var(--accent); }
.list { min-height: 150px; margin-top: 16px; }
.name { margin-bottom: 4px; font-weight: 600; }
.thing { display: flex; align-items: center; gap: 12px; padding: 7px 0; }
.thing i { width: 4px; height: 20px; flex-shrink: 0; border-radius: 2px; }
.thing span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.thing small { font-size: 14px; color: var(--label-2); white-space: nowrap; }
.thing:hover span { text-decoration: underline; text-underline-offset: 3px; text-decoration-color: var(--label-3); }
.past { opacity: 0.5; }
.free { display: block; padding: 7px 0; color: var(--label-2); }
</style>
