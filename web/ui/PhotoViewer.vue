<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import Icon from './Icon.vue'
import Spinner from './Spinner.vue'
import { t } from './i18n.js'
import { useZoom } from './zoom.js'

// A photo or a video on the whole screen, in Photos, Files and shared links: arrows, keys and swipes
// to go through the rest, and as close as you like into a photo. It opens the light version (a 2048 px
// JPEG, a 720p MP4) at once; looking closer brings the original, if a browser can show it.
const props = defineProps({
  items: { type: Array, required: true },
  entry: { type: Object, required: true },
  urls: { type: Object, required: true }, // { preview(entry), poster(entry), download(entry) }
  subtitle: { type: Function, default: null }, // a line under the name instead of "3 of 40"
  deletable: Boolean,
  savable: Boolean, // to the phone's photos
  favorite: { type: Function, default: null }, // whether an entry is a favourite; shows the heart
})
const emit = defineEmits(['change', 'close', 'download', 'delete', 'favorite', 'save'])

const VIDEO = /\.(mp4|mkv|avi|mov|webm|flv|m4v)$/i
const SHOWN = /\.(jpe?g|png|webp|gif|avif)$/i
const isVideo = e => e.isVideo ?? VIDEO.test(e.name)

const index = computed(() => {
  const i = props.items.indexOf(props.entry)
  return i >= 0 ? i : props.items.findIndex(e => e.name === props.entry.name)
})
const video = computed(() => isVideo(props.entry))
const line = computed(() => props.subtitle?.(props.entry) || (props.items.length > 1 ? t(`${index.value + 1} of ${props.items.length}`, `${index.value + 1} de ${props.items.length}`) : ''))

// As big as fits, whatever its own size.
const stage = ref(null)
const room = reactive({ w: 0, h: 0 })
const own = reactive({ w: 0, h: 0 })
const fit = computed(() => {
  if (!own.w || !room.w) return { w: 0, h: 0 }
  const k = Math.min(room.w / own.w, room.h / own.h)
  return { w: own.w * k, h: own.h * k }
})
const { view, zoomTo, reset } = useZoom(stage, { size: () => fit.value, max: 8, swipe: go })
const original = ref('') // once it has arrived
watch(() => view.k > 1.4, close => {
  const e = props.entry
  if (!close || original.value || video.value || !props.urls.download || !SHOWN.test(e.name)) return
  const img = new Image()
  img.onload = () => { if (props.entry === e) original.value = img.src }
  img.src = props.urls.download(e)
})

function go(step) {
  const next = props.items[index.value + step]
  if (next) emit('change', next)
}
// The neighbours are fetched meanwhile, so going through them feels instant.
watch(() => props.entry, () => {
  reset()
  original.value = ''
  own.w = own.h = 0
  for (const j of [1, -1, 2]) {
    const e = props.items[index.value + j]
    if (e) new Image().src = isVideo(e) ? props.urls.poster(e) : props.urls.preview(e)
  }
}, { immediate: true })

function onKey(e) {
  if (e.metaKey || e.ctrlKey || e.altKey) return
  const act = {
    ArrowLeft: () => go(-1), ArrowUp: () => go(-1), ArrowRight: () => go(1), ArrowDown: () => go(1),
    Escape: () => (view.k > 1 ? reset() : emit('close')), ' ': () => emit('close'),
    '+': () => zoomTo(view.k * 1.5), '=': () => zoomTo(view.k * 1.5), '-': () => zoomTo(view.k / 1.5), 0: reset,
    '.': () => props.favorite && emit('favorite', props.entry),
  }[e.key]
  if (!act || (e.key === ' ' && e.target.closest?.('button'))) return
  e.preventDefault()
  act()
}

let watcher = null
onMounted(() => {
  document.addEventListener('keydown', onKey, true)
  document.documentElement.style.overflow = 'hidden'
  watcher = new ResizeObserver(([r]) => { room.w = r.contentRect.width; room.h = r.contentRect.height; reset() })
  watcher.observe(stage.value)
})
onBeforeUnmount(() => {
  watcher?.disconnect()
  document.removeEventListener('keydown', onKey, true)
  document.documentElement.style.overflow = ''
})
</script>

