import { onBeforeUnmount, onMounted, reactive } from 'vue'

// Looking closer at something: pinch (fingers or trackpad), a mouse's wheel, double click and drag.
// `frame` is the element it happens in; `size()` what's shown in it, unzoomed and centred.
export function useZoom(frame, { size, max = 6, double = true, wheel = true, swipe = null } = {}) {
  const view = reactive({ k: 1, x: 0, y: 0, moving: false })
  const fingers = new Map()
  let pinch = null
  let drag = null

  // From the middle of the frame, which is where everything is centred.
  function at(e) {
    const r = frame.value.getBoundingClientRect()
    return { x: e.clientX - r.left - r.width / 2, y: e.clientY - r.top - r.height / 2 }
  }
  function place(k, x, y) {
    const r = frame.value.getBoundingClientRect()
    const s = size()
    const limit = (v, room) => Math.min(room, Math.max(-room, v))
    view.k = Math.min(max, Math.max(1, k))
    view.x = limit(x, Math.max(0, (s.w * view.k - r.width) / 2))
    view.y = limit(y, Math.max(0, (s.h * view.k - r.height) / 2))
  }
  /** Zooms to `k` keeping what's under `p` where it is. */
  function zoomTo(k, p = { x: 0, y: 0 }) {
    const to = Math.min(max, Math.max(1, k))
    const by = to / view.k
    place(to, p.x - (p.x - view.x) * by, p.y - (p.y - view.y) * by)
  }
  const reset = () => Object.assign(view, { k: 1, x: 0, y: 0 })

  let calm = null
  function following() { // no easing while the hand leads
    view.moving = true
    clearTimeout(calm)
    calm = setTimeout(() => { if (!fingers.size) view.moving = false }, 120)
  }

  function onWheel(e) {
    const mouse = e.deltaMode === 1 || (e.deltaX === 0 && Math.abs(e.deltaY) >= 100)
    if (e.ctrlKey || (mouse && wheel)) {
      e.preventDefault()
      if (!mouse) following()
      zoomTo(view.k * Math.exp(-e.deltaY * (mouse ? 0.0025 : 0.01)), at(e))
    } else if (view.k > 1) {
      e.preventDefault()
      following()
      place(view.k, view.x - e.deltaX, view.y - e.deltaY)
    }
  }

  const two = () => {
    const [a, b] = [...fingers.values()]
    return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  }
  function onDown(e) {
    if (e.button > 0 || e.target.closest('button, a, video, input')) return
    fingers.set(e.pointerId, at(e))
    if (fingers.size === 2) { pinch = { ...two(), k: view.k }; drag = null }
    else if (fingers.size === 1) drag = { ...at(e), vx: view.x, vy: view.y, moved: false, touch: e.pointerType !== 'mouse' }
  }
  function onMove(e) {
    if (!fingers.has(e.pointerId)) return
    fingers.set(e.pointerId, at(e))
    if (pinch && fingers.size === 2) {
      view.moving = true
      const now = two()
      const to = Math.min(max, Math.max(1, pinch.k * now.d / pinch.d))
      const by = to / view.k
      place(to, now.x - (pinch.x - view.x) * by, now.y - (pinch.y - view.y) * by)
      pinch.x = now.x
      pinch.y = now.y
      return
    }
    if (!drag) return
    const p = at(e)
    if (!drag.moved && Math.hypot(p.x - drag.x, p.y - drag.y) < 6) return
    if (!drag.moved) {
      drag.moved = true
      frame.value.setPointerCapture?.(e.pointerId)
    }
    if (view.k > 1) {
      view.moving = true
      place(view.k, drag.vx + p.x - drag.x, drag.vy + p.y - drag.y)
    }
  }
  function onUp(e) {
    if (!fingers.delete(e.pointerId)) return
    const p = at(e)
    if (drag?.moved || pinch) swallow()
    if (drag?.moved && drag.touch && swipe && view.k === 1 && e.type === 'pointerup') {
      const dx = p.x - drag.x
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(p.y - drag.y)) swipe(dx < 0 ? 1 : -1)
    }
    // The finger left after a pinch goes on moving it.
    const rest = [...fingers.values()][0]
    drag = pinch && rest ? { ...rest, vx: view.x, vy: view.y, moved: true, touch: false } : null
    pinch = null
    if (!fingers.size) view.moving = false
  }
  // Letting go after moving isn't a tap on whatever is under the finger.
  function swallow() {
    const eat = e => { e.stopPropagation(); e.preventDefault() }
    frame.value.addEventListener('click', eat, { capture: true, once: true })
    setTimeout(() => frame.value?.removeEventListener('click', eat, { capture: true }), 50)
  }
  function onDouble(e) {
    if (double && !e.target.closest('button, a, video')) view.k > 1 ? reset() : zoomTo(2.5, at(e))
  }

  let from = 1
  const onGesture = e => {
    e.preventDefault()
    if (fingers.size) return // touches are already followed above
    if (e.type === 'gesturestart') from = view.k
    following()
    zoomTo(from * e.scale, at(e))
  }

  const events = { wheel: onWheel, pointerdown: onDown, pointermove: onMove, pointerup: onUp, pointercancel: onUp, dblclick: onDouble, gesturestart: onGesture, gesturechange: onGesture }
  let el = null
  onMounted(() => {
    el = frame.value
    for (const [name, f] of Object.entries(events)) el?.addEventListener(name, f, { passive: false })
  })
  onBeforeUnmount(() => {
    clearTimeout(calm)
    for (const [name, f] of Object.entries(events)) el?.removeEventListener(name, f)
  })
  return { view, zoomTo, reset }
}
