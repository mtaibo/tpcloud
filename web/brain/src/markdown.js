import DOMPurify from 'dompurify'
import { marked } from 'marked'

// Notes rendered as HTML: Markdown through marked, then cleaned by DOMPurify (notes can come from
// any AI or an import, so nothing in them may run). [[Links]] become links to the note they name,
// resolved by the brain's own rules (path, id, title or file name) when clicked.

marked.setOptions({ gfm: true, breaks: false })

const WIKI = /\[\[([^\]|#\n]+)(#[^\]|\n]*)?(?:\|([^\]\n]+))?\]\]/g

export function render(body) {
  const withLinks = body.replace(WIKI, (_, target, _anchor, label) => {
    const text = (label || target).replace(/[[\]]/g, '')
    return `<a href="#" data-note="${encodeURIComponent(target.trim())}">${text}</a>`
  })
  const html = marked.parse(withLinks)
  return DOMPurify.sanitize(html, { ADD_ATTR: ['data-note'], FORBID_TAGS: ['style', 'form', 'input'] })
}

// Relative links to other .md files in a note (as agents wrote them) are notes too.
export function resolveRelative(from, target) {
  const parts = from.split('/').slice(0, -1)
  for (const piece of target.split('/')) {
    if (!piece || piece === '.') continue
    if (piece === '..') parts.pop()
    else parts.push(piece)
  }
  return parts.join('/')
}
