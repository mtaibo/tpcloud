<script setup>
import { computed } from 'vue'
import { Blinds, ChevronDown, ChevronUp, Lock, LockOpen, Pause } from 'lucide-vue-next'

import BlindWindow from '@ui/BlindWindow.vue'

import { useDevices } from '@/config/devices'
import { positions, handlePositions } from '@/config/useBlindAnimations'
import { dragMove, dragStart, moveBlind, setBlind, stopBlind, toggleLock, blindStatus } from '@/config/blindControl'
import { session } from '@/config/user'
import { t } from '@ui/i18n.js'

// Every blind as the window it covers: drag it, or up / stop / down under it.
const store = useDevices()
const isAdmin = computed(() => session.user?.is_admin === true)
const blinds = computed(() => Object.entries(store.blinds).map(([id, d]) => ({ id, ...d })))

const pos = id => Math.round(positions[id] ?? store.blinds[id]?.state?.position ?? 0)
const isDisabled = b => !b.connection?.online || (!!b.locked && !isAdmin.value)

const movable = computed(() => blinds.value.filter(b => b.connection?.online && !b.locked))
const all = dir => movable.value.forEach(b => moveBlind(b.id, dir))
</script>

<template>
    <div class="view">
        <div class="page blinds-page">
            <header class="page-header">
                <h1>{{ t('Blinds', 'Persianas') }}</h1>
                <template v-if="movable.length > 1">
                    <button type="button" class="btn btn-bordered" @click="all('up')">{{ t('Raise all', 'Subir todas') }}</button>
                    <button type="button" class="btn btn-bordered" @click="all('down')">{{ t('Lower all', 'Bajar todas') }}</button>
                </template>
            </header>

            <div v-if="!blinds.length" class="empty">
                <Blinds :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No blinds', 'No hay persianas') }}</h3>
                <p class="subheadline">{{ t('When you set one up in Devices it will show up here.', 'Cuando configures una en Dispositivos aparecerá aquí.') }}</p>
            </div>

            <div v-else class="grid">
                <div v-for="b in blinds" :key="b.id" class="blind" :class="{ offline: !b.connection?.online }">
                    <BlindWindow
                        :position="positions[b.id] ?? 0"
                        :target="handlePositions[b.id] ?? null"
                        :label="b.name"
                        :disabled="isDisabled(b)"
                        @drag-start="dragStart(b.id, $event)"
                        @drag-move="dragMove(b.id, $event)"
                        @drag-end="setBlind(b.id, $event)"
                    />
                    <div class="under">
                        <div><b>{{ b.name }}</b><small>{{ blindStatus(b, pos(b.id)) }}</small></div>
                        <button v-if="isAdmin" type="button" :class="{ on: b.locked }" :aria-pressed="!!b.locked" :aria-label="t(`Lock ${b.name}`, `Bloquear ${b.name}`)" :title="b.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')" @click="toggleLock(b.id)"><Lock v-if="b.locked" :size="18" /><LockOpen v-else :size="18" /></button>
                        <Lock v-else-if="b.locked" :size="18" class="locked" />
                    </div>
                    <div class="buttons">
                        <button type="button" :aria-label="t('Raise', 'Subir')" :title="t('Raise', 'Subir')" :disabled="isDisabled(b)" @click="moveBlind(b.id, 'up')"><ChevronUp :size="20" /></button>
                        <button type="button" :aria-label="t('Stop', 'Parar')" :title="t('Stop', 'Parar')" :disabled="isDisabled(b)" @click="stopBlind(b.id)"><Pause :size="16" fill="currentColor" /></button>
                        <button type="button" :aria-label="t('Lower', 'Bajar')" :title="t('Lower', 'Bajar')" :disabled="isDisabled(b)" @click="moveBlind(b.id, 'down')"><ChevronDown :size="20" /></button>
                    </div>
                </div>
            </div>
        </div>
    </div>
</template>

<style scoped>
.page-header .btn { min-height: 42px; padding: 0 18px; font-size: 15px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 210px), 1fr)); gap: 28px 20px; }
.blind { min-width: 0; }
.blind.offline { opacity: 0.55; }
.under { display: flex; align-items: center; gap: 6px; margin-top: 10px; }
.under > div { flex: 1; min-width: 0; }
.under b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.under small { display: block; font-size: 14px; color: var(--label-2); }
.under button { width: 38px; height: 38px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.under button:hover { background: var(--fill-3); color: var(--label); }
.under .on { color: var(--accent); }
.locked { color: var(--label-3); }
.buttons { display: flex; gap: 2px; margin-top: 10px; padding: 3px; border-radius: 999px; background: var(--fill-3); }
.buttons button { flex: 1; height: 38px; display: grid; place-items: center; border-radius: 999px; }
.buttons button:hover:not(:disabled) { background: var(--fill-2); }
.buttons button:disabled { opacity: 0.35; cursor: default; }
@media (max-width: 480px) { .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 24px 14px; } .grid :deep(.window) { height: 160px; } }
</style>
