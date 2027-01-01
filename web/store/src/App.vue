<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { DatabaseBackup } from 'lucide-vue-next'
import AlertHost from '@ui/AlertHost.vue'
import AppBar from '@ui/AppBar.vue'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import Sidebar from './components/Sidebar.vue'
import FileBrowser from './components/FileBrowser.vue'
import SharesPanel from './components/SharesPanel.vue'
import FileViewer from './components/FileViewer.vue'
import ContextMenu from '@ui/ContextMenu.vue'
import TransferPanel from './components/TransferPanel.vue'
import BackupSheet from './components/BackupSheet.vue'
import { loadDisk, openAddress, store } from './store.js'
import { transferSummary } from './transferSummary.js'
import { syncLang, t } from '@ui/i18n.js'

const ready = ref(false)
const viewer = ref(null) // { token, info } for /store/<token>, a file opened in its own tab
const transfersOpen = ref(false)
const backupOpen = ref(false)
const reveal = ref('') // a file the address points at
const browser = ref(null)
const summary = transferSummary()
const menu = computed(() => [store.user?.is_admin && { label: t('Backup…', 'Copia de seguridad…'), icon: DatabaseBackup, action: () => { backupOpen.value = true } }])

// Somebody else's public link opens in the browser of files, like one more folder.
async function openShare(entry) {
  if (!entry.share?.is_file) store.panel = 'files'
  await nextTick()
  browser.value?.openShareLink(entry)
}

onMounted(async () => {
  try {
    const res = await fetch('/auth/passkey/me')
    if (!res.ok) throw new Error()
    store.user = await res.json()
    syncLang(store.user)
  } catch {
    window.location.href = `/auth/signin?next=${encodeURIComponent(window.location.pathname)}`
    return
  }

  const parts = window.location.pathname.replace(/^\/store\/?/, '').split('/')
  // The gallery used to live here; it's its own section now.
  if (parts[0] === 'gallery') {
    window.location.replace('/photos/')
    return
  }
  const token = parts.length === 1 && parts[0] ? parts[0] : null
  if (token) {
    const info = await fetch(`/store/api/files/open/${token}/info`)
    if (info.ok) {
      viewer.value = { token, info: await info.json() }
      ready.value = true
      return
    }
  }

  reveal.value = openAddress() || ''
  loadDisk()
  ready.value = true
})
</script>

<template>
  <FileViewer
    v-if="ready && viewer"
    :filename="viewer.info.filename"
    :content-type="viewer.info.content_type"
    :file-url="`/store/api/files/open/${viewer.token}`"
  />

  <template v-else-if="ready">
    <AppBar :user="store.user" active="store" wide :menu="menu" />
    <div class="panels">
      <Sidebar />
      <main>
        <FileBrowser v-show="store.panel === 'files'" ref="browser" :reveal="reveal" />
        <SharesPanel v-if="store.panel === 'links'" @open="openShare" />
      </main>
    </div>
    <button v-if="summary.count" type="button" class="transfers" @click="transfersOpen = true">{{ summary.label }}</button>
    <Sheet v-model:open="transfersOpen" :title="t('Transfers', 'Transferencias')"><TransferPanel inline /></Sheet>
    <BackupSheet v-if="backupOpen" @close="backupOpen = false" />
  </template>

  <div v-else class="splash"><Spinner :size="26" /></div>

  <ContextMenu />
  <AlertHost />
</template>

<style>
html, body, #app { height: 100%; }
body { overflow: hidden; }
* { user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
input, textarea, [contenteditable], .mono { user-select: text; -webkit-user-select: text; }
</style>

<style scoped>
.splash { height: 100dvh; display: grid; place-items: center; }
/* While something goes up or down, on a phone (a computer has it in the panel on the left). */
.transfers { position: fixed; left: 50%; bottom: calc(82px + env(safe-area-inset-bottom)); z-index: 50; transform: translateX(-50%); height: 42px; padding: 0 20px; border-radius: 999px; font-size: 15px; font-weight: 600; background: var(--float); box-shadow: var(--glass-shadow); }
@media (min-width: 768px) { .transfers { display: none; } }
</style>
