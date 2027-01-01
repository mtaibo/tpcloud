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
        return `${base}, ${offlineCount.value} ${t('offline', 'sin conexión')}`
    }
    return base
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

function says(l) {
    if (!l.connection?.online) return t('Offline', 'Sin conexión')
    const state = l.state?.on ? t('On', 'Encendida') : t('Off', 'Apagada')
    return l.locked ? t(`${state}, locked`, `${state}, bloqueada`) : state
}
</script>

<template>
    <div class="view">
        <div class="page lights-page">
            <header class="page-header">
                <h1>{{ t('Lights', 'Luces') }}</h1>
                <button v-if="turnableOnLights.length" type="button" class="btn btn-bordered" :disabled="turningOffAll" @click="turnOffLights(turnableOnLights)"><Power :size="17" />{{ t('Turn all off', 'Apagar todas') }}</button>
                <p>{{ summaryText }}</p>
            </header>

            <div v-if="!lights.length" class="empty">
                <Lightbulb :size="44" :stroke-width="1.5" class="empty-icon" />
                <h3>{{ t('No lights', 'No hay luces') }}</h3>
                <p class="subheadline">{{ t('When you set up a light switch in Devices it will show up here.', 'Cuando configures un interruptor de luz en Dispositivos aparecerá aquí.') }}</p>
            </div>

            <div v-else class="rooms">
                <section v-for="group in roomGroups" :key="group.name" class="room">
                    <h2>{{ group.name }}</h2>
                    <div class="grid">
                        <div
                            v-for="l in group.lights"
                            :key="l.id"
                            class="light"
                            :class="{ on: l.connection?.online && l.state?.on, offline: !l.connection?.online }"
                            @contextmenu.prevent="selectedId = l.id"
                        >
                            <button type="button" class="switch" :aria-pressed="!!l.state?.on" @click="toggleLight(l)">
                                <span class="bulb"><Lightbulb :size="21" :stroke-width="1.9" /></span>
                                <span class="text"><b>{{ l.name }}</b><small>{{ says(l) }}</small></span>
                            </button>
                            <Lock v-if="l.locked" :size="16" class="lock" />
                            <button type="button" class="more" :aria-label="t('Light details', 'Detalles de la luz')" @click="selectedId = l.id"><MoreHorizontal :size="18" /></button>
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
.page-header .btn { min-height: 42px; gap: 9px; padding: 0 18px; font-size: 15px; }
.rooms { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 30px 28px; align-items: start; }
h2 { margin-bottom: 8px; font-size: 18px; font-weight: 600; letter-spacing: -0.012em; }
.grid { display: grid; gap: 8px; }
.light { --lit: light-dark(#f2b632, #f0c65a); display: flex; align-items: center; gap: 2px; padding-right: 10px; border-radius: 18px; background: var(--fill-4); transition: background-color 0.25s; }
.light:hover { background: var(--fill-3); }
.light.offline { opacity: 0.55; }
.light.on { background: color-mix(in srgb, var(--lit) 20%, transparent); }
.switch { flex: 1; min-width: 0; display: flex; align-items: center; gap: 14px; padding: 12px; text-align: left; border-radius: 18px; }
.bulb { width: 44px; height: 44px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); background: var(--fill-3); transition: background-color 0.25s, color 0.25s; }
.on .bulb { color: #2b2005; background: var(--lit); }
.text { min-width: 0; }
b { display: block; font-weight: 600; overflow-wrap: anywhere; }
small { display: block; font-size: 14px; color: var(--label-2); }
.lock { flex-shrink: 0; margin-right: 6px; color: var(--label-2); }
.more { width: 36px; height: 36px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.more:hover { background: var(--fill-3); color: var(--label); }
</style>
