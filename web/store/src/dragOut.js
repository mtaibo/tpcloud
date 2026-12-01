// Dragging a file out of the store onto the desktop or a Finder window, where Chrome saves it
// through `DownloadURL`. Browsers don't hand a page's files to another page (a chat with an AI):
// they keep files put on a drag by a page to that page, so nothing is fetched ahead for that.
// The drag shows the file's own picture with its name under it, like the Finder, instead of the
// browser's snapshot of the whole row.

const SIZE = 64

/** `iconEl`: the item's picture (ItemIcon's root), cloned for the drag's image. */
export function startDragOut(e, { name, url, iconEl }) {
  const dt = e.dataTransfer
  const absolute = new URL(url, location.href).href
  try { dt.setData('DownloadURL', `application/octet-stream:${name}:${absolute}`) } catch { /* not Chrome */ }
  dt.effectAllowed = 'copy'
  if (!iconEl) return

  const card = document.createElement('div')
  card.className = 'drag-out-card'
  Object.assign(card.style, {
    position: 'fixed', top: '-1000px', left: '-1000px', zIndex: '-1',
    display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '4px',
    width: '150px', padding: '6px', pointerEvents: 'none',
    font: '500 12px/1.3 -apple-system, BlinkMacSystemFont, "SF Pro Text", system-ui, sans-serif',
  })
  const pic = iconEl.cloneNode(true)
  Object.assign(pic.style, { width: `${SIZE}px`, height: `${SIZE}px`, flexShrink: '0' })
  const label = document.createElement('span')
  label.textContent = name
  Object.assign(label.style, {
    maxWidth: '140px', padding: '2px 7px', borderRadius: '5px',
    background: 'var(--accent, #0a84ff)', color: '#fff',
    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
  })
  card.append(pic, label)
  document.body.appendChild(card)
  dt.setDragImage(card, 75, SIZE / 2 + 6)
  // The browser takes its picture of the card right away; it isn't needed after that.
  setTimeout(() => card.remove(), 0)
}
