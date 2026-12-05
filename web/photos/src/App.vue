<script setup>
import { computed, onMounted, ref } from 'vue'
import { Camera, ChevronRight, Folder, Images, MoreHorizontal, Plus, Smartphone } from 'lucide-vue-next'
import AlertHost from '@ui/AlertHost.vue'
import AppSidebar from '@ui/AppSidebar.vue'
import Spinner from '@ui/Spinner.vue'
import ContextMenu from './components/ContextMenu.vue'
import Gallery from './components/Gallery.vue'
import { syncLang, t } from '@ui/i18n.js'
import { openMenu } from './menu.js'
import { formatSize } from './utils/formatSize.js'
import { albumIcon, albumMenuItems, albumName, createAlbum } from './albums.js'

// The gallery as a section of its own, next to the store it keeps its photos in (and that
// serves its API): the photos backed up from the iPhone, and in time albums too.
const user = ref(null)
const section = ref('all') // all | camera | screenshots | album:<id>
const albums = ref([])
const disk = ref(null)
const libraryVersion = ref(0) // bumped when the library's photos may have changed (an album keeping them out)
const hiddenOpen = ref(readHiddenOpen())

// Favoritos and your own albums, then the hidden ones in their own folding section, as in the app.
const visibleAlbums = computed(() => albums.value.filter(a => !a.hidden))
const hiddenAlbums = computed(() => albums.value.filter(a => a.hidden))

function readHiddenOpen() {
  try { return localStorage.getItem('tpphotos-hidden-open') === '1' } catch { return false }
}
function toggleHidden() {
  hiddenOpen.value = !hiddenOpen.value
  try { localStorage.setItem('tpphotos-hidden-open', hiddenOpen.value ? '1' : '0') } catch {}
}

async function onAlbumsChanged({ library } = {}) {
  await loadAlbums()
  if (library) libraryVersion.value++
}

function albumMenu(a, e) {
  const items = albumMenuItems(a, {
    changed: onAlbumsChanged,
    deleted: () => { if (section.value === `album:${a.id}`) section.value = 'all' },
  })
  if (items.length) openMenu(e.currentTarget instanceof Element && e.type === 'click' ? e.currentTarget : e, items, a.name)
}

async function newAlbum() {
  const a = await createAlbum()
  if (!a) return
  await loadAlbums()
  section.value = `album:${a.id}`
}
const usedPct = computed(() => (disk.value ? Math.round((disk.value.used / (disk.value.used + disk.value.free)) * 100) : 0))

const sections = computed(() => [
  { value: 'all', label: t('Library', 'Biblioteca'), icon: Images },
  { value: 'camera', label: t('Camera', 'Cámara'), icon: Camera },
  { value: 'screenshots', label: t('Screenshots', 'Capturas'), icon: Smartphone },
])

onMounted(async () => {
  try {
    const res = await fetch('/auth/passkey/me')
    if (!res.ok) throw new Error()
    user.value = await res.json()
    syncLang(user.value)
  } catch {
    window.location.href = `/auth/signin?next=${encodeURIComponent(window.location.pathname)}`
    return
  }
  loadAlbums()
  loadDisk()
})

// The same storage meter as Archivos': the photos live on the same disk.
async function loadDisk() {
  try {
    const res = await fetch('/store/api/files/disk')
    if (res.ok) disk.value = await res.json()
  } catch { /* the meter just stays hidden */ }
}

async function logout() {
  await fetch('/auth/passkey/logout', { method: 'POST' })
  window.location.href = '/login'
}

// Favoritos and, later, albums of your own, each with how many photos it holds.
async function loadAlbums() {
  try {
    const res = await fetch('/store/api/albums')
    if (res.ok) albums.value = await res.json()
  } catch { /* the section just stays empty */ }
}
</script>

