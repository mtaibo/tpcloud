<script setup>
import { computed } from 'vue'
import { Lightbulb, Lock, Settings } from 'lucide-vue-next'

import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { navigateToDevice } from '@/config/sections'
import { session } from '@/config/user'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

const store   = useDevices()
const isAdmin = computed(() => session.user?.is_admin === true)
const lights  = computed(() => Object.entries(store.lights).map(([id, d]) => ({ id, ...d })))

async function toggleLight(light) {
    if (light.locked) {
        toast(t('This light is locked', 'Esta luz está bloqueada'), 'warning')
        return
    }
    try {
        await api.sendCommand(light.id, 'toggle')
    } catch (e) {
        const detail = e.response?.data?.detail
        toast(detail ?? t('Couldn’t switch the light', 'No se pudo conmutar la luz'), 'warning')
    }
}

async function toggleLock(light) {
    const next = !light.locked
    try {
        await api.setLocked(light.id, next)
        store.storage.lights[light.id].locked = next
        toast(next ? t('Locked', 'Bloqueada') : t('Unlocked', 'Desbloqueada'))
    } catch (e) {
        toast(e.response?.data?.detail ?? t('Couldn’t change the lock', 'No se pudo cambiar el bloqueo'), 'warning')
    }
}

function openSettings(light) {
    const targetId = light.master?.switch_id ?? light.id
    navigateToDevice(targetId)
}

function switchCountLabel(light) {
    const count = (light.master ? 1 : 0) + (light.satellites?.length ?? 0)
    if (count <= 1) return light.master?.switch_id ?? light.id
    return t(`${count} switches`, `${count} interruptores`)
}
</script>

<template>
    <div class="view">
        <div class="page lights-page">
            <header class="page-header">
                <h1 class="large-title">{{ t('Lights', 'Luces') }}</h1>
            </header>

            <div v-if="!lights.length" class="empty">
                <Lightbulb :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No lights', 'No hay luces') }}</h3>
                <p class="subheadline">{{ t('When you set up a light switch in Devices it will show up here.', 'Cuando configures un interruptor de luz en Dispositivos aparecerá aquí.') }}</p>
            </div>

            <div v-else class="grid">
                <div
                    v-for="l in lights"
                    :key="l.id"
                    class="tile"
                    :class="{ on: l.state?.on, offline: !l.connection?.online, locked: l.locked }"
                    @click="toggleLight(l)"
                >
                    <div class="tile-top">
                        <span class="tile-icon">
                            <Lightbulb :size="22" :stroke-width="2" />
                        </span>
                        <div class="tile-actions" @click.stop>
                            <button
                                v-if="isAdmin"
                                class="mini-btn"
                                :class="{ active: l.locked }"
                                type="button"
                                :aria-label="l.locked ? t('Unlock', 'Desbloquear') : t('Lock', 'Bloquear')"
                                @click="toggleLock(l)"
                            >
                                <Lock :size="15" :stroke-width="2.2" />
                            </button>
                            <button
                                class="mini-btn"
                                type="button"
                                :aria-label="t('Switch settings', 'Ajustes del interruptor')"
                                @click="openSettings(l)"
                            >
                                <Settings :size="15" :stroke-width="2.2" />
                            </button>
                        </div>
                    </div>

                    <div class="tile-bottom">
                        <div class="name-row">
                            <span class="headline name">{{ l.name }}</span>
                        </div>
                        <span class="meta">
                            {{ !l.connection?.online ? t('Offline', 'Sin conexión') : l.state?.on ? t('On', 'Encendida') : t('Off', 'Apagada') }}
                            · {{ switchCountLabel(l) }}
                        </span>
                    </div>
                </div>
            </div>
        </div>
    </div>
</template>

<style scoped>
.view .lights-page { max-width: 1180px; }
.grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 220px), 1fr));
    gap: 14px;
}
.tile {
    min-width: 0;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 20px;
    padding: 16px;
    border-radius: var(--radius-card);
    background: var(--cell);
    cursor: pointer;
    user-select: none;
    transition: transform 0.2s var(--spring), opacity 0.3s, background 0.25s;
}
.tile:active { transform: scale(0.97); }
.tile.offline { opacity: 0.55; }
.tile.on { background: color-mix(in srgb, var(--yellow) 16%, var(--cell)); }

.tile-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.tile-icon {
    width: 44px;
    height: 44px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--label-2);
    background: var(--fill-3);
    transition: color 0.25s, background 0.25s;
}
.tile.on .tile-icon { color: #1c1c1e; background: var(--yellow); }

.tile-actions { display: flex; gap: 6px; }
.mini-btn {
    width: 32px;
    height: 32px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--label-2);
    background: var(--fill-3);
    transition: background 0.2s, color 0.2s;
}
.mini-btn:hover { background: var(--fill-2); color: var(--label); }
.mini-btn.active { background: var(--orange); color: #fff; }

.tile-bottom { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.name-row { display: flex; align-items: center; gap: 6px; min-width: 0; }
.name { min-width: 0; overflow-wrap: anywhere; line-height: 22px; }
.meta { font-size: 13px; color: var(--label-2); }

@media (max-width: 480px) {
    .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .tile { padding: 14px; gap: 14px; }
}
</style>
