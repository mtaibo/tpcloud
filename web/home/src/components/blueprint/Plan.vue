<script setup>
import { computed } from 'vue'
import { useBlueprint } from '@/config/blueprint'
import { translateRoomName } from '@/config/rooms'
import HouseLayer  from './Map.vue'
import LightsLayer from './Lights.vue'
import BlindsLayer from './Blinds.vue'

// The house drawn from /config/map with its devices on top. Used to control them (the Plan
// screen: tap a blind or light) and to say which one a new switch is (placing it).
defineProps({
    mode:            { type: String, default: 'control' },
    picked:          { type: String, default: null },
    pickedSecondary: { type: String, default: null },
    lightsOnly:      { type: Boolean, default: false },
})
const emit = defineEmits(['select', 'select-light', 'pick'])

const map = useBlueprint()

const size = computed(() => {
    const [, , w, h] = (map.storage.viewBox ?? '0 0 1 1').split(' ').map(Number)
    return { w, h }
})

const pos = l => ({ left: `${(l.x / size.value.w) * 100}%`, top: `${(l.y / size.value.h) * 100}%` })
</script>

<template>
    <div v-if="map.storage.viewBox" class="plan" :style="{ '--ratio': size.w / size.h }">
        <svg :viewBox="map.storage.viewBox" xmlns="http://www.w3.org/2000/svg">
            <HouseLayer />
            <LightsLayer
                :mode="mode"
                :picked="picked"
                :picked-secondary="pickedSecondary"
                @pick="emit('pick', $event)"
                @select-light="emit('select-light', $event)"
            />
            <BlindsLayer v-if="!lightsOnly" :mode="mode" :picked="picked" @select="emit('select', $event)" @pick="emit('pick', $event)" />
        </svg>
        <div class="labels">
            <span v-for="(l, i) in map.storage.labels" :key="i" class="label" :style="pos(l)">{{ translateRoomName(l.text) }}</span>
        </div>
    </div>
</template>

<style scoped>
.plan {
    position: relative;
    width: 100%;
    aspect-ratio: var(--ratio);
    container-type: inline-size;
    --plan-bg: light-dark(#fff, #222225);
    --plan-blind: var(--label);
    --plan-track: color-mix(in srgb, var(--label) 16%, var(--plan-bg));
    --plan-wall: color-mix(in srgb, var(--label) 30%, transparent);
}
svg { position: absolute; inset: 0; width: 100%; height: 100%; display: block; overflow: visible; }
.labels { position: absolute; inset: 0; pointer-events: none; }
.label {
    position: absolute;
    transform: translate(-50%, -50%);
    white-space: nowrap;
    font-size: clamp(12px, 2.4cqw, 16px);
    font-weight: 500;
    color: var(--label-2);
}
:global(:root.see-through .plan) { --plan-bg: #3a3a3f; }
</style>
