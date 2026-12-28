<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { ago, formatDateTime } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'

// Codes kept from you (the Screen Time passcode). This screen never shows one: it shows whether
// it's kept or burned, makes deposit links for someone else to type it, and lists every request an
// AI made with its reason. The code itself lives in a file on the host, outside the brain.
const data = ref(null)
const link = ref(null)

async function load() { data.value = await get('/escrow') }
onMounted(load)

const STATE = computed(() => ({
  kept: [t('Kept', 'Guardado'), 'green', 'lock'],
  burned: [t('Burned: handed over, needs a new one', 'Quemado: ya se entregó, hace falta uno nuevo'), 'red', 'warning'],
  empty: [t('Nothing deposited yet', 'Aún no hay nada guardado'), 'gray', 'lock-open'],
}))
const STATUS = { waiting: ['Waiting', 'Esperando'], released: ['Handed over', 'Entregado'], refused: ['Refused', 'Rechazado'], expired: ['Expired', 'Caducado'] }

async function createScreenTime() {
  try {
    await send('POST', '/escrow', { name: 'screen-time', title: t('Screen Time passcode', 'Código de Tiempo de uso'), about: '' })
    await load()
  } catch (e) { toast(e.message, 'warning') }
}
async function createOther() {
  const title = await prompt({ title: t('New code', 'Nuevo código'), message: t('What it is, e.g. «Screen Time passcode».', 'Qué es, p. ej. «Código de Tiempo de uso».'), confirm: t('Create', 'Crear') })
  if (!title) return
  const name = title.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'code'
  try { await send('POST', '/escrow', { name, title }); await load() } catch (e) { toast(e.message, 'warning') }
}
async function makeLink(item) {
  try { link.value = { ...(await send('POST', `/escrow/${item.name}/deposit`)), title: item.title } } catch (e) { toast(e.message, 'warning') }
}
async function share() {
  const text = link.value.url
  try {
    if (navigator.share) await navigator.share({ title: link.value.title, url: text })
    else { await navigator.clipboard.writeText(text); toast(t('Copied', 'Copiado')) }
  } catch { /* cancelled */ }
}
async function remove(item) {
  if (!(await confirmDestructive(t(`Delete ${item.title}?`, `¿Eliminar ${item.title}?`), t('The kept code is erased; nobody can get it any more.', 'Se borra el código guardado; ya nadie podrá obtenerlo.')))) return
  await send('DELETE', `/escrow/${item.name}`)
  await load()
}
async function cancel(r) {
  await send('POST', `/escrow/requests/${r.id}/refuse`)
  toast(t('Cancelled', 'Cancelada'))
  await load()
}
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1 class="large-title">{{ t('Custody', 'Custodia') }}</h1>
      <p class="subheadline secondary">{{ t('Codes kept from you. An AI hands one over only for a justified cause, after a wait.', 'Códigos que se te ocultan. Una IA solo te da uno por una causa justificada, y después de esperar.') }}</p>
    </header>

    <template v-if="data">
      <ListSection v-if="data.items.length" :header="t('Codes', 'Códigos')" icons>
        <ListRow v-for="i in data.items" :key="i.name" :icon="STATE[i.state][2]" :tint="STATE[i.state][1]" :title="i.title"
          :subtitle="STATE[i.state][0] + (i.last_release ? ' · ' + t('last handed over', 'última entrega') + ' ' + ago(i.last_release * 1000) : '')" small-subtitle class="code-row">
          <template #trailing>
            <button type="button" class="btn btn-glass small" @click="makeLink(i)">{{ i.state === 'kept' ? t('Replace', 'Cambiar') : t('Deposit link', 'Enlace de depósito') }}</button>
            <button type="button" class="icon-btn del" :title="t('Delete', 'Eliminar')" @click="remove(i)"><Icon name="trash" :size="15" /></button>
          </template>
        </ListRow>
      </ListSection>
      <ListSection v-else :footer="t('Your brother sets the passcode on your iPhone and types it in a one-time link from his phone. You never see it.', 'Tu hermano pone el código en tu iPhone y lo escribe en un enlace de un solo uso desde su móvil. Tú no lo ves nunca.')">
        <ListRow icon="lock" tint="orange" :title="t('Keep my Screen Time passcode', 'Guardar mi código de Tiempo de uso')" clickable chevron @click="createScreenTime" />
      </ListSection>

      <div v-if="link" class="link-card">
        <p class="headline">{{ t('Send this to your brother', 'Mándale esto a tu hermano') }}</p>
        <p class="footnote secondary">{{ t('He sets the passcode on your iPhone, then opens the link on his phone and types it twice. Don’t open it yourself. It works once, for 24 hours.', 'Él pone el código en tu iPhone, luego abre el enlace en su móvil y lo escribe dos veces. No lo abras tú. Sirve una vez, durante 24 horas.') }}</p>
        <pre>{{ link.url }}</pre>
        <button type="button" class="btn btn-prominent" @click="share"><Icon name="arrow-out" :size="16" />{{ t('Share', 'Compartir') }}</button>
      </div>

      <ListSection :header="t('Rules', 'Reglas')" icons>
        <ListRow icon="clock" tint="orange" :title="t(`${data.wait_minutes} minutes between asking and getting it`, `${data.wait_minutes} minutos entre pedirlo y recibirlo`)" />
        <ListRow icon="calendar" tint="blue" :title="t('At most once a day', 'Como mucho una vez al día')" />
        <ListRow icon="flame" tint="red" :title="t('Burned once handed over', 'Quemado una vez entregado')" :subtitle="t('A new one must be deposited', 'Hay que guardar uno nuevo')" small-subtitle />
        <ListRow icon="key" tint="purple" :title="t('Who may ask', 'Quién puede pedirlo')" :value="data.custodians.join(', ') || t('nobody (Connections)', 'nadie (Conexiones)')" />
      </ListSection>

      <ListSection v-if="data.requests.length" :header="t('Requests', 'Peticiones')">
        <div v-for="r in data.requests" :key="r.id" class="req">
          <div class="req-top">
            <span class="badge" :class="{ waiting: 'orange', released: 'red', refused: 'gray', expired: 'gray' }[r.status]">{{ t(...STATUS[r.status]) }}</span>
            <span class="footnote secondary">{{ r.grant_name }} · {{ formatDateTime(r.created * 1000) }}</span>
            <button v-if="r.status === 'waiting'" type="button" class="btn btn-plain small danger" @click="cancel(r)">{{ t('Cancel', 'Cancelar') }}</button>
          </div>
          <p class="req-reason">{{ r.reason }}</p>
        </div>
      </ListSection>

      <button v-if="data.items.length" type="button" class="btn btn-plain small add" @click="createOther"><Icon name="plus" :size="14" />{{ t('Keep another code', 'Guardar otro código') }}</button>
    </template>
  </div>
