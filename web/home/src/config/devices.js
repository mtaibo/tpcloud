import { defineStore } from 'pinia'
import { reactive, computed } from 'vue'

import { api } from './api'
import { onEvent } from './socket'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

const _pendingPins = new Map()
let _pinsWatcherBound = false

export function queueAutoPins(switchId, pins) {
    _pendingPins.set(switchId, { pins, queuedAt: Date.now() })
    if (_pinsWatcherBound) return
    _pinsWatcherBound = true
    onEvent('device_online', async data => {
        const entry = _pendingPins.get(data?.id)
        if (!entry) return
        _pendingPins.delete(data.id)
        if (Date.now() - entry.queuedAt > 120000) return
        try {
            await api.sendPins(data.id, entry.pins)
            toast(t(`2G pin map applied to ${data.id}`, `Pines 2G aplicados a ${data.id}`))
        } catch (e) {
            console.error('TPHome - Auto pins error:', e)
        }
    })
}

export const useDevices = defineStore('devices', () => {

    const storage        = reactive({})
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

    async function setup() {
        try {
            const [blindsData, lightsData, switchesData] = await Promise.all([
                api.getDevicesByCategory('blinds'),
                api.getDevicesByCategory('lights'),
                api.getSwitches().catch(() => []),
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
                storage.switches[sw.id] = {
                    name:       sw.name,
                    channels:   sw.channels ?? 1,
                    hardware:   sw.hardware ?? {},
                    connection: sw.connection,
                    locked:     sw.locked ?? false,
                    bindings:   sw.bindings ?? [],
                }
            }
        } catch (error) { console.error('TPHome - Setup error:', error) }
    }

    async function update() {
        try {
            const [blindsData, lightsData, switchesData] = await Promise.all([
                api.getDevicesByCategory('blinds'),
                api.getDevicesByCategory('lights'),
                api.getSwitches().catch(() => []),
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
            for (const sw of switchesData) {
                storage.switches[sw.id] = {
                    name:       sw.name,
                    channels:   sw.channels ?? 1,
                    hardware:   sw.hardware ?? {},
                    connection: sw.connection,
                    locked:     sw.locked ?? false,
                    bindings:   sw.bindings ?? [],
                }
            }
        } catch (error) { console.error('TPHome - Update error:', error) }
    }

    return { storage, unconfigured, blinds, lights, switches, active, setup, update }
})
