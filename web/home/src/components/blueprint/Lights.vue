<script setup>
import { computed } from 'vue'
import { useDevices } from '@/config/devices'
import { api } from '@/config/api'

// Lights on the plan: in control mode a tap toggles the light (right-click opens its detail sheet),
// lit with a warm yellow glow while on. In config mode, shows primary (1) and secondary (2) picks.
const props = defineProps({
    mode:            { type: String, default: 'control' },
    picked:          { type: String, default: null },
    pickedSecondary: { type: String, default: null },
})
const emit = defineEmits(['pick', 'select-light'])

const store = useDevices()
const lights = computed(() => (props.mode === 'config' ? (store.storage.lights ?? {}) : store.lights))

const onClick = id => {
    if (props.mode === 'config') return emit('pick', id)
    api.sendCommand(id, 'toggle')
}

const onContext = id => {
    if (props.mode === 'control') emit('select-light', id)
}

function badgeNum(id) {
    if (props.mode !== 'config') return ''
    if (props.picked === id && props.pickedSecondary === id) return '1·2'
    if (props.picked === id) return props.pickedSecondary ? '1' : '✓'
    if (props.pickedSecondary === id) return '2'
    return ''
}
</script>

<template>
    <g
        v-for="(light, id) in lights"
        :key="id"
        :transform="`translate(${light.map.x}, ${light.map.y})`"
        class="light"
        :class="{
            on: mode === 'control' && light.connection?.online && light.state?.on,
            offline: mode === 'control' && !light.connection?.online,
            locked: mode === 'control' && light.locked,
            config: mode === 'config',
            picked: mode === 'config' && (picked === id || pickedSecondary === id),
            secondary: mode === 'config' && pickedSecondary === id && picked !== id,
        }"
        @click="onClick(id)"
        @contextmenu.prevent="onContext(id)"
    >
        <circle r="16" fill="transparent" />
        <circle v-if="mode === 'control' && light.connection?.online && light.state?.on" r="16" class="halo" />
        <circle r="10" class="ring" />
        <circle v-if="!badgeNum(id)" r="3.2" class="dot" />
        <text v-else y="3.8" text-anchor="middle" class="pick-num">{{ badgeNum(id) }}</text>
        <circle v-if="mode === 'control' && light.locked" cx="7.5" cy="-7.5" r="3.2" class="lock-dot" />
    </g>
</template>

<style scoped>
.light { cursor: pointer; }
.offline { opacity: 0.45; }
.halo { fill: color-mix(in srgb, var(--yellow) 22%, transparent); pointer-events: none; }
.ring { fill: var(--plan-track); stroke: var(--plan-wall); stroke-width: 1.5; transition: fill 0.3s, stroke 0.3s; }
.dot { fill: var(--label-3); transition: fill 0.3s; }
.on .ring { fill: color-mix(in srgb, var(--yellow) 32%, var(--plan-bg)); stroke: var(--yellow); stroke-width: 1.8; }
.on .dot, .config .dot { fill: var(--yellow); }
.config .ring { stroke: var(--accent); }
.picked .ring { fill: var(--accent); stroke: var(--accent); }
.secondary .ring { fill: var(--blue); stroke: var(--blue); }
.pick-num { fill: var(--on-accent); font-size: 9px; font-weight: 800; pointer-events: none; }
.lock-dot { fill: var(--orange); stroke: var(--plan-bg); stroke-width: 1.2; }
</style>
