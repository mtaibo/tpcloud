<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import Icon from '@ui/Icon.vue'
import AppBar from '@ui/AppBar.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import { api } from '@ui/api.js'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { syncLang, t } from '@ui/i18n.js'
import { heat, isLive, modeName, share, stateName, stateSince, stateTint, troubles, uses } from '@ui/machines.js'
import Machine from './Machine.vue'

const BASE = '/machines/'
const EVERY = 2000

const user = ref(null)
const machines = ref(null)
const problem = ref('')
const adding = ref(false)

// Each machine has its address (/machines/<id>), so it can be opened directly and Back works.
const idHere = () => decodeURIComponent(window.location.pathname.slice(BASE.length).replace(/\/$/, ''))
const chosen = ref(idHere())
const machine = computed(() => machines.value?.find(m => m.id === chosen.value))

function go(id) {
  window.history.pushState(null, '', BASE + encodeURIComponent(id))
  chosen.value = id
  window.scrollTo(0, 0)
}
const onBack = () => { chosen.value = idHere() }

let timer = null
let gone = false
async function load() {
  clearTimeout(timer)
  if (!document.hidden) {
    try {
      // `live`: someone's looking, so the machines report every couple of seconds.
      machines.value = await api('/machines/api/machines?live=true')
      problem.value = ''
    } catch (e) {
      problem.value = e.status === 403
        ? t('Only an admin can see the machines.', 'Solo un administrador puede ver los equipos.')
        : t('The server isn’t answering. Trying again…', 'El servidor no responde. Reintentando…')
    }
  }
  clearTimeout(timer)
  if (!gone) timer = setTimeout(load, EVERY)
}
const onVisible = () => { if (!document.hidden) load() }

onMounted(async () => {
  window.addEventListener('popstate', onBack)
  document.addEventListener('visibilitychange', onVisible)
  load()
  try {
    user.value = await api('/auth/passkey/me')
    syncLang(user.value)
  } catch { /* the browser's language */ }
})
onBeforeUnmount(() => {
  gone = true
  clearTimeout(timer)
  window.removeEventListener('popstate', onBack)
  document.removeEventListener('visibilitychange', onVisible)
})

const icon = m => (m.host ? 'server' : m.report?.kind === 'laptop' ? 'laptop' : 'desktop')
const doing = m => [modeName(m), ...uses(m).map(u => u.text)].filter(Boolean).join(' · ')

