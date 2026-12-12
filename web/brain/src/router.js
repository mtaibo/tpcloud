import { reactive } from 'vue'

// A small router for the panel's few screens (the graph is the first one), under /brain/: the path picks the screen and the
// query carries what's open in it (/brain/notes?path=projects/tpcloud/tpcloud.md).
const BASE = '/brain/'

function read() {
  const path = window.location.pathname.startsWith(BASE) ? window.location.pathname.slice(BASE.length) : ''
  let view = path.split('/')[0] || 'graph'
  const query = Object.fromEntries(new URLSearchParams(window.location.search))
  // Screens that went away in the redesign (2026-12-12): the overview is the graph now, «You» is me/ in Notes.
  if (view === 'home') view = 'graph'
  if (view === 'me') { view = 'notes'; query.path ||= 'me/me.md' }
  return { view, query }
}

export const route = reactive(read())

export function go(view, query = {}, replace = false) {
  const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== '')).toString()
  const url = BASE + (view === 'graph' ? '' : view) + (qs ? `?${qs}` : '')
  if (replace) history.replaceState(null, '', url)
  else history.pushState(null, '', url)
  Object.assign(route, read())
}

export function openNote(path) {
  go('notes', { path })
}

window.addEventListener('popstate', () => Object.assign(route, read()))