<template>
  <Teleport to="body">
    <div class="look" role="dialog" aria-modal="true" :aria-label="entry.name">
      <div ref="stage" class="stage" :class="{ near: view.k > 1, moving: view.moving }" @click.self="view.k === 1 && emit('close')">
        <video v-if="video" :key="urls.preview(entry)" :src="urls.preview(entry)" :poster="urls.poster(entry)" controls autoplay playsinline preload="auto" />
        <template v-else>
          <Spinner v-if="!own.w" :size="30" class="wait" />
          <img
            :key="urls.preview(entry)" :src="original || urls.preview(entry)" :alt="entry.name" draggable="false" :class="{ in: own.w }"
            :style="{ width: `${fit.w}px`, height: `${fit.h}px`, transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }"
            @load="e => { if (!own.w) { own.w = e.target.naturalWidth; own.h = e.target.naturalHeight } }"
          />
        </template>
      </div>

      <header>
        <button type="button" class="pill one" :aria-label="t('Close', 'Cerrar')" @click="emit('close')"><Icon name="xmark" :size="20" /></button>
        <div v-show="view.k === 1" class="title"><b>{{ entry.name }}</b><small v-if="line">{{ line }}</small></div>
      </header>

      <div class="pill tools">
        <template v-if="!video">
          <button type="button" class="far" :disabled="view.k <= 1" :aria-label="t('Zoom out', 'Alejar')" @click="zoomTo(view.k / 1.5)"><Icon name="minus" :size="19" /></button>
          <button type="button" class="far much" :title="t('See it whole', 'Verla entera')" @click="reset">{{ Math.round(view.k * 100) }} %</button>
          <button type="button" class="far" :disabled="view.k >= 8" :aria-label="t('Zoom in', 'Acercar')" @click="zoomTo(view.k * 1.5)"><Icon name="plus" :size="19" /></button>
          <i class="far" />
        </template>
        <button v-if="favorite" type="button" :class="{ faved: favorite(entry) }" :aria-pressed="favorite(entry)" :aria-label="t('Favourite', 'Favorita')" @click="emit('favorite', entry)"><Icon name="heart" :size="20" /></button>
        <button v-if="savable" type="button" :aria-label="t('Save to Photos', 'Guardar en Fotos')" @click="emit('save', entry)"><Icon name="photo" :size="20" /></button>
        <button type="button" :aria-label="t('Download', 'Descargar')" :title="t('Download', 'Descargar')" @click="emit('download', entry)"><Icon name="download" :size="20" /></button>
        <button v-if="deletable" type="button" :aria-label="t('Delete', 'Eliminar')" :title="t('Delete', 'Eliminar')" @click="emit('delete', entry)"><Icon name="trash" :size="20" /></button>
      </div>

      <template v-if="view.k === 1">
        <button v-if="index > 0" type="button" class="pill one arrow left" :aria-label="t('Previous', 'Anterior')" @click="go(-1)"><Icon name="chevron-left" :size="22" /></button>
        <button v-if="index < items.length - 1" type="button" class="pill one arrow right" :aria-label="t('Next', 'Siguiente')" @click="go(1)"><Icon name="chevron-right" :size="22" /></button>
      </template>
    </div>
  </Teleport>
</template>

<style scoped>
/* Always dark, whatever the theme: a photo is seen better with nothing bright around it. */
.look { position: fixed; inset: 0; z-index: 150; color-scheme: dark; color: #f2f2f5; background: #0e0e10; animation: in 0.2s var(--ease); }
:root.see-through .look { background: rgba(12, 12, 15, 0.9); -webkit-backdrop-filter: blur(30px); backdrop-filter: blur(30px); }
@keyframes in { from { opacity: 0; } }
.stage { position: absolute; inset: 76px 16px 16px; display: grid; place-items: center; touch-action: none; }
.stage.near { cursor: grab; }
.stage.near.moving { cursor: grabbing; }
.stage > * { grid-area: 1 / 1; }
img { max-width: none; opacity: 0; border-radius: 10px; user-select: none; -webkit-user-drag: none; transition: transform 0.22s var(--ease), opacity 0.2s; }
img.in { opacity: 1; }
.near img { border-radius: 0; }
.moving img { transition: opacity 0.2s; }
video { max-width: 100%; max-height: 100%; min-width: 0; min-height: 0; border-radius: 10px; outline: none; }

.pill { display: flex; align-items: center; gap: 2px; height: 48px; padding: 5px; border-radius: 999px; background: rgba(44, 44, 49, 0.88); -webkit-backdrop-filter: blur(24px); backdrop-filter: blur(24px); box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.09); }
.pill.one { width: 48px; flex-shrink: 0; justify-content: center; }
.pill.one:hover { background: rgba(68, 68, 75, 0.92); }
header { position: absolute; top: 14px; left: 16px; max-width: calc(100% - 420px); display: flex; align-items: center; gap: 14px; pointer-events: none; }
header button { pointer-events: auto; }
.title { min-width: 0; display: flex; flex-direction: column; line-height: 1.3; text-shadow: 0 1px 8px rgba(0, 0, 0, 0.6); }
.title b { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.title small { font-size: 14px; color: #b4b4bc; }
.tools { position: absolute; top: 14px; right: 16px; }
.tools button { display: grid; place-items: center; width: 42px; height: 38px; border-radius: 999px; }
.tools button:hover:not(:disabled) { background: rgba(255, 255, 255, 0.11); }
.tools button:disabled { opacity: 0.35; }
.tools .much { width: 64px; font-size: 14px; font-weight: 500; }
.tools i { width: 1px; height: 20px; margin: 0 5px; background: rgba(255, 255, 255, 0.14); }
.faved { color: #f0707a; }
.faved :deep(path) { fill: currentColor; }
.arrow { position: absolute; top: calc(50% + 30px); margin-top: -24px; }
.arrow.left { left: 16px; }
.arrow.right { right: 16px; }

@media (max-width: 767px) {
  .stage { inset: calc(72px + env(safe-area-inset-top)) 0 calc(84px + env(safe-area-inset-bottom)); }
  img, video { border-radius: 0; }
  header { top: calc(12px + env(safe-area-inset-top)); left: 12px; max-width: calc(100% - 24px); }
  .tools { top: auto; right: auto; left: 50%; bottom: calc(18px + env(safe-area-inset-bottom)); transform: translateX(-50%); }
  .tools button { width: 56px; }
  .tools .far { display: none; }
  .arrow { display: none; }
}
</style>
