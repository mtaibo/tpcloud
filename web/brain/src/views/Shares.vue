<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import Segmented from '@ui/Segmented.vue'
import Sheet from '@ui/Sheet.vue'
import Toggle from '@ui/Toggle.vue'
import { confirmDestructive, toast } from '@ui/dialog.js'
import { ago, formatDate } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, text } from '../api.js'
import { send } from '../api.js'

// Share links: one branch as a single Markdown file anyone with the link (or its code) can read,
// for an AI that can't connect over MCP. Never private or secret notes.
const shares = ref([])
const folders = ref([])
const creating = ref(false)
const busy = ref(false)
const made = ref(null)
const preview = ref('')
const form = reactive({ branch: '', intro: '', days: '30', views: '', frozen: false })

const dayOptions = computed(() => [
  { value: '1', label: t('1 day', '1 día') }, { value: '7', label: t('1 week', '1 semana') },
  { value: '30', label: t('1 month', '1 mes') }, { value: '', label: t('Never', 'Nunca') },
])
const active = computed(() => shares.value.filter(s => s.active))
const old = computed(() => shares.value.filter(s => !s.active).slice(0, 10))

async function load() {
  shares.value = await get('/shares')
  const tree = await get('/tree')
  const set = new Set()
  for (const n of tree) {
    const parts = n.path.split('/')
    for (let i = 1; i < parts.length; i++) set.add(parts.slice(0, i).join('/'))
  }
  folders.value = [...set].filter(f => !f.startsWith('_system') && !f.startsWith('inbox')).sort()
}

async function showPreview() {
  if (!form.branch) { preview.value = ''; return }
  preview.value = t('Loading…', 'Cargando…')
  try { preview.value = await text(`/shares/preview?branch=${encodeURIComponent(form.branch)}&intro=${encodeURIComponent(form.intro)}`) } catch (e) { preview.value = e.message }
}

function start() {
  Object.assign(form, { branch: '', intro: '', days: '30', views: '', frozen: false })
  made.value = null
  preview.value = ''
  creating.value = true
}

async function create() {
  busy.value = true
  try {
    made.value = await send('POST', '/shares', {
      branch: form.branch, intro: form.intro, days: form.days ? Number(form.days) : null,
      max_views: form.views ? Number(form.views) : null, frozen: form.frozen,
    })
    load()
  } catch (e) { toast(e.message, 'warning') } finally { busy.value = false }
}

async function copy(value) {
  try { await navigator.clipboard.writeText(value); toast(t('Copied', 'Copiado')) } catch { /* selectable */ }
}

async function revoke(s) {
  if (!(await confirmDestructive(t('Revoke this link?', '¿Revocar este enlace?'), t('It stops working now, its code too.', 'Deja de funcionar ya, también su código.'), t('Revoke', 'Revocar')))) return
  await send('DELETE', `/shares/${s.id}`)
  load()
}

function subtitle(s) {
  const parts = [`${s.code}`, t(`${s.views} views`, `${s.views} visitas`)]
  if (s.expires) parts.push(t(`until ${formatDate(s.expires * 1000)}`, `hasta ${formatDate(s.expires * 1000)}`))
  if (s.max_views) parts.push(t(`max ${s.max_views}`, `máx. ${s.max_views}`))
  if (s.frozen) parts.push(t('frozen', 'congelado'))
  return parts.join(' · ')
}

onMounted(load)
</script>

