<script setup>
import { computed } from 'vue'
import { ChevronDown, ChevronUp, Lock, LockOpen, Pause } from 'lucide-vue-next'

import BlindWindow from '@ui/BlindWindow.vue'

import { useDevices } from '@/config/devices'
import { positions, handlePositions, getAnim } from '@/config/useBlindAnimations'
import { dragMove, dragStart, moveBlind, setBlind, stopBlind, toggleLock, blindStatus } from '@/config/blindControl'
import { t } from '@ui/i18n.js'
import { session } from '@/config/user'

// What's inside a blind's sheet: its window, to drag, and up / stop / down beside it. Its settings
// are the gear in the sheet's bar.
const props = defineProps({ id: { type: String, required: true } })

const store = useDevices()
const device = computed(() => store.blinds[props.id])
getAnim(props.id, device.value?.state?.position ?? 0)

const fill = computed(() => positions[props.id] ?? 0)
const target = computed(() => handlePositions[props.id] ?? 0)
const isAdmin = computed(() => session.user?.is_admin === true)
const disabled = computed(() => !device.value?.connection?.online || (!!device.value?.locked && !isAdmin.value))
</script>

<template>
    <div v-if="device" class="blind-control">
        <BlindWindow
            :position="fill"
            :target="target"
            :label="device.name"
            :disabled="disabled"
            @drag-start="dragStart(id, $event)"
            @drag-move="dragMove(id, $event)"
            @drag-end="setBlind(id, $event)"
        />
        <p>{{ blindStatus(device, fill) }}<template v-if="device.locked">, {{ t('locked', 'bloqueada') }}</template></p>
        <div class="buttons">
            <button type="button" :aria-label="t('Raise', 'Subir')" :disabled="disabled" @click="moveBlind(id, 'up')"><ChevronUp :size="24" /></button>
            <button type="button" :aria-label="t('Stop', 'Parar')" :disabled="disabled" @click="stopBlind(id)"><Pause :size="20" fill="currentColor" /></button>
            <button type="button" :aria-label="t('Lower', 'Bajar')" :disabled="disabled" @click="moveBlind(id, 'down')"><ChevronDown :size="24" /></button>
            <button v-if="isAdmin" type="button" :class="{ on: device.locked }" :aria-label="t('Lock', 'Bloquear')" :title="device.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')" :aria-pressed="!!device.locked" @click="toggleLock(id)"><Lock v-if="device.locked" :size="20" /><LockOpen v-else :size="20" /></button>
        </div>
    </div>
</template>

<style>
@media (min-width: 700px) { .sheet:has(.blind-control) { max-width: 360px; } }
</style>

<style scoped>
.blind-control :deep(.window) { height: 260px; }
p { margin: 12px 0; text-align: center; color: var(--label-2); }
.buttons { display: flex; gap: 8px; }
.buttons button { flex: 1; height: 52px; display: grid; place-items: center; border-radius: 999px; background: var(--fill-3); }
.buttons button:hover:not(:disabled) { background: var(--fill-2); }
.buttons button:disabled { opacity: 0.35; }
.buttons .on { background: var(--accent); color: var(--on-accent); }
</style>
