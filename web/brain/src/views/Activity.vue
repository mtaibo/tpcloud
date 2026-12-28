<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Spinner from '@ui/Spinner.vue'
import { ago } from '@ui/format.js'
import { locale, t } from '@ui/i18n.js'

import { get } from '../api.js'
import { tintOf } from '../colors.js'
import { go } from '../router.js'

// What you've done (Miguel, 2026-12-12: «algo que dé dopamina al meterse y ver que hago muchas cosas»):
// a year of commits, closed tasks and notes, day by day like GitHub's, the streak, every repo and
// every project or subject with its own numbers.

const d = ref(null)
const error = ref('')
const metric = ref('all')
const heat = ref(null)
// Where the year doesn't fit (a phone), it opens at today, not a year ago.
watch(heat, el => { if (el) el.scrollLeft = el.scrollWidth })
const tip = reactive({ show: false, x: 0, y: 0, day: '', v: null })

const METRICS = computed(() => [
  { value: 'all', label: t('Everything', 'Todo') },
  { value: 'commits', label: 'Commits' },
  { value: 'tasks', label: t('Tasks', 'Tareas') },
  { value: 'notes', label: t('Notes', 'Notas') },
])

const iso = dt => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`
const valueOf = (v, m = metric.value) => !v ? 0 : m === 'all' ? v.commits + v.tasks + v.notes : v[m] || 0

// 53 weeks, Monday first, ending this week.
const grid = computed(() => {
  if (!d.value) return { weeks: [], months: [] }
  const today = new Date()
  const end = new Date(today)
  end.setDate(end.getDate() + (6 - ((today.getDay() + 6) % 7)))
  const start = new Date(end)
  start.setDate(start.getDate() - 53 * 7 + 1)
  const weeks = []
  const months = []
  const cur = new Date(start)
  for (let w = 0; w < 53; w++) {
    const week = []
    for (let i = 0; i < 7; i++) {
      const key = iso(cur)
      week.push({ key, future: cur > today, v: d.value.days[key] || null })
      if (cur.getDate() === 1 || (w === 0 && i === 0)) months.push({ w, name: new Intl.DateTimeFormat(locale(), { month: 'short' }).format(cur) })
      cur.setDate(cur.getDate() + 1)
    }
    weeks.push(week)
  }
  return { weeks, months: months.filter((m, i, a) => i === 0 ? a[1]?.w - m.w > 2 || a.length === 1 : true) }
})

// Five steps of one hue, by quartiles of the days with something.
const levels = computed(() => {
  const vals = grid.value.weeks.flat().map(c => valueOf(c.v)).filter(Boolean).sort((a, b) => a - b)
  const q = p => vals[Math.floor((vals.length - 1) * p)] || 1
  return [q(0.25), q(0.5), q(0.8)]
})
function level(c) {
  const v = valueOf(c.v)
  if (!v) return 0
  const [a, b, e] = levels.value
  return v <= a ? 1 : v <= b ? 2 : v <= e ? 3 : 4
}

const all = computed(() => Object.entries(d.value?.days || {}))
const totals = computed(() => {
  const yearAgo = iso(new Date(Date.now() - 365 * 86400000))
  const out = { commits: 0, tasks: 0, notes: 0, active: 0 }
  for (const [k, v] of all.value) {
    if (k < yearAgo) continue
    out.commits += v.commits
    out.tasks += v.tasks
    out.notes += v.notes
    if (valueOf(v, 'all')) out.active++
  }
  return out
})
const streaks = computed(() => {
  const days = d.value?.days || {}
  let current = 0
  const cur = new Date()
  if (!valueOf(days[iso(cur)], 'all')) cur.setDate(cur.getDate() - 1)   // today isn't over yet
  while (valueOf(days[iso(cur)], 'all')) { current++; cur.setDate(cur.getDate() - 1) }
  let best = 0, run = 0
  const c = new Date(Date.now() - 371 * 86400000)
  for (let i = 0; i <= 371; i++) {
    run = valueOf(days[iso(c)], 'all') ? run + 1 : 0
    best = Math.max(best, run)
    c.setDate(c.getDate() + 1)
  }
  return { current, best }
})
// Weekly sums for the last 12 weeks, oldest first.
function weekly(m, weeks = 12, days = d.value?.days || {}) {
  const out = new Array(weeks).fill(0)
  const c = new Date()
  for (let i = 0; i < weeks * 7; i++) {
    out[weeks - 1 - Math.floor(i / 7)] += valueOf(days[iso(c)], m)
    c.setDate(c.getDate() - 1)
  }
  return out
}
const thisWeek = m => weekly(m, 2)[1]
const lastWeek = m => weekly(m, 2)[0]
function delta(m) {
  const a = thisWeek(m), b = lastWeek(m)
  if (!b) return a ? { up: true, text: t('new this week', 'nuevo esta semana') } : null
  const p = Math.round(((a - b) / b) * 100)
  return { up: p >= 0, text: `${p >= 0 ? '+' : ''}${p}% ${t('vs last week', 'vs semana pasada')}` }
}
const bestDay = computed(() => {
  let best = null
  for (const [k, v] of all.value) if (!best || valueOf(v, 'all') > valueOf(best[1], 'all')) best = [k, v]
  return best
})

const tiles = computed(() => [
  { id: 'commits', label: t('Commits this year', 'Commits este año'), value: totals.value.commits, icon: 'terminal', tint: 'green', spark: weekly('commits'), delta: delta('commits') },
  { id: 'tasks', label: t('Tasks done', 'Tareas resueltas'), value: totals.value.tasks, icon: 'check-circle', tint: 'orange', spark: weekly('tasks'), delta: delta('tasks') },
  { id: 'notes', label: t('Brain edits', 'Ediciones en el cerebro'), value: totals.value.notes, icon: 'brain', tint: 'purple', spark: weekly('notes'), delta: delta('notes') },
  { id: 'streak', label: t('Day streak', 'Días seguidos'), value: streaks.value.current, icon: 'flame', tint: 'red', sub: t(`best ${streaks.value.best} · ${totals.value.active} active days`, `récord ${streaks.value.best} · ${totals.value.active} días activos`) },
])

function spark(values, w = 120, h = 34) {
  const max = Math.max(1, ...values)
  const step = w / (values.length - 1 || 1)
  const pts = values.map((v, i) => [i * step, h - 3 - (v / max) * (h - 6)])
  const line = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ')
  return { line, area: `${line} L${w},${h} L0,${h} Z` }
}

const repos = computed(() => (d.value?.repos || []).filter(r => r.total))
const maxRepo = computed(() => Math.max(1, ...repos.value.map(r => r.year)))
const repoWeeks = r => weekly('commits', 26, Object.fromEntries(Object.entries(r.days).map(([k, v]) => [k, { commits: v, tasks: 0, notes: 0 }])))

const groups = computed(() => {
  const list = (d.value?.groups || []).map(g => ({ ...g, weeks: weekly('commits', 12, Object.fromEntries(Object.entries(g.days || {}).map(([k, v]) => [k, { commits: v, tasks: 0, notes: 0 }]))) }))
  const lastOf = g => g.last?.date || g.updated || ''
  list.sort((a, b) => lastOf(b).localeCompare(lastOf(a)))
  return {
    projects: list.filter(g => g.kind === 'projects'),
    udc: list.filter(g => g.kind === 'udc'),
  }
})
const repoShort = n => n.split('/').pop()
const fmtDay = k => new Intl.DateTimeFormat(locale(), { weekday: 'short', day: 'numeric', month: 'short' }).format(new Date(`${k}T12:00`))
const nf = n => new Intl.NumberFormat(locale()).format(n)

function showTip(e, c) {
  if (c.future) return
  const r = e.currentTarget.getBoundingClientRect()
  tip.x = r.left + r.width / 2
  tip.y = r.top
  tip.day = c.key
  tip.v = c.v || { commits: 0, tasks: 0, notes: 0 }
  tip.show = true
}

onMounted(async () => {
  try { d.value = await get('/tracking') } catch (e) { error.value = e.message }
})
</script>

<template>
  <div class="page activity">
    <header class="head">
      <h1 class="large-title">{{ t('Activity', 'Actividad') }}</h1>
      <p class="subheadline secondary">{{ t('Everything you’ve done this year.', 'Todo lo que has hecho este año.') }}</p>
    </header>
    <p v-if="error" class="callout danger">{{ error }}</p>
    <div v-if="!d && !error" class="loading"><Spinner :size="24" /></div>

    <template v-if="d">
      <section class="tiles">
        <article v-for="x in tiles" :key="x.id" class="tile" :style="{ '--tint': `var(--${x.tint})` }">
          <header><span class="t-icon"><Icon :name="x.icon" :size="15" :weight="2.2" /></span>{{ x.label }}</header>
          <p class="t-value">{{ nf(x.value) }}</p>
          <p v-if="x.delta" class="t-delta" :class="{ up: x.delta.up }">{{ x.delta.text }}</p>
          <p v-else-if="x.sub" class="t-delta">{{ x.sub }}</p>
          <svg v-if="x.spark" class="t-spark" viewBox="0 0 120 34" preserveAspectRatio="none" aria-hidden="true">
            <path :d="spark(x.spark).area" class="s-area" /><path :d="spark(x.spark).line" class="s-line" />
          </svg>
        </article>
      </section>

      <section class="card heat">
        <div class="heat-head">
          <h2>{{ t(`${nf(totals.active)} days with something done`, `${nf(totals.active)} días con algo hecho`) }}</h2>
          <Segmented v-model="metric" :options="METRICS" class="seg" />
        </div>
        <div ref="heat" class="heat-scroll">
          <div class="heat-grid" :class="metric">
            <div class="months">
              <span v-for="m in grid.months" :key="m.w" :style="{ gridColumn: m.w + 2 }">{{ m.name }}</span>
            </div>
            <div class="wdays"><span /><span>{{ t('Mon', 'lun') }}</span><span /><span>{{ t('Wed', 'mié') }}</span><span /><span>{{ t('Fri', 'vie') }}</span><span /></div>
            <div v-for="(w, i) in grid.weeks" :key="i" class="week">
              <i v-for="c in w" :key="c.key" :class="[`l${level(c)}`, { future: c.future }]" @mouseenter="showTip($event, c)" @mouseleave="tip.show = false" />
            </div>
          </div>
        </div>
        <div class="heat-foot">
          <span v-if="bestDay" class="footnote secondary">{{ t('Best day', 'Mejor día') }}: {{ fmtDay(bestDay[0]) }} · {{ valueOf(bestDay[1], 'all') }}</span>
          <span class="legend" :class="metric">{{ t('Less', 'Menos') }} <i class="l0" /><i class="l1" /><i class="l2" /><i class="l3" /><i class="l4" /> {{ t('More', 'Más') }}</span>
        </div>
      </section>

      <div class="two">
        <section v-if="repos.length" class="block">
          <h2 class="b-title">{{ t('Repos', 'Repos') }}</h2>
          <div class="card list">
            <div v-for="r in repos" :key="r.name" class="repo">
              <div class="r-top">
                <span class="r-name">{{ repoShort(r.name) }}</span>
                <span class="r-num">{{ nf(r.year) }}</span>
              </div>
              <div class="r-bar"><span :style="{ width: `${(r.year / maxRepo) * 100}%`, background: `var(--${tintOf(r.name.includes('udc') ? 'udc/x' : 'projects/x')})` }" /></div>
              <p v-if="r.last" class="r-last" :title="r.last.message">{{ r.last.message }} · {{ ago(r.last.ts * 1000) }}</p>
            </div>
          </div>
        </section>

        <section class="block">
          <h2 class="b-title">{{ t('This week', 'Esta semana') }}</h2>
          <div class="card week-card">
            <div v-for="m in ['commits', 'tasks', 'notes']" :key="m" class="wk">
              <span class="wk-label">{{ m === 'commits' ? 'Commits' : m === 'tasks' ? t('Tasks done', 'Tareas resueltas') : t('Brain edits', 'Ediciones') }}</span>
              <span class="wk-num">{{ thisWeek(m) }}</span>
              <span class="wk-prev">{{ t('last week', 'la anterior') }} {{ lastWeek(m) }}</span>
            </div>
          </div>
        </section>
      </div>

      <section v-for="(list, kind) in groups" :key="kind" class="block">
        <h2 class="b-title">{{ kind === 'projects' ? t('Projects', 'Proyectos') : t('University', 'Universidad') }}</h2>
        <div class="groups">
          <button v-for="g in list" :key="g.path" type="button" class="group" :style="{ '--tint': `var(--${tintOf(`${g.path}/x`)})` }" @click="go('notes', { path: `${g.path}/${g.path.split('/').pop()}.md` })">
            <header>
              <span class="g-title">{{ g.title }}</span>
              <span class="g-when">{{ g.last ? ago(g.last.ts * 1000) : g.updated }}</span>
            </header>
            <p class="g-sum">{{ g.summary }}</p>
            <div class="g-stats">
              <span v-if="g.commits"><b>{{ nf(g.commits_year) }}</b> commits</span>
              <span v-if="g.tasks_done"><b>{{ g.tasks_done }}</b> {{ t('done', 'hechas') }}</span>
              <span v-if="g.tasks_open"><b>{{ g.tasks_open }}</b> {{ t('pending', 'pendientes') }}</span>
              <span><b>{{ g.notes }}</b> {{ t('notes', 'notas') }}</span>
            </div>
            <svg v-if="g.commits" class="g-spark" viewBox="0 0 120 26" preserveAspectRatio="none" aria-hidden="true">
              <path :d="spark(g.weeks, 120, 26).area" class="s-area" /><path :d="spark(g.weeks, 120, 26).line" class="s-line" />
            </svg>
            <p v-if="g.last" class="g-last">{{ g.last.message }}</p>
          </button>
        </div>
      </section>
    </template>

    <div v-if="tip.show" class="tip" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }">
      <p class="tip-day">{{ fmtDay(tip.day) }}</p>
      <p><b>{{ tip.v.commits }}</b> commits · <b>{{ tip.v.tasks }}</b> {{ t('tasks', 'tareas') }} · <b>{{ tip.v.notes }}</b> {{ t('notes', 'notas') }}</p>
    </div>
  </div>
</template>

<style scoped>
.activity { max-width: 1080px; margin: 0 auto; padding: 34px 28px 90px; }
.head { margin-bottom: 20px; }
.loading { display: grid; place-items: center; padding: 80px; }
.card { background: var(--cell); border-radius: 22px; box-shadow: 0 0 0 0.5px var(--separator); }

.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 14px; }
.tile { position: relative; overflow: hidden; padding: 16px 18px 52px; border-radius: 22px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); min-height: 132px; }
.tile header { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; color: var(--label-2); }
.t-icon { display: grid; place-items: center; width: 24px; height: 24px; border-radius: 7px; background: var(--tint); color: #fff; }
.t-value { margin-top: 10px; font-size: 40px; line-height: 1; font-weight: 700; letter-spacing: -0.5px; font-variant-numeric: tabular-nums; color: var(--label); }
.t-delta { margin-top: 6px; font-size: 12.5px; color: var(--label-2); }
.t-delta.up { color: var(--green); }
.t-spark { position: absolute; left: 0; right: 0; bottom: 0; width: 100%; height: 40px; }
.s-line { fill: none; stroke: var(--tint, var(--accent)); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke; }
.s-area { fill: color-mix(in srgb, var(--tint, var(--accent)) 14%, transparent); }

.heat { padding: 18px 20px 14px; margin-bottom: 26px; }
.heat-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.heat-head h2 { font-size: 17px; font-weight: 600; }
.seg { width: auto; }
.heat-scroll { overflow-x: auto; padding-bottom: 4px; }
.heat-grid { --c: var(--purple); display: grid; grid-template-columns: 26px repeat(53, 1fr); grid-template-rows: 16px auto; column-gap: 3px; min-width: 740px; }
.heat-grid.commits, .legend.commits { --c: var(--green); }
.heat-grid.tasks, .legend.tasks { --c: var(--orange); }
.months { grid-column: 1 / -1; display: grid; grid-template-columns: 26px repeat(53, 1fr); column-gap: 3px; font-size: 11px; color: var(--label-2); }
.months span { white-space: nowrap; }
.wdays { display: grid; grid-template-rows: repeat(7, 1fr); row-gap: 3px; font-size: 10px; color: var(--label-3); align-items: center; }
.week { display: grid; grid-template-rows: repeat(7, 1fr); row-gap: 3px; }
.week i, .legend i { display: block; aspect-ratio: 1; border-radius: 3px; background: var(--fill-3); }
.week i:hover { outline: 1.5px solid var(--label); outline-offset: 1px; }
.week i.future { background: transparent; }
.l1 { background: color-mix(in srgb, var(--c) 30%, var(--fill-4)) !important; }
.l2 { background: color-mix(in srgb, var(--c) 55%, transparent) !important; }
.l3 { background: color-mix(in srgb, var(--c) 78%, transparent) !important; }
.l4 { background: var(--c) !important; }
.heat-foot { display: flex; align-items: center; justify-content: space-between; margin-top: 10px; gap: 10px; flex-wrap: wrap; }
.legend { --c: var(--purple); display: flex; align-items: center; gap: 3px; font-size: 11px; color: var(--label-2); }
.legend i { width: 11px; }

.two { display: grid; grid-template-columns: 1.5fr 1fr; gap: 16px; align-items: start; }
.block { margin-bottom: 26px; }
.b-title { font-size: 20px; font-weight: 700; margin: 0 4px 10px; }
.list { padding: 6px 16px; }
.repo { padding: 10px 0; }
.repo + .repo { border-top: 0.5px solid var(--separator); }
.r-top { display: flex; justify-content: space-between; font-size: 14.5px; }
.r-name { font-weight: 600; }
.r-num { font-variant-numeric: tabular-nums; font-weight: 600; color: var(--label-2); }
.r-bar { height: 6px; margin: 6px 0 5px; border-radius: 3px; background: var(--fill-4); overflow: hidden; }
.r-bar span { display: block; height: 100%; border-radius: 3px; }
.r-last { font-size: 12px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.week-card { padding: 6px 18px; }
.wk { display: grid; grid-template-columns: 1fr auto; padding: 12px 0; }
.wk + .wk { border-top: 0.5px solid var(--separator); }
.wk-label { font-size: 14px; color: var(--label-2); }
.wk-num { grid-row: span 2; font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; align-self: center; }
.wk-prev { font-size: 12px; color: var(--label-3); }

.groups { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; }
.group { position: relative; overflow: hidden; display: flex; flex-direction: column; gap: 6px; padding: 15px 16px 14px; border-radius: 20px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); text-align: left; color: var(--label); cursor: default; transition: transform 0.2s var(--ease, ease); }
.group::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 4px; background: var(--tint); }
.group:hover { transform: translateY(-2px); box-shadow: 0 0 0 0.5px var(--separator), 0 8px 24px rgba(0, 0, 0, 0.08); }
.group header { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; }
.g-title { font-size: 16px; font-weight: 700; }
.g-when { font-size: 12px; color: var(--label-3); white-space: nowrap; }
.g-sum { font-size: 13px; color: var(--label-2); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.g-stats { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12.5px; color: var(--label-2); }
.g-stats b { color: var(--label); font-variant-numeric: tabular-nums; }
.g-spark { width: 100%; height: 26px; }
.g-last { font-size: 12px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.tip { position: fixed; z-index: 50; transform: translate(-50%, calc(-100% - 8px)); padding: 7px 11px; border-radius: 10px; background: var(--bg-elevated); box-shadow: 0 8px 24px rgba(0, 0, 0, 0.18), 0 0 0 0.5px var(--separator); font-size: 12.5px; color: var(--label-2); pointer-events: none; white-space: nowrap; }
.tip-day { font-weight: 600; color: var(--label); }
.tip b { color: var(--label); }

@media (max-width: 900px) {
  .tiles { grid-template-columns: repeat(2, 1fr); }
  .two { grid-template-columns: 1fr; }
}
@media (max-width: 767px) {
  .activity { padding: 20px 16px 40px; }
  .t-value { font-size: 32px; }
}
</style>
