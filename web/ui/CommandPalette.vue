<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { ownAddress } from './api.js'
import { t } from './i18n.js'
import { places } from './places.js'
import { go } from './reach.js'

// Ctrl K from anywhere: go to a place, or find a file or a note by its name.
const open = defineModel('open', { type: Boolean, default: false })
const props = defineProps({ user: { type: Object, default: null } })

const query = ref('')
const chosen = ref(0)
const found = ref([])
const field = ref(null)
const list = ref(null)

const plain = s => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
const destinations = computed(() => {
  const has = m => props.user?.modules?.includes(m)
  return [
    ...places(props.user),
    has('store') && { name: t('Shared', 'Compartido'), icon: 'person-2', href: '/store/?folder=shared' },
    has('store') && { name: t('Shared links', 'Enlaces compartidos'), icon: 'link', href: '/store/?view=links' },
    has('brain') && { name: t('Tasks', 'Tareas'), icon: 'check-circle', href: '/brain/tasks' },
    has('brain') && { name: t('Calendar', 'Calendario'), icon: 'calendar', href: '/brain/calendar' },
    has('brain') && { name: t('Requests', 'Peticiones'), icon: 'bolt', href: '/brain/requests' },
    { name: t('Account and settings', 'Cuenta y ajustes'), icon: 'person', href: '/accounts' },
    { name: t('Security', 'Seguridad'), icon: 'shield', href: '/accounts/security' },
    props.user?.is_admin && { name: t('Server', 'Servidor'), icon: 'server', href: '/accounts/server' },
  ].filter(Boolean).map(p => ({ ...p, kind: t('Go', 'Ir') }))
})
const hits = computed(() => {
  const words = plain(query.value).split(/\s+/).filter(Boolean)
  return [...destinations.value.filter(d => words.every(w => plain(d.name).includes(w))), ...found.value]
})

async function json(url, signal) {
  const res = await fetch(url, { signal })
  return res.ok ? res.json() : null
}
let timer = null
let running = null
watch(query, q => {
  chosen.value = 0
  clearTimeout(timer)
  running?.abort()
  if (ownAddress || q.trim().length < 2) { found.value = []; return }
  timer = setTimeout(async () => {
    const { signal } = (running = new AbortController())
    const has = m => props.user?.modules?.includes(m)
    const home = `users/${props.user?.email}`
    const files = has('store') ? json(`/store/api/files/search?${new URLSearchParams({ q: q.trim(), path: home, location: 'external' })}`, signal) : null
    const notes = has('brain') ? json(`/brain/api/search?${new URLSearchParams({ q: q.trim(), limit: 5 })}`, signal) : null
    const [f, n] = await Promise.allSettled([files, notes])
    if (signal.aborted) return
    const results = (f.value?.results || []).slice(0, 7).map(r => {
      const folder = r.type === 'directory' ? `${r.dir}/${r.name}` : r.dir
      return { name: r.name, kind: t('Files', 'Archivos'), icon: r.type === 'directory' ? 'folder' : 'pages', href: `/store/?${new URLSearchParams({ folder, ...(r.type === 'directory' ? {} : { select: r.name }) })}` }
    })
    const list = Array.isArray(n.value) ? n.value : n.value?.results || []
    found.value = [...results, ...list.slice(0, 5).map(x => ({ name: x.title, kind: t('Brain', 'Cerebro'), icon: 'brain', href: `/brain/notes?path=${encodeURIComponent(x.path)}` }))]
  }, 180)
})

watch(open, async value => {
  if (!value) return running?.abort()
  query.value = ''
  found.value = []
  chosen.value = 0
  await nextTick()
  field.value?.focus()
})
function move(step) {
  if (!hits.value.length) return
  chosen.value = (chosen.value + step + hits.value.length) % hits.value.length
  nextTick(() => list.value?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }))
}
function enter() {
  const hit = hits.value[chosen.value]
  if (hit) pick(hit)
}
function pick(hit, event) {
  if (hit.external) open.value = false // what there is to say shows under it
  go(hit, event)
}
</script>

<template>
  <Teleport to="body">
    <Transition name="fade">
      <div v-if="open" class="palette-back" @click.self="open = false">
        <div class="palette" role="dialog" aria-modal="true" :aria-label="t('Search', 'Buscar')" @keydown.esc="open = false" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.enter.prevent="enter">
          <input ref="field" v-model="query" type="text" :placeholder="t('What are you looking for?', '¿Qué buscas?')" :aria-label="t('Search', 'Buscar')" autocomplete="off" spellcheck="false" />
          <div ref="list" class="hits" role="listbox">
            <a v-for="(h, i) in hits" :key="h.href + h.name" :href="h.href" role="option" tabindex="-1" :aria-selected="i === chosen" @pointermove="chosen = i" @click="pick(h, $event)">
              <Icon :name="h.icon" :size="19" fallback="app" /><span>{{ h.name }}</span><small>{{ h.kind }}</small>
            </a>
            <p v-if="!hits.length">{{ t('Nothing with that name.', 'No hay nada con ese nombre.') }}</p>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.palette-back { position: fixed; inset: 0; z-index: 150; padding: 13vh 16px 16px; background: var(--dim); }
.palette { max-width: 540px; margin: 0 auto; overflow: hidden; border-radius: 24px; background: var(--float); -webkit-backdrop-filter: blur(30px); backdrop-filter: blur(30px); box-shadow: var(--sheet-shadow); }
.palette input { width: 100%; height: 60px; padding: 0 24px; border: 0; border-bottom: 1px solid var(--separator); outline: 0; background: none; font-size: 19px; }
.palette input::placeholder { color: var(--label-3); }
.hits { max-height: 48vh; overflow-y: auto; padding: 8px; }
.hits a { display: flex; align-items: center; gap: 13px; height: 46px; padding: 0 15px; border-radius: 14px; }
.hits a span { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hits a .icon { flex-shrink: 0; color: var(--label-2); }
.hits small { font-size: 14px; color: var(--label-3); }
.hits [aria-selected="true"], .hits a[aria-selected="true"] > * { color: var(--on-accent); }
.hits [aria-selected="true"] { background: var(--accent); }
.hits p { padding: 16px; color: var(--label-2); }
</style>
