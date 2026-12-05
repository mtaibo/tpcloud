<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ChevronRight, Cloud, DatabaseBackup, Folder, House, Images, Plus, Users, X } from 'lucide-vue-next'
import AppSidebar from '@ui/AppSidebar.vue'
import { useFavourites } from '../useFavourites.js'
import { useTransfers } from '../useTransfers.js'
import { useCompression } from '../useCompression.js'
import { FOLDER_ICONS_MAP } from '../folderIcons.js'
import { folderTitle, homePath, navigate, store } from '../store.js'
import { formatSize } from '../utils/formatSize.js'
import { toast } from '@ui/dialog.js'
import { transferSummary } from '../transferSummary.js'
import TransferPanel from './TransferPanel.vue'
import BackupSheet from './BackupSheet.vue'
import { t } from '@ui/i18n.js'

const favouritesOpen = ref(true)
const transfersOpen = ref(false)
const transfersRef = ref(null)
const showBackup = ref(false)

const { favourites, load, add, remove } = useFavourites()
const { fetchPendingUploads } = useTransfers()
const { init: initCompression } = useCompression()
const summary = transferSummary()

const usedPct = computed(() => (store.disk ? Math.round((store.disk.used / (store.disk.used + store.disk.free)) * 100) : 0))

const extraMenuItems = computed(() => (
  store.user?.is_admin
    ? [{ label: t('Backup…', 'Copia de seguridad…'), icon: DatabaseBackup, action: () => { showBackup.value = true } }]
    : []
))

function isActive(loc, path) {
  return store.panel === 'files' && store.location === loc && store.path === path
}

async function addCurrent() {
  try {
    const added = await add(store.location, store.path)
    toast(added ? t('Added to Favourites', 'Añadida a Favoritos') : t('Already in Favourites', 'Ya está en Favoritos'), added ? 'check-circle' : 'info')
  } catch {
    toast(t('Couldn’t add it to Favourites', 'No se ha podido añadir a Favoritos'), 'warning')
  }
}

async function logout() {
  await fetch('/auth/passkey/logout', { method: 'POST' })
  window.location.href = '/login'
}

function onDocDown(e) {
  if (transfersOpen.value && transfersRef.value && !transfersRef.value.contains(e.target) && !e.target.closest('.tp')) transfersOpen.value = false
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocDown)
  load()
  fetchPendingUploads()
  initCompression()
})
onUnmounted(() => document.removeEventListener('pointerdown', onDocDown))
</script>

<template>
  <AppSidebar
    :title="t('Files', 'Archivos')"
    brand-gradient="linear-gradient(180deg, #4aa8ff, #0a7cff)"
    :user="store.user"
    :extra-menu-items="extraMenuItems"
    :on-sign-out="logout"
  >
    <template #brand-icon><Cloud :size="15" :stroke-width="2.4" /></template>

    <button type="button" class="sb-item" :class="{ active: isActive('external', homePath) }" @click="navigate('external', homePath)">
      <House :size="18" :stroke-width="1.9" class="sb-icon" />
      <span class="sb-label">{{ t('Home', 'Inicio') }}</span>
    </button>
    <button type="button" class="sb-item" :class="{ active: isActive('external', 'shared') }" @click="navigate('external', 'shared')">
      <Users :size="18" :stroke-width="1.9" class="sb-icon" />
      <span class="sb-label">{{ t('Shared', 'Compartido') }}</span>
    </button>
    <a href="/photos/" class="sb-item">
      <Images :size="18" :stroke-width="1.9" class="sb-icon" />
      <span class="sb-label">{{ t('Photos', 'Galería') }}</span>
    </a>

    <div class="sb-group fav-head" @click="favouritesOpen = !favouritesOpen">
      <span>{{ t('Favourites', 'Favoritos') }}</span>
      <button type="button" class="head-btn" :title="t('Add this folder', 'Añadir esta carpeta')" @click.stop="addCurrent"><Plus :size="14" :stroke-width="2.4" /></button>
      <ChevronRight :size="13" :stroke-width="2.6" class="head-chevron" :class="{ open: favouritesOpen }" />
    </div>
    <template v-if="favouritesOpen">
      <p v-if="!favourites.length" class="hint">{{ t('Use + or “Add to Favourites” on a folder.', 'Usa + o «Añadir a Favoritos» en una carpeta.') }}</p>
      <div v-for="fav in favourites" :key="fav.id" class="item-wrap">
        <button type="button" class="sb-item" :class="{ active: isActive(fav.location, fav.path) }" @click="navigate(fav.location, fav.path)">
          <component :is="FOLDER_ICONS_MAP[fav.icon_name] || (fav.path === homePath ? House : Folder)" :size="18" :stroke-width="1.9" class="sb-icon" />
          <span class="sb-label">{{ folderTitle(fav.path) }}</span>
        </button>
        <button type="button" class="remove" :title="t('Remove from Favourites', 'Quitar de Favoritos')" @click="remove(fav.id)"><X :size="12" :stroke-width="2.6" /></button>
      </div>
    </template>

    <template #footer>
      <div v-if="summary.count" ref="transfersRef" class="transfers">
        <button type="button" class="sb-item" :class="{ active: transfersOpen }" @click="transfersOpen = !transfersOpen">
          <svg class="ring" viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="10" cy="10" r="8" class="ring-track" />
            <circle cx="10" cy="10" r="8" class="ring-fill" :style="{ strokeDashoffset: 50.3 * (1 - summary.progress) }" />
          </svg>
          <span class="sb-label">{{ summary.label }}</span>
          <span class="count">{{ summary.count }}</span>
        </button>
        <TransferPanel :show="transfersOpen" />
      </div>

      <div v-if="store.disk" class="sb-storage">
        <div class="sb-meter"><i :style="{ width: `${usedPct}%` }" :class="{ full: usedPct > 90 }" /></div>
        <p>{{ t(`${formatSize(store.disk.free)} available of ${formatSize(store.disk.used + store.disk.free)}`, `${formatSize(store.disk.free)} disponibles de ${formatSize(store.disk.used + store.disk.free)}`) }}</p>
      </div>

      <BackupSheet v-if="showBackup" @close="showBackup = false" />
    </template>
  </AppSidebar>
</template>

<style scoped>
.head-btn, .head-chevron { opacity: 0; transition: opacity 0.15s, transform 0.2s; color: var(--label-2); }
.head-btn { width: 18px; height: 18px; display: grid; place-items: center; border-radius: 5px; }
.head-btn:hover { background: var(--fill-3); }
.fav-head:hover .head-btn, .fav-head:hover .head-chevron { opacity: 1; }
.head-chevron.open { transform: rotate(90deg); }
.hint { padding: 2px 10px 6px; font-size: 12px; color: var(--label-3); }
.item-wrap { position: relative; }
.remove { position: absolute; right: 6px; top: 7px; width: 18px; height: 18px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); opacity: 0; transition: opacity 0.15s; }
.item-wrap:hover .remove { opacity: 1; }
.remove:hover { color: #fff; background: var(--red); }
.transfers { position: relative; padding: 6px 0; border-top: 0.5px solid var(--separator); }
.ring { width: 18px; height: 18px; flex-shrink: 0; transform: rotate(-90deg); }
.ring-track { fill: none; stroke: var(--fill); stroke-width: 2.6; }
.ring-fill { fill: none; stroke: var(--accent); stroke-width: 2.6; stroke-linecap: round; stroke-dasharray: 50.3; transition: stroke-dashoffset 0.4s; }
.count { font-size: 12px; font-weight: 600; color: var(--label-2); }
</style>
