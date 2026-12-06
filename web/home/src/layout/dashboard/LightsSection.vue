<script setup>
import { computed, ref } from 'vue'
import { Lightbulb, Lock, MoreHorizontal, Power, Settings } from 'lucide-vue-next'

import Sheet from '@ui/Sheet.vue'
import LightControl from './LightControl.vue'
import { useBlueprint } from '@/config/blueprint'
import { useDevices } from '@/config/devices'
import { api } from '@/config/api'
import { groupLightsByRoom } from '@/config/rooms'
import { navigateToDevice } from '@/config/sections'
import { session } from '@/config/user'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

const store = useDevices()
const map   = useBlueprint()
const isAdmin = computed(() => session.user?.is_admin === true)

const selectedId = ref(null)
const turningOffAll = ref(false)

const lights = computed(() => Object.entries(store.lights).map(([id, d]) => ({ id, ...d })))
const roomGroups = computed(() => groupLightsByRoom(lights.value, map.storage))

const onLights = computed(() => lights.value.filter(l => l.connection?.online && l.state?.on))
const turnableOnLights = computed(() => onLights.value.filter(l => isAdmin.value || !l.locked))
const offlineCount = computed(() => lights.value.filter(l => !l.connection?.online).length)

const summaryText = computed(() => {
    if (!lights.value.length) return t('No light switches configured yet.', 'Aún no hay luces configuradas.')
    const n = onLights.value.length
    const base = n === 0
        ? t('All lights are off', 'Todas las luces apagadas')
        : n === 1
            ? t('1 light is on', '1 luz encendida')
            : t(`${n} lights are on`, `${n} luces encendidas`)
    if (offlineCount.value > 0) {
        return `${base} · ${offlineCount.value} ${t('offline', 'sin conexión')}`
    }
    return `${base} · ${lights.value.length} ${lights.value.length === 1 ? t('light', 'luz') : t('lights', 'luces')}`
})

const sheetOpen = computed({
    get: () => !!selectedId.value && !!store.storage.lights?.[selectedId.value],
    set: v => { if (!v) selectedId.value = null },
})

const selectedLight = computed(() => (selectedId.value ? store.storage.lights?.[selectedId.value] : null))

async function toggleLight(light) {
    if (light.locked && !isAdmin.value) {
        toast(t('This light is locked', 'Esta luz está bloqueada'), 'warning')
        return
    }
    if (!light.connection?.online) {
        toast(t('This light is offline', 'Esta luz está sin conexión'), 'warning')
        return
    }
    try {
        await api.sendCommand(light.id, 'toggle')
    } catch (e) {
        const detail = e.response?.data?.detail
        toast(detail ?? t('Couldn’t switch the light', 'No se pudo conmutar la luz'), 'warning')
    }
}

async function turnOffLights(list) {
    const targets = list.filter(l => l.connection?.online && l.state?.on && (isAdmin.value || !l.locked))
    if (!targets.length || turningOffAll.value) return
    turningOffAll.value = true
    try {
        await Promise.allSettled(targets.map(l => api.sendCommand(l.id, 'off')))
    } finally {
        turningOffAll.value = false
    }
}

function openSwitchSettings() {
    const l = selectedLight.value
    const targetId = l?.master?.switch_id ?? selectedId.value
    selectedId.value = null
    if (targetId) navigateToDevice(targetId)
}

function switchMeta(light) {
    const count = (light.master ? 1 : 0) + (light.satellites?.length ?? 0)
    if (count > 1) return t(`${count} switches`, `${count} interruptores`)
    return light.master?.switch_id ?? light.id
}
</script>

