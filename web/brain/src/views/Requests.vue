<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import { t } from '@ui/i18n.js'
import { question } from '@ui/requests.js'

import { get, send } from '../api.js'
import { openNote } from '../router.js'
import { refreshStatus } from '../state.js'

// What the AIs ask, one question at a time and in plain words: what each one wants, why, and a yes or
// a no. The others wait underneath, and any of them can be answered first.
const items = ref([])
const loading = ref(true)
const error = ref('')
const busy = ref(false)
const chosen = ref('')

const now = computed(() => items.value.find(p => p.id === chosen.value) || items.value[0])
const ask = computed(() => now.value && question(now.value))
const rest = computed(() => items.value.filter(p => p !== now.value))

const body = text => (text || '').replace(/^---[\s\S]*?---\n?/, '').trim()

async function load() {
  try {
    items.value = await get('/proposals')
    error.value = ''
  } catch (e) { error.value = e.message } finally { loading.value = false }
}

async function answer(duration) {
  const p = now.value
  busy.value = true
  try {
    if (duration) await send('POST', `/requests/${p.id}/approve`, { duration })
    else await send('POST', `/proposals/${p.id}/reject`)
    toast(duration ? t('Done', 'Hecho') : t('Okay, no', 'Vale, no'))
    items.value = items.value.filter(x => x !== p)
    refreshStatus()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1>{{ t('Questions', 'Preguntas') }}</h1>
      <p>{{ t('What the AIs need your permission for. Nothing happens until you say yes.', 'Para lo que las IA necesitan tu permiso. No pasa nada hasta que digas que sí.') }}</p>
    </header>
    <p v-if="error" class="callout danger">{{ error }}</p>

    <article v-if="now" :key="now.id" class="ask">
      <h2>{{ ask.title }}</h2>
      <p v-if="ask.detail" class="why">{{ ask.detail }}</p>
      <div v-if="now.kind === 'edit'" class="change">
        <section v-if="now.current !== null"><b>{{ t('Now', 'Ahora') }}</b><pre>{{ body(now.current) }}</pre></section>
        <section><b>{{ now.current === null ? t('The new note', 'La nota nueva') : t('It would say', 'Diría') }}</b><pre>{{ body(now.content) }}</pre></section>
      </div>
      <div class="answers">
        <button type="button" class="yes" :disabled="busy" @click="answer(ask.duration || 'forever')">{{ ask.yes || (now.current === null ? t('Yes, create it', 'Sí, créala') : t('Yes, change it', 'Sí, cámbiala')) }}</button>
        <template v-if="now.kind === 'access'">
          <button type="button" :disabled="busy" @click="answer('hour')">{{ t('Only for an hour', 'Solo una hora') }}</button>
          <button type="button" :disabled="busy" @click="answer('forever')">{{ t('For good', 'Para siempre') }}</button>
        </template>
        <button type="button" :disabled="busy" @click="answer(null)">{{ ask.no }}</button>
        <button v-if="now.kind === 'edit' && now.current !== null" type="button" @click="openNote(now.path)">{{ t('Open the note', 'Abrir la nota') }}</button>
        <small>{{ ago(now.created * 1000) }}</small>
      </div>
    </article>

    <div v-else-if="!loading && !error" class="calm">
      <Icon name="check-circle" :size="44" :weight="1.5" />
      <h2>{{ t('Nobody is waiting for you', 'Nadie espera tu respuesta') }}</h2>
      <p>{{ t('When an AI needs something you haven’t allowed, it asks here.', 'Cuando una IA necesite algo que no le has permitido, te lo preguntará aquí.') }}</p>
    </div>

    <section v-if="rest.length" class="rest">
      <h2>{{ t('After this one', 'Después de esta') }}</h2>
      <button v-for="p in rest" :key="p.id" type="button" @click="chosen = p.id"><span>{{ question(p).title }}<small>{{ question(p).detail }}</small></span><Icon name="chevron-right" :size="16" /></button>
    </section>
  </div>
</template>

<style scoped>
.ask { padding: 26px 28px; border-radius: var(--radius-card); background: var(--accent); color: var(--on-accent); }
.ask h2 { font-size: 26px; line-height: 1.18; font-weight: 600; letter-spacing: -0.02em; text-wrap: balance; overflow-wrap: anywhere; }
.why { margin-top: 8px; font-size: 17px; opacity: 0.9; overflow-wrap: anywhere; }
.answers { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 22px; }
.answers button { min-height: 42px; padding: 0 20px; border-radius: 999px; font-weight: 600; background: color-mix(in srgb, var(--on-accent) 15%, transparent); }
.answers button:hover { background: color-mix(in srgb, var(--on-accent) 22%, transparent); }
.answers .yes { background: var(--on-accent); color: light-dark(var(--accent), #dbe9fb); }
.answers button:disabled { opacity: 0.5; }
.answers small { margin-left: auto; font-size: 14px; opacity: 0.8; }
.change { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; margin-top: 18px; }
.change b { font-size: 15px; font-weight: 600; }
.change pre { max-height: 340px; overflow: auto; margin-top: 6px; padding: 14px 16px; border-radius: 14px; white-space: pre-wrap; overflow-wrap: anywhere; font: 14px/1.5 var(--font); background: color-mix(in srgb, var(--on-accent) 11%, transparent); }
.calm { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 12vh 20px; text-align: center; color: var(--label-2); }
.calm .icon { margin-bottom: 8px; color: var(--green); }
.calm h2 { font-size: 22px; font-weight: 600; letter-spacing: -0.015em; color: var(--label); }
.rest { margin-top: 30px; }
.rest h2 { margin-bottom: 4px; font-size: 18px; font-weight: 600; letter-spacing: -0.012em; }
.rest button { display: flex; align-items: center; gap: 14px; width: calc(100% + 24px); margin: 0 -12px; padding: 12px; border-radius: 14px; text-align: left; }
.rest button:hover { background: var(--fill-4); }
.rest span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.rest small { display: block; font-size: 14px; color: var(--label-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rest .icon { flex-shrink: 0; color: var(--label-3); }
</style>
