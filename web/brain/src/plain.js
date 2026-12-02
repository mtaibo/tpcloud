// A note's summary as plain text: no Markdown marks, links shown by their label.
export function plain(text = '') {
  return String(text)
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, '$2')
    .replace(/\[\[([^\]]+)\]\]/g, (_, t) => t.split('/').pop())
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/^[-*>#\s]+/, '')
    .replace(/[*_`]/g, '')
    .trim()
}