<template>
    <div class="view">
        <div class="page lights-page">
            <header class="hero">
                <div class="hero-bg" :class="{ lit: onLights.length > 0 }" aria-hidden="true">
                    <i class="b1" /><i class="b2" />
                </div>
                <div class="hero-row">
                    <div>
                        <h1 class="large-title">{{ t('Lights', 'Luces') }}</h1>
                        <p class="hero-sub">
                            <i class="status-dot" :class="{ lit: onLights.length > 0 }" />
                            <span>{{ summaryText }}</span>
                        </p>
                    </div>
                    <button
                        v-if="turnableOnLights.length"
                        type="button"
                        class="btn-pill glass"
                        :disabled="turningOffAll"
                        @click="turnOffLights(turnableOnLights)"
                    >
                        <Power :size="15" :stroke-width="2.4" />
                        <span>{{ t('Turn all off', 'Apagar todas') }}</span>
                    </button>
                </div>
            </header>

            <div v-if="!lights.length" class="empty">
                <Lightbulb :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No lights', 'No hay luces') }}</h3>
                <p class="subheadline">{{ t('When you set up a light switch in Devices it will show up here.', 'Cuando configures un interruptor de luz en Dispositivos aparecerá aquí.') }}</p>
            </div>

            <div v-else class="rooms">
                <section v-for="group in roomGroups" :key="group.name" class="room">
                    <header class="room-head">
                        <div class="room-title-wrap">
                            <h2>{{ group.name }}</h2>
                            <span v-if="group.onCount" class="room-pill">
                                {{ group.onCount === 1 ? t('1 on', '1 encendida') : t(`${group.onCount} on`, `${group.onCount} encendidas`) }}
                            </span>
                        </div>
                        <button
                            v-if="group.lights.length > 1 && group.lights.some(l => l.connection?.online && l.state?.on && (isAdmin || !l.locked))"
                            type="button"
                            class="room-off"
                            @click="turnOffLights(group.lights)"
                        >
                            {{ t('Turn off', 'Apagar') }}
                        </button>
                    </header>

                    <div class="grid">
                        <div
                            v-for="l in group.lights"
                            :key="l.id"
                            class="tile"
                            :class="{ on: l.connection?.online && l.state?.on, offline: !l.connection?.online, locked: l.locked }"
                            @click="toggleLight(l)"
                            @contextmenu.prevent="selectedId = l.id"
                        >
                            <div class="tile-top">
                                <span class="tile-icon">
                                    <Lightbulb :size="22" :stroke-width="2" />
                                    <span v-if="l.locked" class="lock-pip"><Lock :size="10" :stroke-width="2.6" /></span>
                                </span>
                                <button
                                    type="button"
                                    class="more-btn"
                                    :aria-label="t('Light details', 'Detalles de la luz')"
                                    @click.stop="selectedId = l.id"
                                >
                                    <MoreHorizontal :size="16" :stroke-width="2.2" />
                                </button>
                            </div>

                            <div class="tile-bottom">
                                <span class="headline name">{{ l.name }}</span>
                                <span class="meta">
                                    <span class="state-word">
                                        {{ !l.connection?.online ? t('Offline', 'Sin conexión') : l.locked ? (l.state?.on ? t('On · Locked', 'Encendida · Bloqueada') : t('Off · Locked', 'Apagada · Bloqueada')) : l.state?.on ? t('On', 'Encendida') : t('Off', 'Apagada') }}
                                    </span>
                                    <span class="sep">·</span>
                                    <span>{{ switchMeta(l) }}</span>
                                </span>
                            </div>
                        </div>
                    </div>
                </section>
            </div>
        </div>

        <Sheet v-model:open="sheetOpen" :title="selectedLight?.name || ''">
            <template #trailing>
                <button class="icon-btn" type="button" :aria-label="t('Switch settings', 'Ajustes del interruptor')" @click="openSwitchSettings">
                    <Settings :size="20" :stroke-width="2" />
                </button>
            </template>
            <LightControl v-if="selectedId" :id="selectedId" @close="selectedId = null" />
        </Sheet>
    </div>
</template>

<style scoped>
.view .lights-page { max-width: 1180px; }

.hero {
    position: relative;
    padding: 6px 4px 24px;
}
.hero-bg {
    position: absolute;
    inset: -34px -24px -10px;
    z-index: 0;
    overflow: hidden;
    pointer-events: none;
}
.hero-bg i {
    position: absolute;
    border-radius: 50%;
    filter: blur(56px);
    transition: opacity 0.6s var(--ease), background 0.6s;
}
.hero-bg .b1 {
    width: 340px;
    height: 180px;
    left: -20px;
    top: -40px;
    background: var(--orange);
    opacity: 0.08;
}
.hero-bg .b2 {
    width: 260px;
    height: 160px;
    left: 220px;
    top: -30px;
    background: var(--yellow);
    opacity: 0.04;
}
.hero-bg.lit .b1 { opacity: 0.22; }
.hero-bg.lit .b2 { opacity: 0.18; }

