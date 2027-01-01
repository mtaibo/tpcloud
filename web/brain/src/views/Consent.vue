<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { tintOf } from '../colors.js'
import { route } from '../router.js'

// An app (claude.ai, ChatGPT, Gemini…) asks to connect to the brain through OAuth: the owner,
// signed in to TPCloud, picks what it may see and do. Saying yes makes a grant like any other.

const req = ref(null)
const error = ref('')
const busy = ref(false)
const branches = ref([])
const chosen = reactive(new Set(['projects', 'topics', 'udc']))
const extra = ref('')
const form = reactive({ ceiling: 'normal', write: 'append', system: false })
const CLAIMED = { claude: 'Claude', chatgpt: 'ChatGPT', codex: 'Codex', gemini: 'Gemini', cursor: 'Cursor' }

const writeOptions = computed(() => [
  { value: 'none', label: t('Read', 'Leer') },
  { value: 'append', label: t('Add', 'Añadir') },
  { value: 'propose', label: t('Propose', 'Proponer') },
  { value: 'write', label: t('Write', 'Escribir') },
])
const writeHelp = computed(() => ({
  none: t('It only reads.', 'Solo lee.'),
  append: t('It can save captures and your sessions («guarda el progreso»), nothing else.', 'Puede guardar capturas y tus sesiones («guarda el progreso»), nada más.'),
  propose: t('Its changes to notes wait for your approval.', 'Sus cambios en notas esperan tu aprobación.'),
  write: t('It can change notes. Each change is recorded and can be undone.', 'Puede cambiar notas. Cada cambio queda registrado y se puede deshacer.'),
}))
const NAMES = {
  projects: ['Projects', 'Proyectos'], topics: ['Topics and your views', 'Temas y tus opiniones'], udc: ['University', 'Universidad'],
  me: ['About you (profile, people, history)', 'Sobre ti (perfil, personas, historia)'], journal: ['Journal', 'Diario'],
  inbox: ['Inbox', 'Bandeja'], manual: ['The manual (always readable)', 'El manual (siempre legible)'],
}

async function decide(yes) {
  busy.value = true
  try {
    const allow = [...chosen].filter(b => b !== 'manual').map(b => `${b}/**`)
    for (const line of extra.value.split(/[\n,]/).map(s => s.trim()).filter(Boolean)) allow.push(line)
    const rid = encodeURIComponent(route.query.r || '')
    const r = yes
      ? await send('POST', `/oauth/requests/${rid}/approve`, { allow, ceiling: form.ceiling, write: form.write, system: form.system })
      : await send('POST', `/oauth/requests/${rid}/deny`)
    window.location.href = r.redirect
  } catch (e) {
    error.value = e.message
    busy.value = false
  }
}

function toggle(b) {
  if (chosen.has(b)) chosen.delete(b)
  else chosen.add(b)
}

onMounted(async () => {
  try {
    const [r, tree] = await Promise.all([get(`/oauth/requests/${encodeURIComponent(route.query.r || '')}`), get('/tree')])
    req.value = r
    const tops = [...new Set(tree.map(n => (n.path.includes('/') ? n.path.split('/')[0] : null)).filter(Boolean))]
    branches.value = tops.filter(b => b !== 'manual').sort()
    if (r.existing) {
      chosen.clear()
      for (const p of r.existing.allow) {
        const b = p.replace(/\/\*\*$/, '')
        if (tops.includes(b)) chosen.add(b)
        else extra.value += (extra.value ? '\n' : '') + p
      }
      Object.assign(form, { ceiling: r.existing.ceiling, write: r.existing.write, system: r.existing.system })
    }
  } catch (e) {
    error.value = e.message
  }
})
</script>