<template>
  <div class="page">
    <header class="page-header head">
      <div>
        <h1 class="large-title">{{ t('Links', 'Enlaces') }}</h1>
        <p class="subheadline secondary">{{ t('Give an AI one branch of your brain with a link: «read this and help me with…».', 'Dale a una IA una rama de tu cerebro con un enlace: «lee esto y ayúdame con…».') }}</p>
      </div>
      <button type="button" class="btn btn-prominent" @click="start"><Icon name="plus" :size="17" :weight="2.4" />{{ t('New link', 'Nuevo enlace') }}</button>
    </header>

    <ListSection v-if="active.length" :header="t('Active', 'Activos')" icons>
      <ListRow v-for="s in active" :key="s.id" icon="link" tint="teal" :title="s.title" :subtitle="subtitle(s)" small-subtitle>
        <template #trailing>
          <span class="actions">
            <button type="button" class="icon-btn" :title="t('Copy the code', 'Copiar el código')" @click="copy(s.code)"><Icon name="key" :size="15" /></button>
            <button type="button" class="icon-btn" :title="t('Revoke', 'Revocar')" @click="revoke(s)"><Icon name="trash" :size="15" /></button>
          </span>
        </template>
      </ListRow>
    </ListSection>
    <ListSection v-else :footer="t('No links yet. The link itself is shown only when it’s made; the code works too (an AI with the brain’s MCP opens it with open_share).', 'Aún no hay enlaces. El enlace solo se muestra al crearlo; el código también sirve (una IA con el MCP del cerebro lo abre con open_share).')">
      <ListRow icon="link" tint="teal" :title="t('New link', 'Nuevo enlace')" clickable chevron @click="start" />
    </ListSection>
    <ListSection v-if="old.length" :header="t('Expired or revoked', 'Caducados o revocados')" icons>
      <ListRow v-for="s in old" :key="s.id" icon="xmark" tint="gray" :title="s.title" :subtitle="subtitle(s)" small-subtitle />
    </ListSection>

    <Sheet v-model:open="creating" :title="made ? t('Link ready', 'Enlace listo') : t('New link', 'Nuevo enlace')" :confirmable="!made" :can-confirm="!!form.branch" :busy="busy" @confirm="create">
      <template v-if="!made">
        <label class="field"><span>{{ t('Branch', 'Rama') }}</span>
          <select v-model="form.branch" @change="showPreview"><option value="" disabled>{{ t('Pick one', 'Elige una') }}</option><option v-for="f in folders" :key="f" :value="f">{{ f }}</option></select></label>
        <label class="field"><span>{{ t('A word for the AI (optional)', 'Unas palabras para la IA (opcional)') }}</span>
          <textarea v-model="form.intro" rows="2" :placeholder="t('I deliver this on Friday; explain it step by step.', 'Lo entrego el viernes; explícamelo paso a paso.')" @change="showPreview" /></label>
        <div class="field"><span>{{ t('Expires', 'Caduca') }}</span><Segmented v-model="form.days" :options="dayOptions" /></div>
        <label class="field"><span>{{ t('Most views (optional)', 'Máximo de visitas (opcional)') }}</span><input v-model="form.views" type="number" min="1" placeholder="—" /></label>
        <div class="field row-toggle"><span>{{ t('Freeze it as it is now', 'Congelarlo tal como está ahora') }}</span><Toggle v-model="form.frozen" /></div>
        <p class="footnote secondary pad">{{ t('Private and secret notes are never included, nor anything outside the branch.', 'Nunca incluye notas privadas ni secretas, ni nada fuera de la rama.') }}</p>
        <div v-if="preview" class="preview"><p class="footnote tertiary">{{ t('What it will show', 'Lo que mostrará') }}</p><pre>{{ preview.slice(0, 4000) }}{{ preview.length > 4000 ? '\n…' : '' }}</pre></div>
      </template>
      <template v-else>
        <p class="callout pad">{{ t('Copy the link now: it isn’t shown again (its code is, in the list).', 'Copia el enlace ahora: no se vuelve a mostrar (su código sí, en la lista).') }}</p>
        <div class="code"><div class="code-head"><span>{{ t('Link', 'Enlace') }}</span><button type="button" class="btn btn-plain small" @click="copy(made.url)">{{ t('Copy', 'Copiar') }}</button></div><pre>{{ made.url }}</pre></div>
        <div class="code"><div class="code-head"><span>{{ t('Code', 'Código') }}</span><button type="button" class="btn btn-plain small" @click="copy(made.code)">{{ t('Copy', 'Copiar') }}</button></div><pre>{{ made.code }}</pre></div>
        <p class="footnote secondary pad">{{ t('Paste the link into Gemini, ChatGPT or any AI: «read this and help me with…».', 'Pega el enlace en Gemini, ChatGPT o cualquier IA: «lee esto y ayúdame con…».') }}</p>
      </template>
    </Sheet>
  </div>
</template>

<style scoped>
.head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.head .btn { gap: 6px; height: 40px; padding: 0 18px; font-size: 15px; }
.actions { display: flex; gap: 2px; }
.actions .icon-btn { width: 30px; height: 30px; }
.pad { padding: 0 4px 12px; }
.field { display: flex; flex-direction: column; gap: 7px; margin: 0 0 16px; }
.field > span { font-size: 13px; font-weight: 600; color: var(--label-2); padding: 0 4px; }
.field input, .field textarea, .field select { width: 100%; padding: 10px 13px; border: 0; border-radius: 12px; background: var(--cell); font: inherit; font-size: 15px; color: var(--label); outline: none; box-shadow: 0 0 0 0.5px var(--separator); }
.row-toggle { flex-direction: row; align-items: center; justify-content: space-between; }
.preview pre { max-height: 260px; overflow: auto; margin-top: 4px; padding: 10px 12px; border-radius: 12px; background: var(--fill-4); white-space: pre-wrap; font: 12px/1.45 ui-monospace, Menlo, monospace; }
.btn.small { height: 28px; padding: 0 10px; font-size: 13px; }
.code { margin: 0 0 12px; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.code-head { display: flex; align-items: center; justify-content: space-between; padding: 6px 8px 0 14px; font-size: 12.5px; font-weight: 600; color: var(--label-2); }
.code pre { margin: 0; padding: 6px 14px 12px; white-space: pre-wrap; word-break: break-all; font: 13px/1.45 ui-monospace, Menlo, monospace; user-select: all; }
</style>