async function rename(m) {
  const name = await prompt({ title: t('Rename', 'Cambiar nombre'), value: m.name, confirm: t('Save', 'Guardar') })
  if (!name || name === m.name) return
  try {
    await api(`/machines/api/machines/${m.id}`, { method: 'PATCH', body: { name } })
    load()
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function remove(m) {
  const sure = await confirmDestructive(
    t(`Remove “${m.name}”?`, `¿Quitar «${m.name}»?`),
    t('It stops being tracked here. Nothing changes on the computer itself.', 'Dejará de seguirse aquí. En el propio equipo no cambia nada.'),
    t('Remove', 'Quitar'),
  )
  if (!sure) return
  try {
    await api(`/machines/api/machines/${m.id}`, { method: 'DELETE' })
    go('')
    load()
  } catch (e) {
    toast(e.message, 'warning')
  }
}

const COMMAND = 'tpcloud machines add'
async function copy() {
  try {
    await navigator.clipboard.writeText(COMMAND)
    toast(t('Copied', 'Copiado'))
  } catch {
    toast(t('Couldn’t copy it', 'No se ha podido copiar'), 'warning')
  }
}
</script>

<template>
  <AppBar :user="user" />

  <main>
    <button v-if="chosen" type="button" class="up" @click="go('')"><Icon name="chevron-left" :size="18" />{{ t('Computers', 'Equipos') }}</button>
    <p v-if="problem && machines" class="problem secondary">{{ problem }}</p>
    <div v-if="!machines" class="empty">
      <template v-if="problem"><Icon name="warning" :size="44" class="empty-icon" /><p>{{ problem }}</p></template>
      <Spinner v-else :size="26" />
    </div>

    <Machine v-else-if="machine" :machine="machine" @rename="rename(machine)" @remove="remove(machine)" />

    <div v-else-if="chosen" class="empty">
      <Icon name="desktop" :size="44" class="empty-icon" />
      <h3>{{ t('It’s not here', 'No está aquí') }}</h3>
      <p>{{ t('That computer was removed.', 'Ese equipo se ha quitado.') }}</p>
    </div>

    <template v-else>
      <header>
        <h1>{{ t('Computers', 'Equipos') }}</h1>
        <button type="button" class="btn btn-prominent" @click="adding = true"><Icon name="plus" :size="19" />{{ t('Add a computer', 'Añadir un equipo') }}</button>
      </header>

      <div class="machines">
        <button v-for="m in machines" :key="m.id" type="button" class="machine pane" @click="go(m.id)">
          <span class="top">
            <Icon :name="icon(m)" :size="30" :weight="1.6" class="what" :class="{ away: !isLive(m) }" />
            <span class="words">
              <b>{{ m.name }}</b>
              <span class="state">
                <i class="dot" :style="{ background: `var(--${stateTint(m)})` }" />{{ stateName(m) }}
                <span class="secondary">{{ stateSince(m) }}</span>
              </span>
            </span>
            <Icon name="chevron-right" :size="18" class="go" />
          </span>
          <span v-if="doing(m)" class="secondary">{{ doing(m) }}</span>
          <span v-if="isLive(m)" class="figures">
            <span><span>{{ t('Processor', 'Procesador') }}</span><b>{{ Math.round(m.report.cpu?.load ?? 0) }} %</b></span>
            <span><span>{{ t('Memory', 'Memoria') }}</span><b>{{ Math.round(share(m.report.memory)) }} %</b></span>
            <span v-if="m.report.cpu?.temp != null"><span>{{ t('Temperature', 'Temperatura') }}</span><b :class="heat(m.report.cpu.temp)">{{ Math.round(m.report.cpu.temp) }} °C</b></span>
          </span>
          <span v-for="text in troubles(m)" :key="text" class="trouble"><Icon name="warning" :size="16" />{{ text }}</span>
        </button>
      </div>

      <p v-if="!machines.some(m => !m.host)" class="secondary">{{ t('Your PC tells the server when it turns on, off or changes mode.', 'Tu PC avisa al servidor cuando se enciende, se apaga o cambia de modo.') }}</p>
    </template>
  </main>

  <Sheet v-model:open="adding" :title="t('Add a computer', 'Añadir un equipo')">
    <p class="how">{{ t('On that computer, with TPCloud installed and signed in as an admin, run this in the terminal:', 'En ese equipo, con TPCloud instalado y la sesión de un administrador iniciada, ejecuta esto en la terminal:') }}</p>
    <button type="button" class="command mono" @click="copy"><span>{{ COMMAND }}</span><Icon name="copy" :size="18" /></button>
    <p class="how footnote secondary">{{ t('It appears here a few seconds later. For Linux and Mac.', 'Aparecerá aquí a los pocos segundos. Para Linux y Mac.') }}</p>
  </Sheet>
  <AlertHost />
</template>

<style scoped>
main { width: min(1240px, 100% - 48px); margin: 0 auto; padding: calc(var(--bar) + 8px) 0 calc(28px + var(--under-nav)); }
header { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 42px; margin-bottom: 20px; }
h1 { font-size: 30px; line-height: 1.12; font-weight: 600; letter-spacing: -0.025em; }
header .btn { gap: 8px; min-height: 42px; padding: 0 18px 0 14px; font-size: 15px; }
.up { display: flex; align-items: center; gap: 6px; height: 38px; margin: 0 0 8px -8px; padding: 0 14px 0 8px; border-radius: 999px; font-size: 15px; color: var(--label-2); }
.up:hover { background: var(--fill-3); color: var(--label); }
.problem { padding-bottom: 14px; }
.machines { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: 16px; margin-bottom: 20px; }
.machine { display: flex; flex-direction: column; gap: 18px; padding: 22px 24px; text-align: left; }
.machine:hover .go { color: var(--label); }
.top { display: flex; align-items: center; gap: 16px; }
.what.away { color: var(--label-3); }
.go { color: var(--label-3); }
.words { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; overflow-wrap: anywhere; }
.words b { font-size: 20px; font-weight: 600; letter-spacing: -0.015em; }
.state { display: flex; align-items: center; flex-wrap: wrap; gap: 0 7px; font-size: 15px; }
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.figures { display: flex; flex-wrap: wrap; gap: 10px 34px; }
.figures > span { display: flex; flex-direction: column-reverse; }
.figures span span { font-size: 14px; color: var(--label-2); }
.figures b { font-size: 26px; line-height: 1.15; font-weight: 600; letter-spacing: -0.025em; }
b.orange { color: var(--orange); }
b.red { color: var(--red); }
.trouble { display: flex; align-items: center; gap: 9px; font-size: 15px; }
.trouble .icon { color: var(--orange); flex-shrink: 0; }
.how { padding: 0 4px 14px; }
.command { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; padding: 14px 18px; margin-bottom: 14px; border-radius: 16px; background: var(--fill-3); font-size: 15px; }
@media (max-width: 767px) { main { width: auto; padding: calc(68px + env(safe-area-inset-top)) 16px var(--under-nav); } h1 { font-size: 26px; } }
</style>
