// How the brain names things (brain 2, 2026-12-07): a folder's own note is named after the folder
// (`projects/tpcloud/tpcloud.md`), the root's is `brain.md`, and the manual for AIs is `manual/`.
export const ROOT_NOTE = 'brain.md'
export const MANUAL = 'manual'

export function folderNote(folder = '') {
  const f = folder.replace(/^\/+|\/+$/g, '')
  return f ? `${f}/${f.split('/').pop()}.md` : ROOT_NOTE
}

export function isFolderNote(path = '') {
  if (path === ROOT_NOTE) return true
  const i = path.lastIndexOf('/')
  if (i < 0) return false
  const folder = path.slice(0, i)
  return path.slice(i + 1) === `${folder.split('/').pop()}.md`
}

// The top branches, by what they are.
export const BRANCH_NAMES = {
  manual: ['Manual', 'Manual'], inbox: ['Inbox', 'Bandeja'], tasks: ['Tasks', 'Tareas'], me: ['Me', 'Yo'], projects: ['Projects', 'Proyectos'],
  udc: ['University', 'Universidad'], topics: ['Topics', 'Temas'], monitors: ['Watching', 'Vigilando'], journal: ['Journal', 'Diario'], sources: ['Sources', 'Fuentes'],
}