<template>
  <div v-if="user" class="app">
    <AppSidebar
      :title="t('Photos', 'Galería')"
      brand-gradient="linear-gradient(180deg, #ff5f8f, #ff2d55)"
      :user="user"
      :on-sign-out="logout"
    >
      <template #brand-icon><Images :size="15" :stroke-width="2.4" /></template>

      <a href="/store/" class="sb-item">
        <Folder :size="18" :stroke-width="1.9" class="sb-icon" />
        <span class="sb-label">{{ t('Files', 'Archivos') }}</span>
      </a>

      <div class="sb-group"><span>{{ t('Photos', 'Fotos') }}</span></div>
      <button
        v-for="s in sections"
        :key="s.value"
        type="button"
        class="sb-item"
        :class="{ active: section === s.value }"
        @click="section = s.value"
      >
        <component :is="s.icon" :size="18" :stroke-width="1.9" class="sb-icon" />
        <span class="sb-label">{{ s.label }}</span>
      </button>

      <div class="sb-group">
        <span>{{ t('Albums', 'Álbumes') }}</span>
        <button type="button" class="head-btn" :title="t('New album', 'Nuevo álbum')" @click="newAlbum"><Plus :size="14" :stroke-width="2.4" /></button>
      </div>
      <div v-for="a in visibleAlbums" :key="a.id" class="item-wrap" :class="{ 'has-more': a.kind !== 'favorites' }">
        <button
          type="button"
          class="sb-item"
          :class="{ active: section === `album:${a.id}` }"
          @click="section = `album:${a.id}`"
          @contextmenu.prevent="albumMenu(a, $event)"
        >
          <component :is="albumIcon(a)" :size="18" :stroke-width="1.9" class="sb-icon" />
          <span class="sb-label">{{ albumName(a) }}</span>
          <span class="sb-count">{{ a.count }}</span>
        </button>
        <button v-if="a.kind !== 'favorites'" type="button" class="more" :title="t('Album options', 'Opciones del álbum')" @click.stop="albumMenu(a, $event)"><MoreHorizontal :size="15" :stroke-width="2.2" /></button>
      </div>

      <template v-if="hiddenAlbums.length">
        <div class="sb-group fold" @click="toggleHidden">
          <span>{{ t('Hidden', 'Ocultos') }}</span>
          <ChevronRight :size="13" :stroke-width="2.6" class="head-chevron" :class="{ open: hiddenOpen }" />
        </div>
        <template v-if="hiddenOpen">
          <div v-for="a in hiddenAlbums" :key="a.id" class="item-wrap has-more">
            <button
              type="button"
              class="sb-item"
              :class="{ active: section === `album:${a.id}` }"
              @click="section = `album:${a.id}`"
              @contextmenu.prevent="albumMenu(a, $event)"
            >
              <component :is="albumIcon(a)" :size="18" :stroke-width="1.9" class="sb-icon" />
              <span class="sb-label">{{ albumName(a) }}</span>
              <span class="sb-count">{{ a.count }}</span>
            </button>
            <button type="button" class="more" :title="t('Album options', 'Opciones del álbum')" @click.stop="albumMenu(a, $event)"><MoreHorizontal :size="15" :stroke-width="2.2" /></button>
          </div>
        </template>
      </template>

      <template #footer>
        <div v-if="disk" class="sb-storage">
          <div class="sb-meter"><i :style="{ width: `${usedPct}%` }" :class="{ full: usedPct > 90 }" /></div>
          <p>{{ t(`${formatSize(disk.free)} available of ${formatSize(disk.used + disk.free)}`, `${formatSize(disk.free)} disponibles de ${formatSize(disk.used + disk.free)}`) }}</p>
        </div>
      </template>
    </AppSidebar>

    <main class="main"><Gallery v-model:section="section" :albums="albums" :library-version="libraryVersion" @albums-changed="onAlbumsChanged" /></main>
  </div>
  <div v-else class="splash"><Spinner :size="26" /></div>

  <ContextMenu />
  <AlertHost />
</template>

<style>
html, body, #app { height: 100%; }
body { overflow: hidden; }
* { user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
</style>

<style scoped>
.app { display: flex; height: 100dvh; background: var(--bg); }
.main { flex: 1; min-width: 0; display: flex; }
.splash { height: 100dvh; display: grid; place-items: center; }

.head-btn { width: 20px; height: 20px; display: grid; place-items: center; border-radius: 6px; color: var(--label-2); }
.head-btn:hover { background: var(--fill-3); color: var(--label); }
.head-chevron { color: var(--label-3); transition: transform 0.2s; }
.head-chevron.open { transform: rotate(90deg); }
.item-wrap { position: relative; }
.more { position: absolute; right: 4px; top: 4px; width: 24px; height: 24px; display: none; place-items: center; border-radius: 7px; color: var(--label-2); }
.more:hover { background: var(--fill-3); color: var(--label); }
.item-wrap:hover .more, .item-wrap:focus-within .more { display: grid; }
.item-wrap.has-more:hover .sb-count, .item-wrap.has-more:focus-within .sb-count { visibility: hidden; }
@media (hover: none) { .item-wrap .more { display: grid; } .item-wrap.has-more .sb-count { visibility: hidden; } }
</style>
