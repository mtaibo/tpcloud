<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Folder, House, Link, Plus, Users, X } from 'lucide-vue-next'
import AppSidebar from '@ui/AppSidebar.vue'
import { useFavourites } from '../useFavourites.js'
import { useTransfers } from '../useTransfers.js'
import { useCompression } from '../useCompression.js'
import { FOLDER_ICONS_MAP } from '../folderIcons.js'
import { folderTitle, homePath, navigate, openLinks, store } from '../store.js'
import { formatSize } from '../utils/formatSize.js'
import { toast } from '@ui/dialog.js'
import { transferSummary } from '../transferSummary.js'
import TransferPanel from './TransferPanel.vue'
import { t } from '@ui/i18n.js'

const transfersOpen = ref(false)
const transfersRef = ref(null)

const { favourites, load, add, remove } = useFavourites()
const { fetchPendingUploads } = useTransfers()
const { init: initCompression } = useCompression()
const summary = transferSummary()

const usedPct = computed(() => (store.disk ? Math.round((store.disk.used / (store.disk.used + store.disk.free)) * 100) : 0))

// A favourite is lit only when it's the folder open; otherwise, the place it belongs to.
const inFiles = computed(() => store.panel === 'files')
const favourite = computed(() => inFiles.value && favourites.value.find(f => f.location === store.location && f.path === store.path && f.path !== homePath.value))
const inShared = computed(() => inFiles.value && !favourite.value && (store.path === 'shared' || store.path.startsWith('shared/')))
const inHome = computed(() => inFiles.value && !favourite.value && !inShared.value)

async function addCurrent() {
  try {
    const added = await add(store.location, store.path)
    toast(added ? t('Added to Favourites', 'Añadida a Favoritos') : t('Already in Favourites', 'Ya está en Favoritos'), added ? 'check-circle' : 'info')
  } catch {
    toast(t('Couldn’t add it to Favourites', 'No se ha podido añadir a Favoritos'), 'warning')
  }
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
  <AppSidebar>
    <button type="button" class="sb-item" :class="{ active: inHome }" @click="navigate('external', homePath)">
      <House :size="18" :stroke-width="1.9" class="sb-icon" /><span class="sb-label">{{ t('My files', 'Mis archivos') }}</span>
    </button>
    <button type="button" class="sb-item" :class="{ active: inShared }" :title="t('The folder everyone here shares', 'La carpeta que compartís todos aquí')" @click="navigate('external', 'shared')">
      <Users :size="18" :stroke-width="1.9" class="sb-icon" /><span class="sb-label">{{ t('Shared', 'Compartido') }}</span>
    </button>
    <button type="button" class="sb-item" :class="{ active: store.panel === 'links' }" :title="t('What you’ve shared with a link', 'Lo que has compartido con un enlace')" @click="openLinks">
      <Link :size="18" :stroke-width="1.9" class="sb-icon" /><span class="sb-label">{{ t('Links', 'Enlaces') }}</span>
    </button>

    <div class="sb-group">
      <span>{{ t('Favourites', 'Favoritos') }}</span>
      <button v-if="inFiles && !favourite" type="button" class="head-btn" :title="t('Add this folder', 'Añadir esta carpeta')" @click="addCurrent"><Plus :size="16" :stroke-width="2.2" /></button>
    </div>
    <p v-if="!favourites.length" class="hint side-only">{{ t('Keep here the folders you use most.', 'Ten aquí las carpetas que más usas.') }}</p>
    <div v-for="fav in favourites" :key="fav.id" class="item-wrap">
      <button type="button" class="sb-item" :class="{ active: favourite?.id === fav.id }" @click="navigate(fav.location, fav.path)">
        <component :is="FOLDER_ICONS_MAP[fav.icon_name] || Folder" :size="18" :stroke-width="1.9" class="sb-icon" /><span class="sb-label">{{ folderTitle(fav.path) }}</span>
      </button>
      <button type="button" class="remove side-only" :title="t('Remove from Favourites', 'Quitar de Favoritos')" @click="remove(fav.id)"><X :size="14" :stroke-width="2.2" /></button>
    </div>

    <template #footer>
      <div v-if="summary.count" ref="transfersRef" class="transfers side-only">
        <button type="button" class="sb-item" :class="{ active: transfersOpen }" @click="transfersOpen = !transfersOpen">
          <svg class="ring" viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="10" cy="10" r="8" class="ring-track" />
            <circle cx="10" cy="10" r="8" class="ring-fill" :style="{ strokeDashoffset: 50.3 * (1 - summary.progress) }" />
          </svg>
          <span class="sb-label">{{ summary.label }}</span><span class="sb-count">{{ summary.count }}</span>
        </button>
        <TransferPanel :show="transfersOpen" />
      </div>
      <div v-if="store.disk" class="sb-storage">
        <div class="sb-meter"><i :style="{ width: `${usedPct}%` }" :class="{ full: usedPct > 90 }" /></div>
        <p>{{ t(`${formatSize(store.disk.free)} free`, `Quedan ${formatSize(store.disk.free)} libres`) }}</p>
      </div>
    </template>
  </AppSidebar>
</template>

<style scoped>
.head-btn { width: 26px; height: 26px; margin: -4px -6px -4px 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.head-btn:hover { background: var(--fill-3); color: var(--label); }
.hint { padding: 2px 12px 6px; font-size: 14px; color: var(--label-3); }
.item-wrap { position: relative; flex-shrink: 0; }
.remove { position: absolute; right: 6px; top: 6px; width: 26px; height: 26px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); opacity: 0; }
.item-wrap:hover .remove, .remove:focus-visible { opacity: 1; }
.remove:hover { background: var(--fill-3); color: var(--label); }
.transfers { position: relative; }
.ring { width: 18px; height: 18px; flex-shrink: 0; transform: rotate(-90deg); }
.ring-track { fill: none; stroke: var(--fill); stroke-width: 2.6; }
.ring-fill { fill: none; stroke: var(--accent); stroke-width: 2.6; stroke-linecap: round; stroke-dasharray: 50.3; transition: stroke-dashoffset 0.4s; }
</style>
