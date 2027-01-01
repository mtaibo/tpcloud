<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { mix, skyAt } from './sky.js'

// Hills in the mist under the sky of this very hour. Drawn here: no picture to download and nobody's
// photo to ask for. The same hills every time; only the light changes.
const W = 1600
const H = 900
const now = ref(new Date())
const sky = computed(() => skyAt(now.value))

// A ridge is a few waves of different lengths, rougher the nearer it is.
function ridge(seed, base, height, rough) {
  const points = []
  for (let x = 0; x <= W; x += 8) {
    const u = x / W
    let y = 0
    let size = 1
    let freq = 1.6
    for (let k = 0; k < 7; k++) {
      y += size * Math.sin(u * freq * Math.PI * 2 + seed * (k + 1) * 1.7)
      size *= rough
      freq *= 1.93
    }
    points.push(`${x} ${(base - y * height).toFixed(1)}`)
  }
  return `M0 ${H}L${points.join('L')}L${W} ${H}z`
}
const RIDGES = [[2.1, 470, 46, 0.5], [5.3, 540, 52, 0.48], [1.2, 610, 48, 0.46], [3.7, 690, 50, 0.47], [0.6, 770, 44, 0.5], [4.4, 850, 38, 0.55]]
const shapes = RIDGES.map(r => ridge(...r))
const hills = computed(() => shapes.map((d, i) => {
  const t = (i / (shapes.length - 1)) ** 0.85
  const color = mix(mix(sky.value.horizon, sky.value.far, 0.55), sky.value.near, t)
  return { d, top: color, mist: mix(color, sky.value.horizon, 0.42 * (1 - t)) }
}))

// The sun crosses from six to nine; then the moon stays put.
const light = computed(() => {
  const { hour, night } = sky.value
  if (night) return { x: 1180, y: 170, r: 34, color: '#e9eefb', glow: 0.25 }
  const t = (hour - 6) / 15
  return { x: 260 + t * 1080, y: 470 - Math.sin(t * Math.PI) * 350, r: 42, color: '#fff3dc', glow: 0.6 }
})
const stars = Array.from({ length: 70 }, (_, i) => ({ x: (i * 397) % W, y: ((i * 211) % 400) + 10, r: 0.8 + (i % 4) * 0.35 }))

let timer = null
onMounted(() => { timer = setInterval(() => { now.value = new Date() }, 300000) })
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
    <defs>
      <linearGradient id="ls-sky" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" :stop-color="sky.top" /><stop offset="0.34" :stop-color="sky.middle" /><stop offset="0.62" :stop-color="sky.horizon" />
      </linearGradient>
      <radialGradient id="ls-glow"><stop offset="0" :stop-color="light.color" :stop-opacity="light.glow" /><stop offset="0.25" :stop-color="light.color" :stop-opacity="light.glow * 0.45" /><stop offset="0.6" :stop-color="light.color" :stop-opacity="light.glow * 0.1" /><stop offset="1" :stop-color="light.color" stop-opacity="0" /></radialGradient>
      <linearGradient v-for="(h, i) in hills" :id="`ls-${i}`" :key="i" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" :stop-color="h.top" /><stop offset="0.55" :stop-color="h.mist" />
      </linearGradient>
    </defs>
    <rect :width="W" :height="H" fill="url(#ls-sky)" />
    <g v-if="sky.night" fill="#fff" opacity="0.7"><circle v-for="(s, i) in stars" :key="i" :cx="s.x" :cy="s.y" :r="s.r" /></g>
    <circle :cx="light.x" :cy="light.y" :r="light.r * 11" fill="url(#ls-glow)" />
    <circle :cx="light.x" :cy="light.y" :r="light.r" :fill="light.color" />
    <path v-for="(h, i) in hills" :key="i" :d="h.d" :fill="`url(#ls-${i})`" />
  </svg>
</template>
