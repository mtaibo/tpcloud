<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import NavBar from '@ui/NavBar.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import { api } from '@ui/api.js'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { syncLang, t } from '@ui/i18n.js'
import { heat, isLive, modeName, share, stateName, stateSince, stateTint, troubles, uses } from '@ui/machines.js'
import Machine from './Machine.vue'

const BASE = '/machines/'
const EVERY = 2000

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
  try { syncLang(await api('/auth/passkey/me')) } catch { /* the browser's language */ }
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
  <NavBar :title="machine?.name || t('Machines', 'Equipos')">
    <template #leading>
      <button v-if="chosen" class="icon-btn" type="button" :aria-label="t('Machines', 'Equipos')" @click="go('')"><Icon name="chevron-left" :size="20" :weight="2.4" /></button>
      <a v-else class="icon-btn" href="/" :aria-label="t('Back to TPCloud', 'Volver a TPCloud')"><Icon name="chevron-left" :size="20" :weight="2.4" /></a>
    </template>
    <template #trailing>
      <button v-if="!chosen && machines" class="icon-btn" type="button" :aria-label="t('Add a computer', 'Añadir un equipo')" @click="adding = true"><Icon name="plus" :size="20" :weight="2.2" /></button>
    </template>
  </NavBar>

  <main class="page">
    <p v-if="problem && machines" class="problem subheadline secondary">{{ problem }}</p>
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
      <header class="page-header"><h1 class="large-title">{{ t('Machines', 'Equipos') }}</h1></header>

      <div class="machines">
        <button v-for="m in machines" :key="m.id" type="button" class="machine" @click="go(m.id)">
          <span class="top">
            <span class="machine-icon" :class="{ away: !isLive(m) }"><Icon :name="icon(m)" :size="24" :weight="1.9" /></span>
            <span class="words">
              <span class="headline">{{ m.name }}</span>
              <span class="subheadline state">
                <i class="dot" :style="{ background: `var(--${stateTint(m)})` }" />{{ stateName(m) }}
                <span class="secondary">{{ stateSince(m) }}</span>
              </span>
            </span>
            <Icon name="chevron-right" :size="17" :weight="2.4" class="row-chevron" />
          </span>
          <span v-if="doing(m)" class="subheadline secondary">{{ doing(m) }}</span>
          <span v-if="isLive(m)" class="figures">
            <span><span class="footnote secondary">{{ t('Processor', 'Procesador') }}</span><b>{{ Math.round(m.report.cpu?.load ?? 0) }} %</b></span>
            <span><span class="footnote secondary">{{ t('Memory', 'Memoria') }}</span><b>{{ Math.round(share(m.report.memory)) }} %</b></span>
            <span v-if="m.report.cpu?.temp != null"><span class="footnote secondary">{{ t('Temperature', 'Temperatura') }}</span><b :class="heat(m.report.cpu.temp)">{{ Math.round(m.report.cpu.temp) }} °C</b></span>
          </span>
          <span v-for="text in troubles(m)" :key="text" class="footnote trouble"><Icon name="warning" :size="16" />{{ text }}</span>
        </button>
      </div>

      <ListSection v-if="!machines.some(m => !m.host)" :footer="t('Your PC tells the server when it turns on, off or changes mode.', 'Tu PC avisa al servidor cuando se enciende, se apaga o cambia de modo.')">
        <ListRow icon="plus" tint="blue" :title="t('Add a computer', 'Añadir un equipo')" clickable @click="adding = true" />
      </ListSection>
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
.problem { padding: 0 4px 12px; }
.machines { display: flex; flex-direction: column; gap: 14px; margin-bottom: 26px; }
.machine {
  display: flex; flex-direction: column; gap: 14px; width: 100%;
  padding: 18px 20px; border-radius: var(--radius-card); background: var(--cell);
  color: var(--label); text-align: left; transition: transform 0.3s var(--spring);
}
.machine:active { transform: scale(0.98); }
.top { display: flex; align-items: center; gap: 14px; }
.machine-icon { width: 48px; height: 48px; display: grid; place-items: center; flex-shrink: 0; border-radius: 14px; background: var(--indigo); color: #fff; }
.machine-icon.away { background: var(--gray); }
.words { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; overflow-wrap: anywhere; }
.state { display: flex; align-items: center; flex-wrap: wrap; gap: 0 7px; }
.dot { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; }
.figures { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.figures > span { display: flex; flex-direction: column; gap: 2px; padding: 10px 12px; border-radius: 16px; background: var(--fill-4); min-width: 0; }
.figures b { font-size: 17px; font-weight: 600; font-variant-numeric: tabular-nums; }
@media (max-width: 360px) { .figures { gap: 6px; } .figures > span { padding: 10px 8px; } .figures .footnote { font-size: 11px; } }
b.orange { color: var(--orange); }
b.red { color: var(--red); }
.trouble { display: flex; align-items: center; gap: 8px; }
.trouble .icon { color: var(--orange); flex-shrink: 0; }
.how { padding: 0 4px 14px; }
.command {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%;
  padding: 14px 16px; margin-bottom: 14px; border-radius: 16px; background: var(--fill-3); color: var(--label); font-size: 15px;
}
</style>
