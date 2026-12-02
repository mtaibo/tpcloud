<script setup>
import { computed, onMounted } from 'vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import Icon from '@ui/Icon.vue'
import { toast } from '@ui/dialog.js'
import { ago, formatDateTime } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { go } from '../router.js'
import { refreshStatus, state } from '../state.js'

const s = computed(() => state.status)

function size(bytes) {
  if (!bytes && bytes !== 0) return ''
  const units = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let n = bytes
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(n < 10 && i ? 1 : 0)} ${units[i]}`
}

// Whether the brain is safe: backed up lately, and in more than one place.
const backup = computed(() => {
  const b = s.value?.backup
  if (!b) return { tint: 'orange', icon: 'warning', title: t('Backups unknown', 'Backups desconocidos'), text: t('This host doesn’t report its backups.', 'Este servidor no informa de sus backups.') }
  if (!b.dirs?.length) return { tint: 'red', icon: 'warning', title: t('No backups', 'Sin backups'), text: t('Nightly backups are off: the brain lives in one place only.', 'Los backups nocturnos están apagados: el cerebro solo está en un sitio.') }
  if (!b.last_ok) return { tint: 'orange', icon: 'clock', title: t('Not backed up yet', 'Todavía sin backup'), text: t('The first nightly backup hasn’t run.', 'Aún no ha pasado el primer backup nocturno.') }
  const age = (Date.now() / 1000 - b.last_ok) / 3600
  if (b.ok === false) return { tint: 'red', icon: 'warning', title: t('The last backup failed', 'El último backup falló'), text: b.detail || '' }
  if (age > 48) return { tint: 'orange', icon: 'clock', title: t('Backup is old', 'El backup es antiguo'), text: t(`Last good one ${ago(b.last_ok * 1000)}.`, `El último bueno fue ${ago(b.last_ok * 1000)}.`) }
  if (b.dirs.length < 2) return { tint: 'orange', icon: 'shield', title: t('Backed up, in one place', 'Con backup, en un solo sitio'), text: t('A second folder on another disk keeps it safe if that disk dies.', 'Una segunda carpeta en otro disco lo protege si ese disco falla.') }
  return { tint: 'green', icon: 'shield', title: t('Backed up in two places', 'Con backup en dos sitios'), text: t(`Last one ${ago(b.last_ok * 1000)}.`, `El último, ${ago(b.last_ok * 1000)}.`) }
})

const sensitivity = computed(() => {
  const by = s.value?.by_sensitivity || {}
  const parts = []
  if (by.private) parts.push(t(`${by.private} private`, `${by.private} privadas`))
  if (by.secret) parts.push(t(`${by.secret} secret`, `${by.secret} secretas`))
  return parts.join(' · ')
})

async function copyUrl() {
  try {
    await navigator.clipboard.writeText(s.value.mcp_url)
    toast(t('Address copied', 'Dirección copiada'))
  } catch { /* the address is on screen anyway */ }
}

onMounted(refreshStatus)
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1 class="large-title">{{ t('Brain', 'Cerebro') }}</h1>
      <p class="subheadline secondary">{{ t('Everything about you, for the AIs you allow.', 'Todo sobre ti, para las IAs que tú permitas.') }}</p>
    </header>

    <p v-if="state.error" class="callout danger">{{ state.error }}</p>

    <template v-if="s">
      <div class="stats">
        <button type="button" class="stat" @click="go('notes')">
          <span class="stat-value">{{ s.notes }}</span><span class="stat-label">{{ t('notes', 'notas') }}</span>
        </button>
        <button type="button" class="stat" @click="go('graph')">
          <span class="stat-value">{{ s.commits }}</span><span class="stat-label">{{ t('changes', 'cambios') }}</span>
        </button>
        <button type="button" class="stat" @click="go('connections')">
          <span class="stat-value">{{ s.connections }}</span><span class="stat-label">{{ t('AIs connected', 'IAs conectadas') }}</span>
        </button>
        <button type="button" class="stat" :class="{ attention: s.pending }" @click="go('requests')">
          <span class="stat-value">{{ s.pending }}</span><span class="stat-label">{{ t('waiting for you', 'esperando por ti') }}</span>
        </button>
      </div>

      <ListSection :header="t('Safety', 'Seguridad')" icons>
        <ListRow :icon="backup.icon" :tint="backup.tint" :title="backup.title" :subtitle="backup.text" />
        <ListRow v-for="d in s.backup?.dirs || []" :key="d" icon="server" tint="gray" :title="d" :subtitle="t('Backup folder', 'Carpeta de backups')" small-subtitle />
        <ListRow icon="folder" tint="indigo" :title="t('Stored on the host', 'Guardado en el servidor')" :subtitle="s.stored_at" small-subtitle />
        <ListRow icon="lock" tint="red" :title="t('Secret notes', 'Notas secretas')" :subtitle="t('Never reach any AI, whatever its permissions.', 'Nunca llegan a ninguna IA, tenga los permisos que tenga.')" />
      </ListSection>

      <ListSection :header="t('Your brain', 'Tu cerebro')" icons>
        <ListRow icon="pages" tint="purple" :title="t('Notes', 'Notas')" :value="String(s.notes)" :subtitle="sensitivity" clickable chevron @click="go('notes')" />
        <ListRow v-if="s.last_change" icon="history" tint="teal" :title="t('Last change', 'Último cambio')"
          :subtitle="`${s.last_change.message} · ${s.last_change.author.split(' <')[0]}`" :value="ago(s.last_change.time * 1000)" small-subtitle />
        <ListRow icon="server" tint="gray" :title="t('Size', 'Tamaño')" :value="size(s.size)" :subtitle="t('Notes and their whole history', 'Notas y todo su historial')" />
      </ListSection>

      <ListSection :header="t('Connect an AI', 'Conectar una IA')" :footer="t('In claude.ai, ChatGPT or Gemini, add a custom connector with this address and sign in: you choose what it may see. For Claude Code and other tools, make a token in Connections.', 'En claude.ai, ChatGPT o Gemini, añade un conector personalizado con esta dirección e inicia sesión: tú eliges qué puede ver. Para Claude Code y otras herramientas, crea un token en Conexiones.')" icons>
        <ListRow icon="link" tint="blue" :title="s.mcp_url" :subtitle="t('MCP address · tap to copy', 'Dirección MCP · toca para copiar')" clickable @click="copyUrl" />
        <ListRow icon="key" tint="orange" :title="t('Make a token', 'Crear un token')" clickable chevron @click="go('connections', { new: 1 })" />
      </ListSection>

      <p class="footnote tertiary stamp">{{ t('Updated', 'Actualizado') }} {{ formatDateTime(s.now * 1000) }}</p>
    </template>
    <div v-else-if="!state.error" class="empty"><Icon name="brain" :size="40" /></div>
  </div>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 0 0 26px; }
.stat { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 14px 16px; border-radius: 18px; background: var(--cell); text-align: left; color: var(--label); }
.stat:active { transform: scale(0.97); }
.stat-value { font-size: 28px; font-weight: 700; letter-spacing: 0.3px; font-variant-numeric: tabular-nums; }
.stat-label { font-size: 13px; color: var(--label-2); }
.stat.attention .stat-value { color: var(--red); }
.stamp { text-align: center; margin-top: 8px; }
.empty { display: grid; place-items: center; height: 40vh; color: var(--label-3); }
@media (max-width: 600px) { .stats { grid-template-columns: repeat(2, 1fr); } }
</style>
