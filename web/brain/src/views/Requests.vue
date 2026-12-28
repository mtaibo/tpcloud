<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { openNote } from '../router.js'
import { refreshStatus } from '../state.js'

const items = ref([])
const inbox = ref([])
const loading = ref(true)
const busy = ref('')

const access = computed(() => items.value.filter(p => p.kind === 'access'))
const actions = computed(() => items.value.filter(p => p.kind === 'action'))
const profile = computed(() => items.value.filter(p => p.kind === 'profile'))
const edits = computed(() => items.value.filter(p => p.kind === 'edit'))

function actionText(p) {
  try {
    const spec = JSON.parse(p.content || '{}')
    if (spec.action === 'backup') return t('Run a host backup now', 'Ejecutar backup del servidor ahora')
    if (spec.action === 'renew_ca') return t('Renew local certificate authority', 'Renovar la autoridad de certificados local')
    if (spec.action === 'scene') return t(`Trigger TPHome scene #${spec.target}`, `Ejecutar escena de TPHome #${spec.target}`)
  } catch { /* fallback */ }
  return p.path
}

function what(p) {
  const [kind, value] = p.path.split(/:(.*)/s)
  return {
    allow: t(`See and use the branch ${value}`, `Ver y usar la rama ${value}`),
    ceiling: t('See your private notes', 'Ver tus notas privadas'),
    write: t(`Write: ${value}`, `Escribir: ${value}`),
    system: t('Change the manual for AIs (manual/)', 'Cambiar el manual para IAs (manual/)'),
    files: t(`Read your files in ${value}`, `Leer tus archivos de ${value}`),
    files_write: t(`Upload and move files in ${value}`, `Subir y mover archivos en ${value}`),
    files_delete: t(`Delete Store files and folders in ${value}`, `Borrar archivos y carpetas de Store en ${value}`),
    repos: t(`Read the repo ${value}`, `Leer el repo ${value}`),
    albums: t(`Put recent photos in the album ${value}`, `Meter fotos recientes en el álbum ${value}`),
    modules: t(`Use the module ${value}, changes included`, `Usar el módulo ${value}, también para cambiar cosas`),
    delete: t(`Delete notes in ${value}`, `Borrar notas de ${value}`),
    grade: value === 'write'
      ? t('Read and edit Grade (grades, exam dates and classes)', 'Leer y editar Grade (notas, fechas de exámenes y clases)')
      : t('Read Grade (grades, dates and timetable)', 'Leer Grade (notas, fechas y horario)'),
  }[kind] || p.path
}

async function load() {
  try {
    const [p, tree] = await Promise.all([get('/proposals'), get('/tree')])
    items.value = p
    inbox.value = tree.filter(n => n.path.startsWith('inbox/') && n.path !== 'inbox/inbox.md')
  } finally { loading.value = false }
}

async function removeCapture(n) {
  try {
    const note = await get(`/note?path=${encodeURIComponent(n.path)}`)
    await send('DELETE', `/note?path=${encodeURIComponent(n.path)}&version=${note.version}`)
    toast(t('Deleted (still in the history)', 'Borrada (sigue en el historial)'))
    load()
  } catch (e) { toast(e.message, 'warning') }
}

async function approve(p, duration) {
  busy.value = p.id
  try {
    await send('POST', `/requests/${p.id}/approve`, { duration })
    toast(p.kind === 'access' ? t('Allowed', 'Permitido') : t('Accepted', 'Aceptado'))
    await load()
    refreshStatus()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busy.value = ''
  }
}

async function reject(p) {
  busy.value = p.id
  try {
    await send('POST', `/proposals/${p.id}/reject`)
    toast(t('Rejected', 'Rechazado'))
    await load()
    refreshStatus()
  } finally {
    busy.value = ''
  }
}

const body = text => (text || '').replace(/^---[\s\S]*?---\n?/, '').trim()

