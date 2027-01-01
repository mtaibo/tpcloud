<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import BlindWindow from '@ui/BlindWindow.vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { go, halt, motion, report } from '@ui/blindMotion.js'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// The blinds used every day, as the windows they are: drag one and it goes there. Stays away if
// the house doesn't answer.
const props = defineProps({ user: { type: Object, required: true } })

// Worth a place here (tphome ids); the others are in Casa. A server without these shows its first three.
const PINNED = ['B0101', 'B0102', 'B0301']

const all = ref([])
const loaded = ref(false)

const blinds = computed(() => {
  const chosen = PINNED.map(id => all.value.find(b => b.id === id)).filter(Boolean)
  return chosen.length ? chosen : all.value.slice(0, 3)
})
const shown = b => motion[b.id]?.shown ?? 0
const going = b => motion[b.id]?.going ?? 0
const usable = b => Boolean(b.connection?.online && (!b.locked || props.user.is_admin))

function says(b) {
  if (!b.connection?.online) return t('Offline', 'Sin conexión')
  if (going(b)) return going(b) > 0 ? t('Going up…', 'Subiendo…') : t('Going down…', 'Bajando…')
  const p = shown(b)
  return p >= 97 ? t('Open', 'Abierta') : p <= 3 ? t('Closed', 'Cerrada') : p > 60 ? t('Almost open', 'Casi abierta') : p < 30 ? t('Almost closed', 'Casi cerrada') : t('Half open', 'A medias')
}

async function load() {
  if (document.hidden) return
  try {
    all.value = await api('/home/api/devices/blinds')
    for (const b of all.value) report(b.id, b.state, b.prefs, live)
  } catch {
    all.value = []
  }
  loaded.value = true
}

// The house says each step of a blind as it moves; without this, it's asked every few seconds.
let socket = null
let live = false
let again = null
let gone = false
function listen() {
  socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/home/api/ws`)
  socket.onopen = () => { live = true }
  socket.onmessage = e => {
    const { event, data } = JSON.parse(e.data)
    const b = all.value.find(b => b.id === data?.id)
    if (!b) return
    if (event === 'device_state') { b.state = data.state; report(b.id, b.state, b.prefs) }
    if (event === 'device_lock') b.locked = data.locked
    if (event === 'device_online' || event === 'device_offline') b.connection = { ...b.connection, online: event === 'device_online' }
  }
  socket.onclose = () => {
    live = false
    if (!gone) again = setTimeout(listen, 5000)
  }
}

async function order(b, path) {
  try {
    await api(`/home/api/commands/${b.id}/${path}`, { method: 'POST' })
  } catch {
    halt(b.id)
    toast(t(`${b.name} didn’t respond`, `${b.name} no ha respondido`), 'warning')
  }
}
function send(b, position) {
  go(b.id, position)
  order(b, `set/${position}`)
}
function stop(b) {
  halt(b.id)
  order(b, 'stop')
}

const movable = computed(() => blinds.value.filter(b => b.connection?.online && !b.locked))
const lower = computed(() => movable.value.some(b => (motion[b.id]?.target ?? shown(b)) > 3))
function together() {
  const to = lower.value ? 0 : 100
  movable.value.forEach(b => send(b, to))
}

// Admins only (tphome checks it too): a locked blind ignores its wall switch and everybody else.
async function lock(b) {
  try {
    await api(`/home/api/admin/${b.id}/${b.locked ? 'unlock' : 'lock'}`, { method: 'POST' })
    toast(b.locked ? t(`${b.name} unlocked`, `${b.name} desbloqueada`) : t(`${b.name} locked`, `${b.name} bloqueada`))
  } catch (e) {
    toast(e.message, 'warning')
  }
  load()
}

let timer = null
onMounted(async () => {
  document.addEventListener('visibilitychange', load)
  timer = setInterval(load, 4000)
  await load()
  if (all.value.length && !gone) listen()
})
onBeforeUnmount(() => {
  clearInterval(timer)
  gone = true
  clearTimeout(again)
  socket?.close()
  document.removeEventListener('visibilitychange', load)
})
</script>

<template>
  <section v-if="blinds.length || !loaded" class="pane block">
    <header>
      <h2><a href="/home/">{{ t('At home', 'En casa') }}</a></h2>
      <button v-if="movable.length > 1" type="button" @click="together">{{ lower ? t('Lower these', 'Bajar estas') : t('Raise these', 'Subir estas') }}</button>
    </header>
    <div class="rooms">
      <div v-for="b in blinds" :key="b.id" class="blind">
        <BlindWindow
          :position="shown(b)"
          :target="motion[b.id]?.target ?? null"
          :label="b.name"
          :disabled="!usable(b)"
          @set="p => send(b, p)"
        />
        <div class="room">
          <div><b>{{ b.name }}</b><small>{{ says(b) }}</small></div>
          <button v-if="going(b)" type="button" class="round" :aria-label="t(`Stop ${b.name}`, `Parar ${b.name}`)" :title="t('Stop', 'Parar')" @click="stop(b)"><Icon name="stop" :size="17" /></button>
          <button v-else-if="user.is_admin" type="button" class="round" :class="{ on: b.locked }" :aria-pressed="!!b.locked" :aria-label="t(`Lock ${b.name}`, `Bloquear ${b.name}`)" :title="b.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')" @click="lock(b)"><Icon :name="b.locked ? 'lock' : 'lock-open'" :size="18" /></button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.block { display: flex; flex-direction: column; }
.rooms { flex: 1; display: grid; grid-template-columns: repeat(auto-fit, minmax(0, 1fr)); gap: 16px; min-height: 0; }
.blind { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.blind :deep(.window) { flex: 1; height: auto; min-height: 84px; }
.room { display: flex; align-items: center; gap: 6px; margin-top: 8px; }
.room > div { flex: 1; min-width: 0; }
.room b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room small { display: block; font-size: 14px; color: var(--label-2); }
.round { flex-shrink: 0; width: 38px; height: 38px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.round.on { color: var(--accent); }
@media (max-width: 767px) { .rooms { gap: 10px; } .blind :deep(.window) { flex: none; height: 150px; } .round { width: 32px; } }
</style>
