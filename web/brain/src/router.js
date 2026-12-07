import { reactive } from 'vue'

// A small router for the panel's few screens, under /brain/: the path picks the screen and the
// query carries what's open in it (/brain/notes?path=projects/tpcloud/tpcloud.md).
const BASE = '/brain/'

function read() {
  const path = window.location.pathname.startsWith(BASE) ? window.location.pathname.slice(BASE.length) : ''
  return { view: path.split('/')[0] || 'home', query: Object.fromEntries(new URLSearchParams(window.location.search)) }
}

export const route = reactive(read())

export function go(view, query = {}, replace = false) {
  const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== '')).toString()
  const url = BASE + (view === 'home' ? '' : view) + (qs ? `?${qs}` : '')
  if (replace) history.replaceState(null, '', url)
  else history.pushState(null, '', url)
  Object.assign(route, read())
}

export function openNote(path) {
  go('notes', { path })
}

window.addEventListener('popstate', () => Object.assign(route, read()))