onMounted(load)
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1 class="large-title">{{ t('Requests', 'Peticiones') }}</h1>
      <p class="subheadline secondary">{{ t('What the AIs ask of you: permissions, changes and things they learnt about you.', 'Lo que te piden las IAs: permisos, cambios y cosas que han aprendido de ti.') }}</p>
    </header>

    <section v-if="inbox.length">
      <h2 class="section-header">{{ t('Inbox', 'Inbox') }}</h2>
      <article v-for="n in inbox" :key="n.path" class="card req">
        <p class="who"><b>{{ n.title }}</b></p>
        <p class="reason">{{ n.summary }}</p>
        <p class="footnote tertiary">{{ n.updated }}{{ n.status === 'superseded' ? ' · ' + t('processed', 'procesada') : '' }}</p>
        <div class="buttons">
          <button type="button" class="btn btn-bordered small" @click="openNote(n.path)">{{ t('Open', 'Abrir') }}</button>
          <button type="button" class="btn btn-plain small danger" @click="removeCapture(n)">{{ t('Delete', 'Borrar') }}</button>
        </div>
      </article>
    </section>

    <div v-if="!loading && !items.length && !inbox.length" class="empty">
      <Icon name="check-circle" :size="40" />
      <p>{{ t('Nothing waiting for you.', 'No hay nada esperándote.') }}</p>
    </div>

    <section v-if="access.length">
      <h2 class="section-header">{{ t('Permissions', 'Permisos') }}</h2>
      <article v-for="p in access" :key="p.id" class="card req">
        <p class="who"><b>{{ p.grant_name || p.author.split(' <')[0] }}</b> {{ t('asks to', 'pide') }}</p>
        <p class="title-3">{{ what(p) }}</p>
        <p class="reason">«{{ p.reason }}»</p>
        <p class="footnote tertiary">{{ ago(p.created * 1000) }}</p>
        <div class="buttons">
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'hour')">{{ t('For an hour', 'Por una hora') }}</button>
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'day')">{{ t('For a day', 'Por un día') }}</button>
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'forever')">{{ t('For good', 'Para siempre') }}</button>
          <button type="button" class="btn btn-plain small danger" :disabled="busy === p.id" @click="reject(p)">{{ t('No', 'No') }}</button>
        </div>
      </article>
    </section>

    <section v-if="actions.length">
      <h2 class="section-header">{{ t('Actions', 'Acciones') }}</h2>
      <article v-for="p in actions" :key="p.id" class="card req">
        <p class="who"><b>{{ p.grant_name || p.author.split(' <')[0] }}</b> {{ t('wants to run', 'quiere ejecutar') }}</p>
        <p class="title-3">{{ actionText(p) }}</p>
        <p v-if="p.reason" class="reason">«{{ p.reason }}»</p>
        <p class="footnote tertiary">{{ ago(p.created * 1000) }}</p>
        <div class="buttons">
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'hour')">{{ t('Run', 'Ejecutar') }}</button>
          <button type="button" class="btn btn-plain small danger" :disabled="busy === p.id" @click="reject(p)">{{ t('No', 'No') }}</button>
        </div>
      </article>
    </section>

    <section v-if="profile.length">
      <h2 class="section-header">{{ t('About you', 'Sobre ti') }}</h2>
      <article v-for="p in profile" :key="p.id" class="card req">
        <p class="who"><b>{{ p.grant_name || p.author.split(' <')[0] }}</b> {{ t('learnt', 'ha aprendido') }}</p>
        <p class="body">{{ p.content }}</p>
        <p class="footnote tertiary">{{ p.reason }} · {{ ago(p.created * 1000) }}</p>
        <div class="buttons">
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'forever')">{{ t('Add to my profile', 'Añadir a mi perfil') }}</button>
          <button type="button" class="btn btn-plain small danger" :disabled="busy === p.id" @click="reject(p)">{{ t('Not true', 'No es cierto') }}</button>
        </div>
      </article>
    </section>

    <section v-if="edits.length">
      <h2 class="section-header">{{ t('Changes to notes', 'Cambios en notas') }}</h2>
      <article v-for="p in edits" :key="p.id" class="card req">
        <p class="who"><b>{{ p.grant_name || p.author.split(' <')[0] }}</b> {{ t('wants to change', 'quiere cambiar') }}
          <button type="button" class="link" @click="openNote(p.path)">{{ p.path }}</button></p>
        <p v-if="p.reason" class="reason">«{{ p.reason }}»</p>
        <div class="diff">
          <div><p class="footnote tertiary">{{ p.current === null ? t('New note', 'Nota nueva') : t('Now', 'Ahora') }}</p><pre>{{ body(p.current) }}</pre></div>
          <div><p class="footnote tertiary">{{ t('Proposed', 'Propuesto') }}</p><pre>{{ body(p.content) }}</pre></div>
        </div>
        <div class="buttons">
          <button type="button" class="btn btn-bordered small" :disabled="busy === p.id" @click="approve(p, 'forever')">{{ t('Accept', 'Aceptar') }}</button>
          <button type="button" class="btn btn-plain small danger" :disabled="busy === p.id" @click="reject(p)">{{ t('Reject', 'Rechazar') }}</button>
        </div>
      </article>
    </section>
  </div>
</template>

<style scoped>
section { margin-bottom: 26px; }
.section-header { padding: 0 16px 7px; font-size: 13px; font-weight: 400; color: var(--label-2); }
.req { display: flex; flex-direction: column; gap: 6px; padding: 16px 18px; margin-bottom: 12px; border-radius: 22px; background: var(--cell); }
.who { font-size: 14px; color: var(--label-2); }
.who b { color: var(--label); }
.reason { font-size: 15px; color: var(--label); }
.body { font-size: 16px; }
.buttons { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px; }
.btn.small { height: 32px; padding: 0 13px; font-size: 14px; }
.link { color: var(--accent); font: inherit; font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 13px; }
.diff { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.diff pre { max-height: 300px; overflow: auto; margin-top: 4px; padding: 10px 12px; border-radius: 12px; background: var(--fill-4); white-space: pre-wrap; font: 12.5px/1.45 ui-monospace, "SF Mono", Menlo, monospace; }
.empty { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 12vh 0; color: var(--label-3); }
@media (max-width: 700px) { .diff { grid-template-columns: 1fr; } }
</style>
