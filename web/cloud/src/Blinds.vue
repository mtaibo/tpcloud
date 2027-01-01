<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import BlindWindow from '@ui/BlindWindow.vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { go, halt, motion, report } from '@ui/blindMotion.js'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'
import Lamps from './Lamps.vue'

// The blinds used every day, as the windows they are (drag one and it goes there), and beside them
// the lights of the rooms used every day. Stays away if the house doesn't answer.
const props = defineProps({ user: { type: Object, required: true } })

// Worth a place here (tphome ids); the others are in Casa. A server without these shows its first three.
const PINNED = ['B0101', 'B0102', 'B0301']
const LIT = ['01', '03'] // rooms, as their lights' ids say them: L0301 is in 03

const all = ref([])
const lights = ref([])
const loaded = ref(false)

const blinds = computed(() => {
  const chosen = PINNED.map(id => all.value.find(b => b.id === id)).filter(Boolean)
  return chosen.length ? chosen : all.value.slice(0, 3)
})
// «Habitación» says little here, and there's no room for it.
const short = name => name.replace(/^Habitación /, '')
// Each room with its lights: what their names share is the room's, what's left is each lamp's.
const rooms = computed(() => {
  const zones = new Map()
  for (const l of lights.value) zones.set(l.id.slice(1, 3), [...(zones.get(l.id.slice(1, 3)) || []), l])
  const chosen = LIT.filter(z => zones.has(z))
  return (chosen.length ? chosen : [...zones.keys()].slice(0, 2)).map(z => {
    const lamps = zones.get(z).slice(0, 3)
    const words = lamps.map(l => l.name.split(' '))
    const shared = lamps.length > 1 ? words[0].filter(w => words.every(list => list.includes(w))) : words[0]
    return {
      id: z,
      name: short(shared.join(' ')) || lamps[0].name,
      lamps: lamps.map((l, i) => ({ id: l.id, name: words[i].filter(w => !shared.includes(w)).join(' ') || l.name, on: lit(l), online: Boolean(l.connection?.online), usable: usable(l) })),
    }
  })
})
// What was just asked of a light counts until the house says it, or a few seconds pass.
const asked = ref({})
const lit = l => asked.value[l.id] ?? Boolean(l.state?.on)
function heard(l) {
  if (asked.value[l.id] === Boolean(l.state?.on)) delete asked.value[l.id]
}
async function light(lamp, on) {
  asked.value[lamp.id] = on
  setTimeout(() => { if (asked.value[lamp.id] === on) delete asked.value[lamp.id] }, 6000)
  try {
    await api(`/home/api/commands/${lamp.id}/${on ? 'on' : 'off'}`, { method: 'POST' })
  } catch {
    delete asked.value[lamp.id]
    toast(t(`${lamp.name} didn’t respond`, `${lamp.name} no ha respondido`), 'warning')
  }
}
const someOn = r => r.lamps.some(l => l.on && l.online)
function whole(r) {
  const on = !someOn(r)
  r.lamps.filter(l => l.usable && l.on !== on).forEach(l => light(l, on))
}
function saysLit(r) {
  const online = r.lamps.filter(l => l.online)
  const on = online.filter(l => l.on)
  if (!online.length) return t('Offline', 'Sin conexión')
  if (!on.length) return t('Off', 'Apagado')
  return on.length === r.lamps.length ? t('On', 'Encendido') : on.map(l => l.name).join(', ')
}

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
    const [blindsNow, lightsNow] = await Promise.all([api('/home/api/devices/blinds'), api('/home/api/devices/lights').catch(() => [])])
    all.value = blindsNow
    lights.value = lightsNow.filter(l => l.state)
    lights.value.forEach(heard)
    for (const b of all.value) report(b.id, b.state, b.prefs, live)
  } catch {
    all.value = []
    lights.value = []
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
    const l = lights.value.find(l => l.id === data?.id)
    const b = l || all.value.find(b => b.id === data?.id)
    if (!b) return
    if (event === 'device_state') {
      b.state = data.state
      if (l) heard(l)
      else report(b.id, b.state, b.prefs)
    }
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
  if ((all.value.length || lights.value.length) && !gone) listen()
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
  <section v-if="blinds.length || rooms.length || !loaded" class="pane block">
    <header>
      <h2><a href="/home/">{{ t('At home', 'En casa') }}</a></h2>
      <button v-if="movable.length > 1" type="button" @click="together">{{ lower ? t('Lower these', 'Bajar estas') : t('Raise these', 'Subir estas') }}</button>
    </header>
    <div class="rooms">
      <div v-if="blinds.length" class="group">
        <div v-for="b in blinds" :key="b.id" class="blind">
          <BlindWindow
            :position="shown(b)"
            :target="motion[b.id]?.target ?? null"
            :label="b.name"
            :disabled="!usable(b)"
            @set="p => send(b, p)"
          />
          <div class="room">
            <b :title="b.name">{{ short(b.name) }}</b><small>{{ says(b) }}</small>
            <button v-if="going(b)" type="button" class="round" :aria-label="t(`Stop ${b.name}`, `Parar ${b.name}`)" :title="t('Stop', 'Parar')" @click="stop(b)"><Icon name="stop" :size="17" /></button>
            <button v-else-if="user.is_admin" type="button" class="round" :class="{ on: b.locked }" :aria-pressed="!!b.locked" :aria-label="t(`Lock ${b.name}`, `Bloquear ${b.name}`)" :title="b.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')" @click="lock(b)"><Icon :name="b.locked ? 'lock' : 'lock-open'" :size="18" /></button>
          </div>
        </div>
      </div>
      <div v-if="rooms.length" class="group lit">
        <div v-for="r in rooms" :key="r.id" class="blind">
          <Lamps :name="r.name" :lamps="r.lamps" @set="light" />
          <div class="room">
            <b>{{ r.name }}</b><small>{{ saysLit(r) }}</small>
            <button v-if="r.lamps.length > 1 && r.lamps.some(l => l.usable)" type="button" class="round" :class="{ on: someOn(r) }" :aria-label="someOn(r) ? t(`Turn off ${r.name}`, `Apagar ${r.name}`) : t(`Turn on ${r.name}`, `Encender ${r.name}`)" :title="someOn(r) ? t('Turn both off', 'Apagar todo') : t('Turn both on', 'Encender todo')" @click="whole(r)"><Icon name="lightbulb" :size="18" /></button>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.block { display: flex; flex-direction: column; }
.rooms { flex: 1; display: flex; gap: 14px; min-height: 0; }
.group { flex: 3.3; display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 14px; min-width: 0; }
.group.lit { flex: 2; }
.blind { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.blind :deep(.window), .blind :deep(.walls) { flex: 1; height: auto; min-height: 82px; }
.room { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; column-gap: 4px; margin-top: 7px; }
.room b { grid-column: 1 / -1; font-weight: 600; line-height: 1.3; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room small { min-height: 28px; align-content: center; font-size: 14px; line-height: 1.2; color: var(--label-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.round { width: 30px; height: 30px; margin: -1px -6px -1px 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.round.on { color: var(--accent); }
@media (max-width: 1099px) {
  .rooms { flex-direction: column; }
  .blind :deep(.window), .blind :deep(.walls) { flex: none; height: 104px; }
}
@media (max-width: 767px) {
  .group { gap: 10px; }
  .blind :deep(.window) { height: 150px; }
  .room { align-items: start; }
  .room small { white-space: normal; padding-top: 2px; }
  .round { width: 34px; height: 34px; }
}
</style>
