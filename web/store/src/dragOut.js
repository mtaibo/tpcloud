// Dragging files out of the store into another page (a chat with an AI, a mail being written)
// or onto the desktop. A drag can only carry files the page already holds the moment it starts,
// so files are fetched ahead: when the pointer rests on one, presses it, or it gets selected.
// Big files are left out (they'd fill the memory); they still go to the desktop in Chrome
// through `DownloadURL`, one at a time.

const MAX_FILE = 100 * 1024 * 1024
const MAX_TOTAL = 400 * 1024 * 1024

const cache = new Map() // key → { file, promise, size, used }

function evict() {
  let total = 0
  for (const c of cache.values()) total += c.size
  const old = [...cache.entries()].filter(([, c]) => c.file).sort((a, b) => a[1].used - b[1].used)
  for (const [key, c] of old) {
    if (total <= MAX_TOTAL) break
    cache.delete(key)
    total -= c.size
  }
}

/** `item` = { key, url, name, size }: starts fetching it if it fits and isn't held yet. */
export function prefetchFile(item) {
  if (!item || item.size > MAX_FILE) return
  const held = cache.get(item.key)
  if (held) { held.used = Date.now(); return }
  const entry = { file: null, size: item.size || 0, used: Date.now(), promise: null }
  entry.promise = fetch(item.url)
    .then(res => {
      if (!res.ok) throw new Error(res.status)
      return res.blob().then(blob => {
        const type = blob.type && blob.type !== 'application/octet-stream' ? blob.type : (res.headers.get('Content-Type') || '').split(';')[0]
        entry.file = new File([blob], item.name, { type: type || '' })
        entry.size = blob.size
        evict()
      })
    })
    .catch(() => cache.delete(item.key))
  cache.set(item.key, entry)
  evict()
}

/**
 * Puts the held files on a drag that's starting. Returns how many were added and how many
 * aren't ready yet (still loading or too big).
 */
export function putFilesOnDrag(dataTransfer, items) {
  let added = 0
  for (const item of items) {
    const held = cache.get(item.key)
    if (!held?.file) continue
    try {
      dataTransfer.items.add(held.file)
      held.used = Date.now()
      added++
    } catch { /* this browser doesn't take files on a drag */ }
  }
  // Chrome saves this one to the desktop or a Finder window when dropped there.
  if (items.length === 1) {
    const [item] = items
    const url = new URL(item.url, location.href).href
    try { dataTransfer.setData('DownloadURL', `${cache.get(item.key)?.file?.type || 'application/octet-stream'}:${item.name}:${url}`) } catch { /* not Chrome */ }
  }
  dataTransfer.effectAllowed = 'copy'
  return { added, missing: items.length - added, tooBig: items.filter(i => i.size > MAX_FILE).length }
}
