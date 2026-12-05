import { defineStore } from 'pinia'
import { reactive, ref, computed } from 'vue'

import { api } from './api'

export const useDevices = defineStore('devices', () => {

    const storage        = reactive({})
    const scenes         = ref([])
    const unconfigured   = computed(() =>
        Object.keys(storage.blinds ?? {}).length === 0 &&
        Object.keys(storage.lights ?? {}).length === 0
    )
    const blinds         = computed(() =>
        Object.fromEntries(
            Object.entries(storage.blinds ?? {}).filter(([, d]) => d.state != null)
        )
    )
    const lights         = computed(() =>
        Object.fromEntries(
            Object.entries(storage.lights ?? {}).filter(([, d]) => d.state != null)
        )
    )
    const switches       = computed(() => storage.switches ?? {})
    const active         = computed(() =>
        Object.values(storage.blinds ?? {}).filter(d => d.connection?.online).length +
        Object.values(storage.switches ?? {}).filter(d => d.connection?.online).length
    )

    function mapSwitch(sw) {
        return {
            name:          sw.name,
            channels:      sw.channels ?? 1,
            board_preset:  sw.board_preset ?? null,
            board_pins:    sw.board_pins ?? null,
            config_synced: !!sw.config_synced,
            hardware:      sw.hardware ?? {},
            connection:    sw.connection,
            locked:        sw.locked ?? false,
            bindings:      sw.bindings ?? [],
        }
    }

    async function loadScenes() {
        try {
            scenes.value = await api.getScenes()
        } catch (error) {
            console.error('TPHome - Scenes error:', error)
        }
    }

    async function setup() {
        try {
            const [blindsData, lightsData, switchesData, scenesData] = await Promise.all([
                api.getDevicesByCategory('blinds'),
                api.getDevicesByCategory('lights'),
                api.getSwitches().catch(() => []),
                api.getScenes().catch(() => []),
            ])

            for (const key of Object.keys(storage)) delete storage[key]

            storage.blinds = {}
            for (const device of blindsData) {
                storage.blinds[device.id] = {
                    name:       device.name,
                    map:        device.map,
                    prefs:      device.prefs,
                    state:      device.state,
                    connection: device.connection,
                    locked:     device.locked ?? false,
                }
            }

            storage.lights = {}
            for (const device of lightsData) {
                storage.lights[device.id] = {
                    name:       device.name,
                    map:        device.map,
                    prefs:      device.prefs ?? { power_on: 2 },
                    state:      device.state,
                    connection: device.connection,
                    locked:     device.locked ?? false,
                    master:     device.master ?? null,
                    satellites: device.satellites ?? [],
                }
            }

            storage.switches = {}
            for (const sw of switchesData) {
                storage.switches[sw.id] = mapSwitch(sw)
            }

            scenes.value = scenesData
        } catch (error) { console.error('TPHome - Setup error:', error) }
    }

    async function update() {
        try {
            const [blindsData, lightsData, switchesData, scenesData] = await Promise.all([
                api.getDevicesByCategory('blinds'),
                api.getDevicesByCategory('lights'),
                api.getSwitches().catch(() => []),
                api.getScenes().catch(() => null),
            ])

            for (const device of blindsData) {
                if (!storage.blinds?.[device.id]) continue
                storage.blinds[device.id].connection = device.connection
                storage.blinds[device.id].state      = device.state
                storage.blinds[device.id].locked     = device.locked ?? false
            }

            for (const device of lightsData) {
                if (!storage.lights?.[device.id]) continue
                storage.lights[device.id].connection = device.connection
                storage.lights[device.id].state      = device.state
                storage.lights[device.id].locked     = device.locked ?? false
                storage.lights[device.id].prefs      = device.prefs ?? storage.lights[device.id].prefs
                storage.lights[device.id].master     = device.master ?? null
                storage.lights[device.id].satellites = device.satellites ?? []
            }

            if (!storage.switches) storage.switches = {}
            const seen = new Set()
            for (const sw of switchesData) {
                seen.add(sw.id)
                storage.switches[sw.id] = mapSwitch(sw)
            }
            for (const id of Object.keys(storage.switches)) {
                if (!seen.has(id)) delete storage.switches[id]
            }

            if (scenesData) scenes.value = scenesData
        } catch (error) { console.error('TPHome - Update error:', error) }
    }

    return { storage, scenes, unconfigured, blinds, lights, switches, active, setup, update, loadScenes }
})
