<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { folderNote } from '../paths.js'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { toast } from '@ui/dialog.js'
import { ago, formatDate } from '@ui/format.js'
import { locale, t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { tintOf } from '../colors.js'
import Sparkline from '../components/Sparkline.vue'
import { plain } from '../plain.js'
import { go, openNote } from '../router.js'
import { refreshStatus, state } from '../state.js'

const d = ref(null)
const error = ref('')
const query = ref('')
const results = ref(null)
const searching = ref(false)

const name = computed(() => (state.user?.display_name || '').split(' ')[0])
const greeting = computed(() => {
  const h = new Date().getHours()
  const part = h < 6 || h >= 21 ? t('Good evening', 'Buenas noches') : h < 13 ? t('Good morning', 'Buenos días') : t('Good afternoon', 'Buenas tardes')
  return name.value ? `${part}, ${name.value}` : part
})
const today = computed(() => {
  const s = new Intl.DateTimeFormat(locale(), { weekday: 'long', day: 'numeric', month: 'long' }).format(new Date())
  return s.charAt(0).toUpperCase() + s.slice(1)
})

const projects = computed(() => (d.value?.groups || []).filter(g => g.kind === 'projects'))
const subjects = computed(() => (d.value?.groups || []).filter(g => g.kind === 'udc'))

function daysTo(day) {
  const ms = new Date(`${day}T23:59:59`).getTime() - Date.now()
  return Math.ceil(ms / 86400000)
}
function dueText(day) {
  const n = daysTo(day)
  if (n < 0) return t('overdue', 'vencida')
  if (n === 0) return t('today', 'hoy')
  if (n === 1) return t('tomorrow', 'mañana')
  return t(`in ${n} days`, `en ${n} días`)
}
const dueTint = day => (daysTo(day) <= 1 ? 'red' : daysTo(day) <= 4 ? 'orange' : 'green')

const safety = computed(() => {
  const b = d.value?.status?.backup
  if (!b || !b.dirs?.length) return { tint: 'red', text: t('No backups: the brain lives in one place', 'Sin backups: el cerebro está en un solo sitio') }
  if (b.ok === false) return { tint: 'red', text: t('The last backup failed', 'El último backup falló') }
  if (!b.last_ok) return { tint: 'orange', text: t('Not backed up yet', 'Aún sin backup') }
  if ((Date.now() / 1000 - b.last_ok) > 48 * 3600) return { tint: 'orange', text: t('Last backup is old', 'El último backup es antiguo') }
  return b.dirs.length > 1
    ? { tint: 'green', text: t(`Backed up on ${b.dirs.length} disks · ${ago(b.last_ok * 1000)}`, `Copia en ${b.dirs.length} discos · ${ago(b.last_ok * 1000)}`) }
    : { tint: 'orange', text: t(`Backed up on one disk · ${ago(b.last_ok * 1000)}`, `Copia en un solo disco · ${ago(b.last_ok * 1000)}`) }
})

const KIND_TINT = { claude: 'orange', 'claude-code': 'orange', chatgpt: 'green', gemini: 'blue', codex: 'gray', cursor: 'indigo', local: 'teal', other: 'purple' }
function authorTint(author) {
  const a = author.toLowerCase()
  if (a.includes('claude')) return 'orange'
  if (a.includes('chatgpt') || a.includes('openai')) return 'green'
  if (a.includes('gemini')) return 'blue'
  if (a.includes('@brain')) return 'purple'
  return 'gray'
}
const initial = s => (s.trim()[0] || '?').toUpperCase()
const who = author => author.split(' <')[0]

let timer = null
watch(query, q => {
  clearTimeout(timer)
  if (q.trim().length < 2) { results.value = null; return }
  timer = setTimeout(async () => {
    searching.value = true
    const [notes, files] = await Promise.all([
      get(`/search?q=${encodeURIComponent(q)}&limit=8`).catch(() => []),
      d.value?.status ? get(`/files/search?q=${encodeURIComponent(q)}`).catch(() => []) : [],
    ])
    results.value = { notes, files: (files || []).slice(0, 6) }
    searching.value = false
  }, 220)
})

async function copyMcp() {
  try { await navigator.clipboard.writeText(d.value.status.mcp_url); toast(t('Address copied', 'Dirección copiada')) } catch { /* shown anyway */ }
}

const togglingTask = ref('')
async function completeTask(task) {
  if (togglingTask.value) return
  togglingTask.value = task.path
  try {
    await send('PATCH', '/tasks', { path: task.path, state: 'done', version: task.version })
    toast(t('Task completed', 'Tarea completada'))
    d.value = await get('/dashboard')
    refreshStatus()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    togglingTask.value = ''
  }
}

onMounted(async () => {
  try { d.value = await get('/dashboard') } catch (e) { error.value = e.message }
})
</script>

<template>
  <div class="home">
    <section class="hero">
      <div class="hero-bg" aria-hidden="true"><i class="b1" /><i class="b2" /><i class="b3" /></div>
      <p class="today">{{ today }}</p>
      <h1 class="hello">{{ greeting }}</h1>
      <p v-if="d" class="hero-sub">
        {{ t(`${d.status.notes} notes, ${d.status.commits} changes and ${d.ais.length} AIs that know you.`, `${d.status.notes} notas, ${d.status.commits} cambios y ${d.ais.length} IAs que te conocen.`) }}
      </p>
      <div class="search glass">
        <Icon name="magnifyingglass" :size="20" :weight="2.2" class="tertiary" />
        <input v-model="query" type="search" :placeholder="t('Search your notes and files…', 'Busca en tus notas y archivos…')" />
        <Spinner v-if="searching" :size="16" />
      </div>
      <div v-if="results" class="results glass">
        <div v-if="!results.notes.length && !results.files.length" class="r-empty">{{ t('Nothing found.', 'No hay nada.') }}</div>
        <div v-if="results.notes.length" class="r-group">
          <p class="r-head">{{ t('Notes', 'Notas') }}</p>
          <button v-for="r in results.notes" :key="r.path" type="button" class="r-item" @click="openNote(r.path)">
            <i :style="{ background: `var(--${tintOf(r.path)})` }" />
            <span class="r-title">{{ r.title }}</span>
            <span class="r-path">{{ r.path }}</span>
          </button>
        </div>
        <div v-if="results.files.length" class="r-group">
          <p class="r-head">{{ t('Files', 'Archivos') }}</p>
          <a v-for="f in results.files" :key="f.path" class="r-item" :href="`/store/?path=${encodeURIComponent(f.path)}`" target="_blank" rel="noopener">
            <Icon :name="f.type === 'directory' ? 'folder' : 'pages'" :size="15" class="tertiary" />
            <span class="r-title">{{ f.name }}</span>
            <span class="r-path">{{ f.path }}</span>
          </a>
        </div>
      </div>
    </section>

    <p v-if="error" class="callout danger pad">{{ error }}</p>
    <div v-if="!d && !error" class="loading"><Spinner :size="24" /></div>

    <div v-if="d" class="grid">
      <!-- Pending tasks -->
      <article class="card c-tasks">
        <header>
          <Icon name="check-circle" :size="18" class="h-icon" />
          <h2>{{ t('Pending tasks', 'Tareas pendientes') }}</h2>
          <button v-if="d.tasks_counts?.inbox" type="button" class="inbox-pill" @click="go('tasks', { tab: 'inbox' })">
            {{ d.tasks_counts.inbox }} {{ t('in AI inbox', 'en Inbox IA') }}
          </button>
          <button type="button" class="more" @click="go('tasks')">{{ t('See all', 'Ver todas') }}</button>
        </header>
        <p v-if="!(d.tasks || []).length" class="muted">
          {{ t('No pending tasks right now. Add one or drop text in the AI inbox.', 'No hay tareas pendientes ahora mismo. Añade una o apunta texto rápido en el Inbox IA.') }}
        </p>
        <div v-for="task in (d.tasks || [])" :key="task.path" class="htask">
          <button
            type="button"
            class="hcheck"
            :class="task.priority"
            :disabled="togglingTask === task.path"
            :aria-label="t('Complete task', 'Completar tarea')"
            @click="completeTask(task)"
          />
          <button type="button" class="htask-body" @click="go('tasks', { open: task.path })">
            <span class="htask-title">{{ task.title }}</span>
            <span class="htask-meta">
              <span v-if="task.project_title" class="htask-proj">
                <i :style="{ background: `var(--${tintOf((task.project || '') + '/x')})` }" />{{ task.project_title }}
              </span>
              <span v-if="task.priority === 'urgent'" class="htask-p red">{{ t('Urgent', 'Urgente') }}</span>
              <span v-else-if="task.priority === 'high'" class="htask-p orange">{{ t('High', 'Alta') }}</span>
              <span v-if="task.due" class="htask-p" :class="dueTint(task.due)">{{ dueText(task.due) }}</span>
            </span>
          </button>
        </div>
      </article>

      <!-- Safety and AIs -->
      <article class="card c-side">
        <header><Icon name="shield" :size="18" class="h-icon" /><h2>{{ t('Your brain', 'Tu cerebro') }}</h2><button type="button" class="more" @click="go('connections')">{{ t('Connections', 'Conexiones') }}</button></header>
        <div class="safety"><i :class="safety.tint" />{{ safety.text }}</div>
        <div class="ais">
          <div v-for="a in d.ais" :key="a.id" class="ai" :title="a.name">
            <span class="ai-dot" :style="{ background: `var(--${KIND_TINT[a.kind] || 'purple'})` }">{{ initial(a.name) }}</span>
            <span class="ai-name">{{ a.name }}</span>
            <span class="ai-when">{{ a.last_used ? ago(a.last_used * 1000) : t('never', 'nunca') }}</span>
          </div>
        </div>
        <div class="pills">
          <button type="button" class="pill" @click="go('tasks')"><b>{{ d.status.tasks_open || 0 }}</b> {{ t('tasks', 'tareas') }}</button>
          <button type="button" class="pill" @click="go('tasks', { tab: 'inbox' })"><b>{{ d.status.tasks_inbox || 0 }}</b> {{ t('task inbox', 'inbox IA') }}</button>
          <button type="button" class="pill" @click="go('requests')"><b>{{ d.status.pending }}</b> {{ t('requests', 'peticiones') }}</button>
          <button type="button" class="pill" @click="copyMcp"><Icon name="link" :size="13" />MCP</button>
        </div>
      </article>

      <!-- This week -->
      <article class="card c-week">
        <header><Icon name="calendar" :size="18" class="h-icon" /><h2>{{ t('Coming up', 'Próximas entregas') }}</h2></header>
        <p v-if="!d.upcoming.length" class="muted">{{ t('Nothing with a date in the next weeks. Notes with a «due» date show here.', 'Nada con fecha en las próximas semanas. Aquí salen las notas con fecha de entrega («due»).') }}</p>
        <button v-for="u in d.upcoming" :key="u.path" type="button" class="due" @click="openNote(u.path)">
          <span class="due-day" :class="dueTint(u.due)">
            <b>{{ new Date(`${u.due}T12:00`).getDate() }}</b>
            <small>{{ new Intl.DateTimeFormat(locale(), { month: 'short' }).format(new Date(`${u.due}T12:00`)) }}</small>
          </span>
          <span class="due-body">
            <span class="due-title">{{ u.title }}</span>
            <span class="due-path">{{ u.path.split('/').slice(0, -1).join(' / ') }}</span>
          </span>
          <span class="due-when" :class="dueTint(u.due)">{{ dueText(u.due) }}</span>
        </button>
      </article>

      <!-- Activity -->
      <article class="card c-activity">
        <header><Icon name="history" :size="18" class="h-icon" /><h2>{{ t('What changed', 'Qué ha cambiado') }}</h2></header>
        <ol class="feed">
          <li v-for="c in d.recent" :key="c.rev">
            <span class="f-dot" :style="{ background: `var(--${authorTint(c.author)})` }">{{ initial(who(c.author)) }}</span>
            <span class="f-body"><span class="f-msg">{{ c.message.replace(/^\w+: /, '') }}</span>
              <span class="f-meta">{{ who(c.author) }} · {{ ago(c.time * 1000) }}</span></span>
          </li>
        </ol>
      </article>

      <!-- Projects -->
      <article class="card c-projects">
        <header><Icon name="app" :size="18" class="h-icon" /><h2>{{ t('Projects', 'Proyectos') }}</h2><button type="button" class="more" @click="go('graph', { open: 'projects' })">{{ t('See map', 'Ver mapa') }}</button></header>
        <div class="tiles">
          <button v-for="g in projects" :key="g.path" type="button" class="tile" @click="openNote(folderNote(g.path))">
            <span class="tile-top"><i :style="{ background: `var(--${tintOf(g.path + '/x')})` }" /><b>{{ g.path.split('/')[1] }}</b>
              <small v-if="g.activity?.last">{{ ago(new Date(g.activity.last.date)) }}</small></span>
            <span class="tile-sum">{{ plain(g.summary) }}</span>
            <Sparkline v-if="g.activity" :values="g.activity.weeks" :tint="tintOf(g.path + '/x')" />
            <span v-if="g.activity?.last" class="tile-commit">{{ g.activity.last.message }}</span>
            <span v-else class="tile-commit muted">{{ g.notes }} {{ t('notes', 'notas') }}</span>
          </button>
        </div>
      </article>

      <!-- University -->
      <article v-if="subjects.length" class="card c-uni">
        <header><Icon name="pages" :size="18" class="h-icon" /><h2>{{ t('University', 'Universidad') }}</h2></header>
        <div class="uni-grid">
          <button v-for="g in subjects" :key="g.path" type="button" class="subject" @click="openNote(folderNote(g.path))">
            <span class="s-name">{{ g.title }}</span>
            <Sparkline v-if="g.activity" :values="g.activity.weeks" tint="green" />
            <span class="s-meta">{{ g.activity?.last ? `${t('last commit', 'último commit')} ${ago(new Date(g.activity.last.date))}` : `${g.notes} ${t('notes', 'notas')}` }}</span>
          </button>
        </div>
      </article>
    </div>
  </div>
</template>

<style scoped>
.home { padding: 0 24px 60px; max-width: 1240px; margin: 0 auto; }
.hero { position: relative; padding: 46px 8px 28px; text-align: center; }
.hero-bg { position: absolute; inset: -40px -24px 0; z-index: -1; overflow: hidden; pointer-events: none; }
.hero-bg i { position: absolute; border-radius: 50%; filter: blur(60px); opacity: 0.5; }
.hero-bg .b1 { width: 420px; height: 300px; left: 18%; top: 0; background: var(--purple); opacity: 0.32; }
.hero-bg .b2 { width: 360px; height: 260px; right: 14%; top: 30px; background: var(--blue); opacity: 0.22; }
.hero-bg .b3 { width: 300px; height: 200px; left: 44%; top: 120px; background: var(--pink); opacity: 0.16; }
.today { font-size: 14px; font-weight: 600; color: var(--label-2); letter-spacing: 0.2px; }
.hello { margin-top: 6px; font-size: clamp(34px, 5vw, 52px); line-height: 1.05; font-weight: 800; letter-spacing: -1px; }
.hero-sub { margin-top: 10px; font-size: 16px; color: var(--label-2); }
.search { position: relative; z-index: 4; display: flex; align-items: center; gap: 12px; max-width: 620px; height: 54px; margin: 26px auto 0; padding: 0 20px; border-radius: 27px; box-shadow: 0 10px 40px rgba(0, 0, 0, 0.12), 0 0 0 0.5px var(--separator); }
.search input { flex: 1; min-width: 0; border: 0; background: none; font: inherit; font-size: 17px; color: var(--label); outline: none; }
.results { position: absolute; z-index: 6; left: 50%; transform: translateX(-50%); width: min(620px, calc(100% - 16px)); margin-top: 8px; padding: 8px; border-radius: 22px; text-align: left; box-shadow: 0 18px 50px rgba(0, 0, 0, 0.2), 0 0 0 0.5px var(--separator); max-height: 60vh; overflow: auto; }
.r-head { padding: 6px 10px 2px; font-size: 12px; font-weight: 700; color: var(--label-3); }
.r-item { display: grid; grid-template-columns: 16px 1fr; column-gap: 10px; align-items: center; width: 100%; padding: 8px 10px; border-radius: 12px; color: var(--label); text-decoration: none; text-align: left; }
.r-item:hover { background: var(--fill-3); }
.r-item i { width: 9px; height: 9px; border-radius: 50%; grid-row: span 2; justify-self: center; }
.r-title { font-size: 15px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.r-path { grid-column: 2; font-size: 12px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.r-empty { padding: 14px; color: var(--label-3); }
.loading { display: grid; place-items: center; padding: 60px; }
.pad { margin: 0 8px 20px; }

.grid { display: grid; grid-template-columns: repeat(12, 1fr); gap: 16px; }
.card { background: var(--cell); border-radius: 26px; padding: 18px 20px 20px; box-shadow: 0 0 0 0.5px var(--separator); min-width: 0; }
.card header { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.card h2 { font-size: 17px; font-weight: 700; letter-spacing: -0.3px; flex: 1; }
.h-icon { color: var(--accent); }
.more { font-size: 13px; color: var(--accent); font-weight: 600; }
.muted { color: var(--label-3); font-size: 14px; }
.c-tasks { grid-column: span 7; }
.c-side { grid-column: span 5; }
.c-week { grid-column: span 5; }
.c-activity { grid-column: span 7; }
.c-projects { grid-column: span 12; }
.c-uni { grid-column: span 12; }

.inbox-pill { padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; color: var(--orange); background: color-mix(in srgb, var(--orange) 14%, transparent); }
.htask { display: flex; align-items: flex-start; gap: 10px; padding: 7px 6px; border-radius: 13px; }
.htask:hover { background: var(--fill-4); }
.hcheck { width: 19px; height: 19px; margin-top: 2px; border-radius: 50%; border: 2px solid var(--accent); background: transparent; flex-shrink: 0; transition: transform 0.15s, background 0.15s; }
.hcheck:hover { background: color-mix(in srgb, var(--green) 22%, transparent); border-color: var(--green); }
.hcheck.urgent { border-color: var(--red); }
.hcheck.high { border-color: var(--orange); }
.hcheck.low { border-color: var(--label-3); }
.htask-body { flex: 1; min-width: 0; text-align: left; color: var(--label); display: flex; flex-direction: column; gap: 3px; }
.htask-title { font-size: 14.5px; font-weight: 600; line-height: 1.25; }
.htask-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; color: var(--label-3); }
.htask-proj { display: inline-flex; align-items: center; gap: 5px; font-weight: 500; color: var(--label-2); }
.htask-proj i { width: 7px; height: 7px; border-radius: 50%; }
.htask-p { font-weight: 700; }
.htask-p.red { color: var(--red); } .htask-p.orange { color: var(--orange); } .htask-p.green { color: var(--green); }
.uni-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 6px 14px; }

.due { display: grid; grid-template-columns: 48px 1fr auto; gap: 12px; align-items: center; width: 100%; padding: 8px 6px; border-radius: 14px; text-align: left; color: var(--label); }
.due:hover { background: var(--fill-4); }
.due-day { display: flex; flex-direction: column; align-items: center; justify-content: center; height: 48px; border-radius: 13px; background: var(--fill-4); }
.due-day b { font-size: 19px; line-height: 1; }
.due-day small { font-size: 11px; text-transform: uppercase; color: var(--label-2); font-weight: 600; }
.due-day.red { background: color-mix(in srgb, var(--red) 15%, transparent); color: var(--red); }
.due-day.orange { background: color-mix(in srgb, var(--orange) 15%, transparent); color: var(--orange); }
.due-day.green { background: color-mix(in srgb, var(--green) 14%, transparent); color: var(--green); }
.due-title { display: block; font-size: 15px; font-weight: 600; }
.due-path { display: block; font-size: 12.5px; color: var(--label-3); }
.due-when { font-size: 13px; font-weight: 700; }
.due-when.red { color: var(--red); } .due-when.orange { color: var(--orange); } .due-when.green { color: var(--green); }

.safety { display: flex; align-items: center; gap: 9px; padding: 10px 12px; border-radius: 14px; background: var(--fill-4); font-size: 14px; font-weight: 500; }
.safety i { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; }
.safety i.green { background: var(--green); box-shadow: 0 0 10px var(--green); }
.safety i.orange { background: var(--orange); box-shadow: 0 0 10px var(--orange); }
.safety i.red { background: var(--red); box-shadow: 0 0 10px var(--red); }
.ais { margin: 12px 0; display: flex; flex-direction: column; gap: 2px; }
.ai { display: grid; grid-template-columns: 28px 1fr auto; gap: 10px; align-items: center; padding: 5px 4px; }
.ai-dot, .f-dot { width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center; color: #fff; font-size: 12px; font-weight: 700; }
.ai-name { font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ai-when { font-size: 12px; color: var(--label-3); }
.pills { display: flex; gap: 8px; flex-wrap: wrap; }
.pill { display: inline-flex; align-items: center; gap: 5px; padding: 7px 12px; border-radius: 999px; background: var(--fill-3); font-size: 13px; color: var(--label); }
.pill b { font-weight: 700; color: var(--accent); }

.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px; }
.tile { display: flex; flex-direction: column; gap: 8px; padding: 14px; border-radius: 18px; background: var(--fill-4); text-align: left; color: var(--label); transition: transform 0.2s cubic-bezier(0.32, 0.72, 0, 1), background 0.2s; }
.tile:hover { background: var(--fill-3); transform: translateY(-2px); }
.tile-top { display: flex; align-items: center; gap: 8px; }
.tile-top i { width: 10px; height: 10px; border-radius: 50%; }
.tile-top b { flex: 1; font-size: 15px; }
.tile-top small { font-size: 11.5px; color: var(--label-3); }
.tile-sum { font-size: 13px; color: var(--label-2); line-height: 1.35; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; min-height: 35px; }
.tile-commit { font-size: 12px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.subject { align-items: center; display: grid; grid-template-columns: 1fr 90px; grid-template-rows: auto auto; column-gap: 14px; align-items: center; width: 100%; padding: 10px 8px; border-radius: 14px; text-align: left; color: var(--label); }
.subject:hover { background: var(--fill-4); }
.s-name { font-size: 15px; font-weight: 600; }
.s-meta { grid-column: 1; font-size: 12px; color: var(--label-3); }
.subject .spark { grid-row: span 2; grid-column: 2; }

.feed { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.feed li { display: grid; grid-template-columns: 28px 1fr; gap: 10px; align-items: center; padding: 5px 2px; }
.f-msg { display: block; font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.f-meta { display: block; font-size: 12px; color: var(--label-3); }

@media (max-width: 980px) {
  .c-tasks, .c-week, .c-side, .c-uni, .c-activity { grid-column: span 12; }
}
@media (max-width: 600px) {
  .home { padding: 0 12px 100px; }
  .hero { padding-top: 30px; }
}
</style>