</template>

<style scoped>
.btn.small { height: 30px; padding: 0 12px; font-size: 13.5px; }
.del { width: 30px; height: 30px; margin-left: 4px; color: var(--label-3); }
.del:hover { color: var(--red); }
@media (max-width: 767px) {
  /* The buttons under the text, lined up with it: beside it they squeeze it to a column. */
  .code-row { flex-wrap: wrap; row-gap: 6px; padding-bottom: 12px; }
  .code-row :deep(.row-body) { flex-basis: calc(100% - 44px); }
  .code-row > .btn { margin-left: 44px; height: 36px; }
  .req-top { flex-wrap: wrap; }
  .req-top > :nth-child(2) { order: 1; flex-basis: 100%; }
}
.link-card { display: flex; flex-direction: column; gap: 8px; margin: 0 0 24px; padding: 16px; border-radius: 20px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); }
.link-card pre { margin: 0; padding: 10px 12px; border-radius: 12px; background: var(--fill-4); font: 12px ui-monospace, "SF Mono", Menlo, monospace; white-space: pre-wrap; word-break: break-all; user-select: all; }
.link-card .btn { align-self: flex-start; gap: 6px; }
.req { padding: 11px 16px; }
.req + .req { border-top: 0.5px solid var(--separator); }
.req-top { display: flex; align-items: center; gap: 8px; }
.req-top .btn { margin-left: auto; }
.req-reason { margin-top: 5px; font-size: 14.5px; }
.danger { color: var(--red); }
.add { gap: 6px; margin: -8px 0 30px 4px; }
</style>
