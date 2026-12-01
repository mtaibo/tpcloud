// Copying a photo to the clipboard, to paste it with ⌘V into a chat with an AI, a mail or a
// document. Browsers only let a page put PNG images there (no PDFs or other files), so the photo's
// light version (a JPEG the server makes) is drawn and handed over as PNG.
// Safari asks for the ClipboardItem in the click itself, so its content goes in as a promise.

import { toast } from './dialog.js'
import { t } from './i18n.js'

async function toPng(url) {
  const res = await fetch(url)
  if (!res.ok) throw new Error(res.status)
  const bitmap = await createImageBitmap(await res.blob())
  const canvas = document.createElement('canvas')
  canvas.width = bitmap.width
  canvas.height = bitmap.height
  canvas.getContext('2d').drawImage(bitmap, 0, 0)
  bitmap.close?.()
  return new Promise((resolve, reject) => canvas.toBlob(b => (b ? resolve(b) : reject(new Error('png'))), 'image/png'))
}

export const canCopyImages = typeof window !== 'undefined' && 'ClipboardItem' in window && !!navigator.clipboard?.write

/** Copies the image at `url` (a photo's preview). Call it straight from the click. */
export async function copyImage(url) {
  try {
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': toPng(url) })])
    toast(t('Copied. Paste it anywhere with ⌘V.', 'Copiada. Pégala donde quieras con ⌘V.'), 'check-circle')
  } catch {
    toast(t('Couldn’t copy the photo', 'No se ha podido copiar la foto'), 'warning')
  }
}