<template>
  <div class="consent">
    <div class="box">
      <div class="logos">
        <span class="logo app"><b v-if="req">{{ req.client.name.trim().charAt(0).toUpperCase() }}</b><Icon v-else name="app" :size="30" /></span>
        <Icon name="link" :size="20" class="tertiary" />
        <span class="logo brain"><Icon name="brain" :size="30" :weight="2" /></span>
      </div>

      <div v-if="!req && !error" class="centre"><Spinner /></div>
      <p v-if="error" class="callout danger">{{ error }}</p>

      <template v-if="req">
        <h1 class="title-2">{{ t(`${req.client.name} wants to use your brain`, `${req.client.name} quiere usar tu cerebro`) }}</h1>
        <p class="subheadline secondary">{{ t('After you allow it, you’ll go back to', 'Cuando lo permitas, volverás a') }} <b>{{ req.redirect_host }}</b>.
          {{ req.existing ? t('It was connected before: these are its current permissions.', 'Ya estaba conectada: estos son sus permisos actuales.') : '' }}</p>

        <p v-if="req.claims" class="footnote note warn claims"><Icon name="warning" :size="13" /> {{ t(
          `It calls itself ${CLAIMED[req.claims] || req.claims}, but it would send you back to ${req.redirect_host}, which isn't theirs. If you didn't start this from ${CLAIMED[req.claims] || req.claims} yourself, deny it.`,
          `Dice ser ${CLAIMED[req.claims] || req.claims}, pero te devolvería a ${req.redirect_host}, que no es suyo. Si no lo has empezado tú desde ${CLAIMED[req.claims] || req.claims}, recházalo.`) }}</p>

        <h2 class="label">{{ t('What it may see', 'Qué puede ver') }}</h2>
        <div class="card list">
          <label v-for="b in branches" :key="b" class="check">
            <input type="checkbox" :checked="chosen.has(b)" @change="toggle(b)" />
            <i :style="{ background: `var(--${tintOf(b + '/x')})` }" />
            <span class="check-name">{{ NAMES[b] ? t(...NAMES[b]) : b }}</span>
            <span class="mono footnote tertiary">{{ b }}/</span>
          </label>
        </div>
        <textarea v-model="extra" class="extra" rows="2" :placeholder="t('Other branches, one per line (e.g. udc/sistemas-operativos/**)', 'Otras ramas, una por línea (p. ej. udc/sistemas-operativos/**)')" />
        <div class="toggle-row"><span>{{ t('Also your private notes', 'También tus notas privadas') }}</span><Toggle :model-value="form.ceiling === 'private'" @update:model-value="v => form.ceiling = v ? 'private' : 'normal'" /></div>
        <p class="footnote secondary note"><Icon name="lock" :size="13" /> {{ t('Notes marked secret never reach any app.', 'Las notas marcadas como secretas nunca llegan a ninguna app.') }}</p>

        <h2 class="label">{{ t('What it may write', 'Qué puede escribir') }}</h2>
        <Segmented v-model="form.write" :options="writeOptions" />
        <p class="footnote secondary note">{{ writeHelp[form.write] }}</p>
        <div class="toggle-row"><span>{{ t('May change the brain’s rules', 'Puede cambiar las reglas del cerebro') }}</span><Toggle v-model="form.system" /></div>
        <p v-if="form.system" class="footnote note warn">{{ t('Only for an app you fully trust: the rules tell every AI how to behave.', 'Solo para una app de total confianza: las reglas dicen a todas las IAs cómo comportarse.') }}</p>

        <div class="buttons">
          <button type="button" class="btn btn-prominent" :disabled="busy" @click="decide(true)">{{ t('Allow', 'Permitir') }}</button>
          <button type="button" class="btn btn-glass" :disabled="busy" @click="decide(false)">{{ t('Don’t allow', 'No permitir') }}</button>
        </div>
        <p class="footnote tertiary note">{{ t('You can change or remove this any time in Brain → Connections.', 'Puedes cambiarlo o quitarlo cuando quieras en Cerebro → Conexiones.') }}</p>
      </template>
    </div>
  </div>
</template>

<style scoped>
.consent { min-height: 100dvh; display: flex; justify-content: center; padding: 6vh 16px 40px; }
.box { width: 100%; max-width: 480px; display: flex; flex-direction: column; gap: 10px; }
.logos { display: flex; align-items: center; justify-content: center; gap: 14px; margin-bottom: 12px; }
.logo { width: 64px; height: 64px; border-radius: 16px; display: grid; place-items: center; overflow: hidden; }
.logo.app { background: var(--cell); color: var(--label-2); box-shadow: 0 0 0 0.5px var(--separator); }
.logo.app b { font-size: 28px; font-weight: 700; color: var(--label); }
.logo.brain { color: #fff; background: linear-gradient(180deg, #c77dff, #8e44ec); }
h1 { text-align: center; }
.box > .subheadline { text-align: center; margin-bottom: 8px; }
.label { margin: 16px 4px 2px; font-size: 13px; font-weight: 600; color: var(--label-2); }
.list { padding: 4px 0; border-radius: 18px; background: var(--cell); }
.check { display: grid; grid-template-columns: 22px 10px 1fr auto; gap: 10px; align-items: center; padding: 10px 16px; border-bottom: 0.5px solid var(--separator); font-size: 15px; }
.check:last-child { border-bottom: 0; }
.check i { width: 9px; height: 9px; border-radius: 50%; }
.check input { width: 18px; height: 18px; accent-color: var(--accent); }
.extra { padding: 10px 13px; border: 0; border-radius: 12px; background: var(--cell); font: 13px/1.45 ui-monospace, "SF Mono", Menlo, monospace; color: var(--label); resize: vertical; outline: none; box-shadow: 0 0 0 0.5px var(--separator); }
.toggle-row { display: flex; align-items: center; justify-content: space-between; padding: 10px 16px; border-radius: 14px; background: var(--cell); font-size: 15px; }
.note { padding: 0 4px; display: flex; gap: 5px; align-items: center; }
.warn { color: var(--orange); }
.claims { color: var(--red); align-items: flex-start; margin-bottom: 8px; }
.buttons { display: flex; flex-direction: column; gap: 8px; margin-top: 18px; }
.buttons .btn { height: 50px; font-size: 17px; }
.centre { display: grid; place-items: center; padding: 30px; }
</style>
