import { reactive } from 'vue'

// How a blind moves on screen. A real one says where it is once a second, in whole numbers and a
// little late, and goes at a steady speed in between. So its slats run at that speed and each report
// only nudges them: they never step back, and they slow down to where it really stopped.

const SOFT = 220 // ms to get up to speed
const NUDGE = 700 // ms to make up for what a report corrects
const SETTLE = 180 // ms to come to rest
const TURN = 1000 // what the motor waits before going the other way
const SILENCE = 4500 // nothing heard for this long: it isn't moving

/** id -> { shown, target, going }: where its slats are drawn (100 = open), where it's been
 *  sent, and 1 up, -1 down, 0 still. */
export const motion = reactive({})
const inner = {} // id -> { real, at, v, up, down, seen, sent, heard }

const speed = time => 100 / ((time || 3000) * 10) // % per ms; the times are hundredths of a second
const within = p => Math.min(100, Math.max(0, p))

let frame = 0
let last = 0
function run() {
  if (frame) return
  last = performance.now()
  frame = requestAnimationFrame(tick)
}
function tick(now) {
  const dt = Math.max(0, now - last)
  last = now
  let busy = false
  for (const id in inner) if (step(motion[id], inner[id], now, dt)) busy = true
  frame = busy ? requestAnimationFrame(tick) : 0
}
function step(m, b, now, dt) {
  if (m.going && now - b.heard > SILENCE) rest(m)
  if (!m.going) {
    b.v = 0
    const gap = b.real - m.shown
    m.shown = Math.abs(gap) < 0.05 ? b.real : m.shown + gap * (1 - Math.exp(-dt / SETTLE))
    return m.shown !== b.real
  }
  const pace = m.going * (m.going > 0 ? b.up : b.down)
  const end = m.target ?? (m.going > 0 ? 100 : 0)
  const started = now >= b.at
  b.v += ((started ? pace : 0) - b.v) * (1 - Math.exp(-dt / SOFT))
  let guess = b.real + pace * Math.max(0, now - b.at)
  if ((guess - end) * m.going > 0) guess = end
  let by = b.v * dt + (started ? (guess - m.shown) * (1 - Math.exp(-dt / NUDGE)) : 0)
  if (by * m.going < 0) by = 0
  const next = m.shown + by
  m.shown = within((next - end) * m.going > 0 && (m.shown - end) * m.going <= 0 ? end : next)
  return true
}
function rest(m) {
  m.going = 0
  m.target = null
}

/** A blind's state, as the house says it. `late`: it may be old news, so it can't correct a move. */
export function report(id, state, prefs, late = false) {
  const position = state?.position ?? 0
  const now = performance.now()
  if (!motion[id]) {
    motion[id] = { shown: position, target: null, going: 0 }
    inner[id] = { real: position, at: now, v: 0, seen: null, sent: 0, heard: now }
  }
  const m = motion[id]
  const b = inner[id]
  b.up = speed(prefs?.up_time)
  b.down = speed(prefs?.down_time)
  if (b.seen === state) return // the same news again: another blind moved, or its name changed
  b.seen = state

  const before = b.real
  const fresh = now - b.sent < 2500
  if (!state?.motor_state) {
    if (fresh && m.going && Math.abs(position - before) < 2 && Math.abs(position - (m.target ?? -9)) >= 2) return // it hasn't set off yet
    b.real = position
    rest(m)
  } else {
    if (late && m.going) return
    const way = Math.sign(position - before)
    if (way && way !== m.going) {
      if (fresh && m.going) return // from before it was sent the other way
      m.going = way // moved from its buttons or another screen
      m.target = null
    }
    b.real = position > 0 && position < 100 ? position + 0.5 : position // it drops the decimals
    b.at = now
    b.heard = now
  }
  run()
}

/** It's been told to go to `target`. */
export function go(id, target) {
  const m = motion[id]
  const b = inner[id]
  if (!m) return
  const now = performance.now()
  const was = m.going
  m.target = target
  m.going = Math.sign(target - m.shown)
  if (!m.going) return rest(m)
  b.real = m.shown
  b.at = was && was !== m.going ? now + TURN : now
  b.sent = b.heard = now
  run()
}

/** It's been told to stop: it stays where it's seen until it says exactly where. */
export function halt(id) {
  const m = motion[id]
  if (!m) return
  inner[id].real = m.shown
  inner[id].sent = 0
  rest(m)
}
