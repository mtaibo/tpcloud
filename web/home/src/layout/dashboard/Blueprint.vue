<script setup>
import { computed, ref } from 'vue'
import { Map, Settings } from 'lucide-vue-next'

import Icon from '@ui/Icon.vue'
import Sheet from '@ui/Sheet.vue'
import { useZoom } from '@ui/zoom.js'
import Plan from '@/components/blueprint/Plan.vue'
import BlindsControl from './BlindsControl.vue'
import LightControl from './LightControl.vue'

import { useDevices } from '@/config/devices'
import { useBlueprint } from '@/config/blueprint'
import { navigateToDevice } from '@/config/sections'
import { runScene, runningScene, sceneIcon } from '@/config/scenes'
import { t } from '@ui/i18n.js'

// The house from above: tap a blind for its sheet, tap a light to toggle it (right-click for its
// sheet). The scenes are beside the title, one tap each.
const store = useDevices()
const map = useBlueprint()

// As close as needed: pinch it, or the two buttons. A tap is for the blinds and the lights.
const frame = ref(null)
const size = () => { const p = frame.value?.querySelector('.plan'); return { w: p?.offsetWidth || 0, h: p?.offsetHeight || 0 } }
const { view, zoomTo, reset } = useZoom(frame, { size, max: 5, double: false, wheel: false })

const selectedBlindId = ref(null)
const selectedLightId = ref(null)

function blindSettings() {
    const id = selectedBlindId.value
    selectedBlindId.value = null
    navigateToDevice(id)
}
function lightSettings() {
    const l = store.storage.lights?.[selectedLightId.value]
    const targetId = l?.master?.switch_id ?? selectedLightId.value
    selectedLightId.value = null
    if (targetId) navigateToDevice(targetId)
}

const blindOpen = computed({
    get: () => !!selectedBlindId.value && !!store.blinds[selectedBlindId.value],
    set: v => { if (!v) selectedBlindId.value = null },
})
const lightOpen = computed({
    get: () => !!selectedLightId.value && !!store.storage.lights?.[selectedLightId.value],
    set: v => { if (!v) selectedLightId.value = null },
})
</script>

<template>
    <div class="view">
        <div class="page plan-page">
            <header class="page-header">
                <h1>{{ t('The house', 'La casa') }}</h1>
                <div v-if="store.scenes.length" class="scenes">
                    <button v-for="sc in store.scenes" :key="sc.id" type="button" class="btn btn-bordered" :disabled="runningScene === sc.id" @click="runScene(sc)">
                        <component :is="sceneIcon(sc.icon)" :size="18" :stroke-width="1.9" />{{ sc.name }}
                    </button>
                </div>
            </header>

            <div v-show="map.storage.viewBox" ref="frame" class="plan-card" :class="{ near: view.k > 1, moving: view.moving }">
                <Plan :style="{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }" @select="selectedBlindId = $event" @select-light="selectedLightId = $event" />
            </div>
            <div v-if="map.storage.viewBox" class="closer">
                <button v-if="view.k > 1" type="button" class="whole" @click="reset">{{ t('See it whole', 'Verla entera') }}</button>
                <button type="button" :disabled="view.k <= 1" :aria-label="t('Zoom out', 'Alejar')" @click="zoomTo(view.k / 1.5)"><Icon name="minus" :size="19" /></button>
                <button type="button" :disabled="view.k >= 5" :aria-label="t('Zoom in', 'Acercar')" @click="zoomTo(view.k * 1.5)"><Icon name="plus" :size="19" /></button>
            </div>
            <div v-else class="empty">
                <Map :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No map', 'Sin plano') }}</h3>
                <p class="subheadline">{{ t('The API doesn’t have the house’s map yet.', 'La API todavía no tiene el plano de la casa.') }}</p>
            </div>
        </div>

        <Sheet v-model:open="blindOpen" :title="selectedBlindId ? store.blinds[selectedBlindId]?.name : ''">
            <template #trailing>
                <button class="icon-btn" type="button" :aria-label="t('Device settings', 'Ajustes del dispositivo')" @click="blindSettings">
                    <Settings :size="20" :stroke-width="2" />
                </button>
            </template>
            <BlindsControl v-if="selectedBlindId" :id="selectedBlindId" />
        </Sheet>

        <Sheet v-model:open="lightOpen" :title="selectedLightId ? store.storage.lights[selectedLightId]?.name : ''">
            <template #trailing>
                <button class="icon-btn" type="button" :aria-label="t('Switch settings', 'Ajustes del interruptor')" @click="lightSettings">
                    <Settings :size="20" :stroke-width="2" />
                </button>
            </template>
            <LightControl v-if="selectedLightId" :id="selectedLightId" @close="selectedLightId = null" />
        </Sheet>
    </div>
</template>

<style scoped>
.scenes { display: flex; gap: 8px; overflow-x: auto; }
.scenes .btn { flex-shrink: 0; min-height: 42px; gap: 9px; padding: 0 18px; font-size: 15px; }
/* The plan takes the rest of the panel under the title and sits in its middle. */
.plan-page { position: relative; min-height: 100%; display: flex; flex-direction: column; }
.plan-card { flex: 1; display: flex; align-items: center; justify-content: center; margin: 0 -28px -28px; padding: 0 28px 52px; overflow: hidden; touch-action: pan-y; }
.plan-card.near { touch-action: none; cursor: grab; }
.plan-card :deep(.plan) { transition: transform 0.22s var(--ease); }
.plan-card.moving :deep(.plan) { transition: none; }
.closer { position: absolute; right: 0; bottom: 0; display: flex; gap: 2px; padding: 5px; border-radius: 999px; background: var(--float); box-shadow: inset 0 0 0 1px var(--rim); }
.closer button { display: grid; place-items: center; min-width: 42px; height: 38px; border-radius: 999px; }
.closer button:hover:not(:disabled) { background: var(--fill-3); }
.closer button:disabled { opacity: 0.35; }
.closer .whole { padding: 0 14px; font-size: 15px; }
.plan-card :deep(.plan) { width: min(100%, calc((100dvh - 250px) * var(--ratio))); }
@media (max-width: 767px) { .scenes { flex-basis: 100%; } .plan-card :deep(.plan) { width: 100%; } }
</style>
