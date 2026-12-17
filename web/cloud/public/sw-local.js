// TPCloud's home route. On the public address (cloud.example.com), at home, the pages' heavy
// requests (listings, thumbnails, previews, videos, downloads) are sent to the network's local
// address (cloud.local) instead of around the internet: same paths, same answers, many times
// faster. The page tells this worker where home is and gives it a token standing in for its session
// there (auth's /auth/handoff/local-route); with no word from the page, or when home doesn't
// answer, every request goes the usual way. Only reads are routed: anything that changes something
// still goes through the public address.

let route = null // { local, token, until }
let downUntil = 0

const ROUTED = /^\/store\/api\/(files\/(list|search|tree|thumbnail|poster|preview|view|download|download-zip|disk)|photos\/|albums)/

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))

self.addEventListener('message', event => {
  const data = event.data || {}
  if (data.type !== 'tpcloud-home-route') return
  route = data.route ? { ...data.route, until: Date.now() + (data.route.expires_in - 60) * 1000 } : null
  downUntil = 0
})

self.addEventListener('fetch', event => {
  const request = event.request
  if (request.method !== 'GET' || !route || Date.now() > route.until || Date.now() < downUntil) return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || !ROUTED.test(url.pathname)) return
  event.respondWith(viaHome(request, url))
})

async function viaHome(request, url) {
  const target = new URL(route.local + url.pathname + url.search)
  target.searchParams.set('ht', route.token)
  const wanted = {}
  const range = request.headers.get('Range')
  if (range) wanted.Range = range
  const stop = new AbortController()
  // Home answers in a few milliseconds when it's there; not waiting long when it isn't.
  const timer = setTimeout(() => stop.abort(), 2500)
  try {
    const response = await fetch(target, { mode: 'cors', credentials: 'omit', headers: wanted, signal: stop.signal })
    clearTimeout(timer)
    if (response.status === 401 || response.status === 403) {
      // The token is over (the host restarted, say): the page asks for a new one.
      route = null
      for (const client of await self.clients.matchAll()) client.postMessage({ type: 'tpcloud-home-route-expired' })
      return fetch(request)
    }
    // Handed over as this address's own answer: the pages' policy only lets them read answers
    // from their own address, and checks where an answer came from, not only where it was asked.
    // Security headers MUST survive this hop (especially Store's sandbox CSP on /view and /preview),
    // otherwise an uploaded HTML/SVG viewed at home would run scripts on this main origin.
    const headers = new Headers()
    for (const name of ['Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges', 'Content-Disposition', 'Cache-Control', 'ETag', 'Last-Modified', 'Content-Security-Policy', 'X-Content-Type-Options']) {
      const value = response.headers.get(name)
      if (value) headers.set(name, value)
    }
    headers.set('X-Content-Type-Options', 'nosniff')
    if (/^\/store\/api\/files\/(view|preview)$/.test(url.pathname)) {
      const ct = (headers.get('Content-Type') || '').toLowerCase()
      if (!ct.startsWith('application/pdf') && !headers.has('Content-Security-Policy')) {
        headers.set('Content-Security-Policy', "sandbox; default-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'unsafe-inline'")
      }
    }
    return new Response(response.body, { status: response.status, statusText: response.statusText, headers })
  } catch {
    clearTimeout(timer)
    // Not at home after all, or the device doesn't trust home's certificate: the usual way for a
    // minute before trying again.
    downUntil = Date.now() + 60000
    return fetch(request)
  }
}
