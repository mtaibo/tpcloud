import { ref } from 'vue'

// Some modules don't open from everywhere: one at an address of its own only answers at home and over
// Tailscale, and the gateway says 404 elsewhere. Asked before going, so whoever taps it stays where
// they are and is told, instead of landing on an empty page.
export const away = ref('') // the name of the app that doesn't open from here
let timer = null

export function tellAway(name) {
  away.value = name
  clearTimeout(timer)
  timer = setTimeout(() => { away.value = '' }, 7000)
}

// A tap on the way to a place ({ name, href, external }).
export async function go(place, event) {
  if (event && (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) return // a new tab: the gateway sends it home with `?away`
  if (!place.external) {
    if (!event) window.location.href = place.href
    return
  }
  event?.preventDefault()
  away.value = ''
  const stop = new AbortController()
  const limit = setTimeout(() => stop.abort(), 2500)
  try {
    const answer = await fetch(place.href, { method: 'HEAD', redirect: 'manual', signal: stop.signal })
    if (answer.status === 404) return tellAway(place.name)
  } catch { /* the browser will say what's wrong */ } finally {
    clearTimeout(limit)
  }
  window.location.href = place.href
}

// Opened by its address (a bookmark, a new tab) from where it doesn't: the gateway brings them to the
// dashboard with `?away=<module>`. Read at once, before the dashboard cleans its address.
const asked = new URLSearchParams(window.location.search).get('away')
export function tellAsked(places) {
  const place = asked && places.find(p => p.external && p.href === `/${asked}/`)
  if (place) tellAway(place.name)
}