.hero-row {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
}
.hero-sub {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 6px;
    font-size: 15px;
    color: var(--label-2);
}
.status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--label-3);
    transition: background 0.3s, box-shadow 0.3s;
}
.status-dot.lit {
    background: var(--yellow);
    box-shadow: 0 0 10px var(--yellow);
}

.btn-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    height: 38px;
    padding: 0 16px;
    border-radius: 999px;
    font-size: 14px;
    font-weight: 600;
    color: var(--label);
    transition: transform 0.2s var(--spring), opacity 0.2s;
}
.btn-pill:active:not(:disabled) { transform: scale(0.95); }
.btn-pill:disabled { opacity: 0.45; }

.rooms { display: flex; flex-direction: column; gap: 26px; }
.room-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 0 4px 10px;
}
.room-title-wrap { display: flex; align-items: center; gap: 10px; }
.room-head h2 {
    font-family: var(--font-display);
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -0.3px;
}
.room-pill {
    padding: 2px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    color: #b86b00;
    background: color-mix(in srgb, var(--yellow) 24%, transparent);
}
@media (prefers-color-scheme: dark) {
    .room-pill { color: var(--yellow); background: color-mix(in srgb, var(--yellow) 18%, transparent); }
}
.room-off {
    font-size: 14px;
    font-weight: 600;
    color: var(--accent);
    padding: 4px 8px;
    border-radius: 8px;
}
.room-off:hover { background: var(--fill-4); }

.grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr));
    gap: 14px;
}
.tile {
    min-width: 0;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 24px;
    padding: 16px 18px 18px;
    border-radius: 24px;
    background: var(--cell);
    box-shadow: 0 0 0 0.5px var(--separator);
    cursor: pointer;
    user-select: none;
    transition: transform 0.25s var(--spring), opacity 0.3s, background 0.3s, box-shadow 0.3s;
}
@media (hover: hover) {
    .tile:hover { transform: translateY(-2px); }
}
.tile:active { transform: scale(0.97); }
.tile.offline { opacity: 0.56; }
.tile.on {
    background: linear-gradient(145deg, color-mix(in srgb, var(--yellow) 22%, var(--cell)), color-mix(in srgb, var(--orange) 10%, var(--cell)));
    box-shadow: 0 0 0 0.5px color-mix(in srgb, var(--yellow) 50%, var(--separator)), 0 10px 26px color-mix(in srgb, var(--yellow) 16%, transparent);
}

.tile-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.tile-icon {
    position: relative;
    width: 44px;
    height: 44px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--label-2);
    background: var(--fill-3);
    transition: color 0.3s, background 0.3s, box-shadow 0.3s;
}
.tile.on .tile-icon {
    color: #3a2300;
    background: linear-gradient(180deg, #ffe066, #ffb800);
    box-shadow: 0 4px 16px color-mix(in srgb, var(--yellow) 52%, transparent);
}
.lock-pip {
    position: absolute;
    right: -2px;
    bottom: -2px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    background: var(--orange);
    color: #fff;
    box-shadow: 0 0 0 2px var(--cell);
}

.more-btn {
    width: 30px;
    height: 30px;
    display: grid;
    place-items: center;
    border-radius: 50%;
    color: var(--label-2);
    background: color-mix(in srgb, var(--fill-3) 85%, transparent);
    transition: background 0.15s, color 0.15s;
}
.more-btn:hover { background: var(--fill-2); color: var(--label); }

.tile-bottom { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.name { min-width: 0; overflow-wrap: anywhere; line-height: 22px; }
.meta {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 13px;
    color: var(--label-2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.tile.on .state-word { font-weight: 600; color: #b86b00; }
@media (prefers-color-scheme: dark) {
    .tile.on .state-word { color: var(--yellow); }
}
.sep { color: var(--label-3); }

@media (max-width: 480px) {
    .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .tile { padding: 14px; gap: 16px; border-radius: 22px; }
}
</style>
