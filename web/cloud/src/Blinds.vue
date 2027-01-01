<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import BlindWindow from '@ui/BlindWindow.vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// The blinds used every day, as the windows they are: drag one and it goes there. Stays away if
// the house doesn't answer.
const props = defineProps({ user: { type: Object, required: true } })

// Worth a place here (tphome ids); the others are in Casa. A server without these shows its first three.
const PINNED = ['B0101', 'B0102', 'B0301']

const all = ref([])
const held = reactive({}) // id -> where the finger is
const sent = reactive({}) // id -> where it was sent, until it arrives

const blinds = computed(() => {
  const chosen = PINNED.map(id => all.value.find(b => b.id === id)).filter(Boolean)
  return chosen.length ? chosen : all.value.slice(0, 3)
})
const real = b => Math.min(100, Math.max(0, Math.round(b.state?.position ?? 0)))
const usable = b => Boolean(b.connection?.online && (!b.locked || props.user.is_admin))
const target = b => sent[b.id] ?? null

function says(b) {
  if (!b.connection?.online) return t('Offline', 'Sin conexión')
  if (held[b.id] === undefined && b.state?.motor_state) return t('Moving…', 'Moviéndose…')
  const p = held[b.id] ?? real(b)
  return p >= 97 ? t('Open', 'Abierta') : p <= 3 ? t('Closed', 'Cerrada') : p > 60 ? t('Almost open', 'Casi abierta') : p < 30 ? t('Almost closed', 'Casi cerrada') : t('Half open', 'A medias')
}

let soon = null
async function load() {
  if (document.hidden) return
  try {
    all.value = await api('/home/api/devices/blinds')
    for (const b of all.value) if (sent[b.id] !== undefined && Math.abs(sent[b.id] - real(b)) < 2) delete sent[b.id]
  } catch {
    all.value = []
  }
}
async function send(b, position) {
  delete held[b.id]
  sent[b.id] = position
  try {
    await api(`/home/api/commands/${b.id}/set/${position}`, { method: 'POST' })
  } catch {
    delete sent[b.id]
    toast(t(`${b.name} didn’t respond`, `${b.name} no ha respondido`), 'warning')
  }
  clearTimeout(soon)
  soon = setTimeout(load, 1200)
}
async function stop(b) {
  delete sent[b.id]
  try {
    await api(`/home/api/commands/${b.id}/stop`, { method: 'POST' })
  } catch {
    toast(t(`${b.name} didn’t respond`, `${b.name} no ha respondido`), 'warning')
  }
  load()
}

const movable = computed(() => blinds.value.filter(b => b.connection?.online && !b.locked))
const lower = computed(() => movable.value.some(b => (sent[b.id] ?? real(b)) > 3))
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
onMounted(() => {
  load()
  timer = setInterval(load, 4000)
  document.addEventListener('visibilitychange', load)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  clearTimeout(soon)
  document.removeEventListener('visibilitychange', load)
})
</script>

<template>
  <section v-if="blinds.length" class="pane block">
    <header>
      <h2><a href="/home/">{{ t('At home', 'En casa') }}</a></h2>
      <button v-if="movable.length > 1" type="button" @click="together">{{ lower ? t('Lower these', 'Bajar estas') : t('Raise these', 'Subir estas') }}</button>
    </header>
    <div class="rooms">
      <div v-for="b in blinds" :key="b.id">
        <BlindWindow
          :position="held[b.id] ?? real(b)"
          :target="target(b)"
          :label="b.name"
          :disabled="!usable(b)"
          @drag-start="p => { held[b.id] = p }"
          @drag-move="p => { held[b.id] = p }"
          @drag-end="p => send(b, p)"
        />
        <div class="room">
          <div><b>{{ b.name }}</b><small>{{ says(b) }}</small></div>
          <button v-if="b.state?.motor_state" type="button" class="round" :aria-label="t(`Stop ${b.name}`, `Parar ${b.name}`)" :title="t('Stop', 'Parar')" @click="stop(b)"><Icon name="stop" :size="17" /></button>
          <button v-else-if="user.is_admin" type="button" class="round" :class="{ on: b.locked }" :aria-pressed="!!b.locked" :aria-label="t(`Lock ${b.name}`, `Bloquear ${b.name}`)" :title="b.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')" @click="lock(b)"><Icon :name="b.locked ? 'lock' : 'lock-open'" :size="18" /></button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.rooms { display: grid; grid-template-columns: repeat(auto-fit, minmax(0, 1fr)); gap: 16px; }
.room { display: flex; align-items: center; gap: 6px; margin-top: 10px; }
.room > div { flex: 1; min-width: 0; }
.room b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room small { display: block; font-size: 14px; color: var(--label-2); }
.round { flex-shrink: 0; width: 38px; height: 38px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.round.on { color: var(--accent); }
@media (max-width: 600px) { .rooms { gap: 10px; } .rooms :deep(.window) { height: 158px; } .round { width: 32px; } }
</style>
