<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Camera, ChevronRight, EyeOff, Images, MoreHorizontal, Plus, Smartphone } from 'lucide-vue-next'
import AlertHost from '@ui/AlertHost.vue'
import AppBar from '@ui/AppBar.vue'
import AppSidebar from '@ui/AppSidebar.vue'
import Spinner from '@ui/Spinner.vue'
import ContextMenu from '@ui/ContextMenu.vue'
import Gallery from './components/Gallery.vue'
import { syncLang, t } from '@ui/i18n.js'
import { openMenu } from '@ui/menu.js'
import { formatSize } from './utils/formatSize.js'
import { albumIcon, albumMenuItems, albumName, createAlbum } from './albums.js'

// The gallery as a section of its own, next to the store it keeps its photos in (and that
// serves its API): the photos backed up from the iPhone, and in time albums too.
const user = ref(null)
const section = ref(readAddress()) // all | camera | screenshots | album:<id>
const albums = ref([])
const disk = ref(null)
const libraryVersion = ref(0) // bumped when the library's photos may have changed (an album keeping them out)
const hiddenOpen = ref(readHiddenOpen())

// What's open has an address (?in=camera), and the browser's Back goes to what was open before.
function readAddress() {
  const asked = new URLSearchParams(window.location.search).get('in') || ''
  return /^(camera|screenshots|album:\d+)$/.test(asked) ? asked : 'all'
}
const onBack = () => { section.value = readAddress() }
watch(section, now => {
  if (now !== readAddress()) history.pushState(null, '', now === 'all' ? '/photos/' : `/photos/?in=${now}`)
})
onUnmounted(() => window.removeEventListener('popstate', onBack))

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

// On a phone the hidden ones are one chip, with a menu.
function hiddenMenu(e) {
  openMenu(e.currentTarget, hiddenAlbums.value.map(a => ({ label: albumName(a), icon: albumIcon(a), checked: section.value === `album:${a.id}`, action: () => { section.value = `album:${a.id}` } })), t('Hidden', 'Ocultos'))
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
  window.addEventListener('popstate', onBack)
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

// Favoritos and, later, albums of your own, each with how many photos it holds.
async function loadAlbums() {
  try {
    const res = await fetch('/store/api/albums')
    if (res.ok) albums.value = await res.json()
  } catch { /* the section just stays empty */ }
}
</script>

<template>
  <template v-if="user">
    <AppBar :user="user" active="photos" wide />
    <div class="panels">
      <AppSidebar>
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
          <button type="button" class="head-btn" :title="t('New album', 'Nuevo álbum')" @click="newAlbum"><Plus :size="16" :stroke-width="2.2" /></button>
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
          <div class="sb-group fold" role="button" tabindex="0" :aria-expanded="hiddenOpen" @click="toggleHidden" @keydown.enter="toggleHidden">
            <span>{{ t('Hidden', 'Ocultos') }}</span>
            <ChevronRight :size="13" :stroke-width="2.6" class="head-chevron" :class="{ open: hiddenOpen }" />
          </div>
          <template v-if="hiddenOpen">
            <div v-for="a in hiddenAlbums" :key="a.id" class="item-wrap has-more side-only">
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

        <button v-if="hiddenAlbums.length" type="button" class="sb-item chip" :class="{ active: hiddenAlbums.some(a => section === `album:${a.id}`) }" @click="hiddenMenu"><EyeOff :size="18" :stroke-width="1.9" class="sb-icon" />{{ t('Hidden', 'Ocultos') }}</button>
        <button type="button" class="sb-item chip" @click="newAlbum"><Plus :size="18" :stroke-width="1.9" class="sb-icon" />{{ t('New album', 'Nuevo álbum') }}</button>

        <template #footer>
          <div v-if="disk" class="sb-storage">
            <div class="sb-meter"><i :style="{ width: `${usedPct}%` }" :class="{ full: usedPct > 90 }" /></div>
            <p>{{ t(`${formatSize(disk.free)} free`, `Quedan ${formatSize(disk.free)} libres`) }}</p>
          </div>
        </template>
      </AppSidebar>

      <main><Gallery v-model:section="section" :albums="albums" :library-version="libraryVersion" @albums-changed="onAlbumsChanged" /></main>
    </div>
  </template>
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
.splash { height: 100dvh; display: grid; place-items: center; }
.head-btn { width: 26px; height: 26px; margin: -4px -6px -4px 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.head-btn:hover { background: var(--fill-3); color: var(--label); }
.fold { cursor: pointer; }
.head-chevron { color: var(--label-3); transition: transform 0.2s; }
.head-chevron.open { transform: rotate(90deg); }
.item-wrap { position: relative; flex-shrink: 0; }
.more { position: absolute; right: 6px; top: 6px; width: 26px; height: 26px; display: none; place-items: center; border-radius: 50%; color: var(--label-2); }
.more:hover { background: var(--fill-3); color: var(--label); }
.chip { display: none; }
@media (min-width: 768px) {
  .item-wrap:hover .more, .item-wrap:focus-within .more { display: grid; }
  .item-wrap.has-more:hover .sb-count, .item-wrap.has-more:focus-within .sb-count { visibility: hidden; }
  @media (hover: none) { .item-wrap .more { display: grid; } .item-wrap.has-more .sb-count { visibility: hidden; } }
}
@media (max-width: 767px) { .chip { display: flex; } }
</style>
