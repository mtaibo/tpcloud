import { computed, reactive, ref } from 'vue'
import { t } from '@ui/i18n.js'

// Where the browser is and how it shows things, shared by the sidebar, the browser and the
// phone's tabs. Folders are addressed as (location, path) like the API.
function stored(key, fallback) {
  try { return localStorage.getItem(key) ?? fallback } catch { return fallback }
}
function persist(key, value) {
  try { localStorage.setItem(key, value) } catch { /* private mode */ }
}

export const store = reactive({
  user: null,
  location: 'external',
  path: '',
  history: [],
  index: -1,
  panel: 'files', // files | links
  view: stored('tpstore-view', stored('gallery-mode', '0') === '1' ? 'icons' : 'list'),
  sortKey: stored('tpstore-sort', 'name'),
  sortAsc: stored('tpstore-sort-asc', '1') === '1',
  disk: null,
})

export const homePath = computed(() => (store.user ? `users/${store.user.email}` : ''))
export const canGoBack = computed(() => store.index > 0)
export const canGoForward = computed(() => store.index < store.history.length - 1)

// Every place visited is a step in the browser's history too, so its Back button goes back a folder
// instead of leaving, and a folder has an address of its own: ?my=Trips inside your files, or
// ?folder=shared/Trips.
const session = Math.random().toString(36).slice(2)
function url(s) {
  const params = new URLSearchParams()
  if (s.panel === 'links') params.set('view', 'links')
  else if (s.location !== 'external') { params.set('folder', s.path); params.set('location', s.location) }
  else if (s.path.startsWith(`${homePath.value}/`)) params.set('my', s.path.slice(homePath.value.length + 1))
  else if (s.path !== homePath.value) params.set('folder', s.path)
  return params.size ? `/store/?${params}` : '/store/'
}

function visit(step, replace = false) {
  const current = store.history[store.index]
  if (current && current.panel === step.panel && current.location === step.location && current.path === step.path) return show(step)
  store.history = [...store.history.slice(0, store.index + 1), step]
  store.index = store.history.length - 1
  show(step)
  history[replace ? 'replaceState' : 'pushState']({ session, index: store.index }, '', url(step))
}
function show(step) {
  store.panel = step.panel
  store.location = step.location
  store.path = step.path
}

export function navigate(location, path) { visit({ panel: 'files', location, path }, store.index < 0) }
export function openLinks() { visit({ panel: 'links', location: store.location, path: store.path }, store.index < 0) }

// What the address asks for when the page opens: a folder (and a file to point at), or the links.
export function openAddress() {
  const params = new URLSearchParams(window.location.search)
  const clean = name => (params.get(name) || '').replace(/^\/+|\/+$/g, '')
  const folder = params.has('my') ? `${homePath.value}/${clean('my')}`.replace(/\/$/, '') : clean('folder')
  if (params.get('view') === 'links') { store.path = homePath.value; openLinks() }
  else navigate(params.get('location') || 'external', folder || homePath.value)
  return params.get('select')
}

window.addEventListener('popstate', e => {
  if (e.state?.session === session && store.history[e.state.index]) {
    store.index = e.state.index
    show(store.history[store.index])
    return
  }
  store.history = []
  store.index = -1
  openAddress()
})
export function goBack() { if (canGoBack.value) history.back() }
export function goForward() { if (canGoForward.value) history.forward() }

export function parentOf(path) {
  const parts = path.split('/').filter(Boolean)
  const root = rootOf(path)
  if (parts.join('/') === root) return null
  parts.pop()
  return parts.join('/')
}

export function rootOf(path) {
  if (path === 'shared' || path.startsWith('shared/')) return 'shared'
  return homePath.value
}

export function folderTitle(path) {
  if (!path) return t('Files', 'Archivos')
  if (path === homePath.value) return t('My files', 'Mis archivos')
  if (path === 'shared') return t('Shared', 'Compartido')
  return path.split('/').filter(Boolean).at(-1)
}

export function setView(view) {
  store.view = view
  persist('tpstore-view', view)
}

export function setSort(key) {
  if (store.sortKey === key) store.sortAsc = !store.sortAsc
  else { store.sortKey = key; store.sortAsc = key === 'name' || key === 'kind' }
  persist('tpstore-sort', store.sortKey)
  persist('tpstore-sort-asc', store.sortAsc ? '1' : '0')
}

export async function loadDisk() {
  try {
    const res = await fetch('/store/api/files/disk')
    if (res.ok) store.disk = await res.json()
  } catch { /* the meter just stays hidden */ }
}

// A search across the current folder, shared by the toolbar field and the list.
export const query = ref('')
