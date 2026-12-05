import { ref } from 'vue'

import { useDevices } from './devices'
import { useBlueprint } from './blueprint'

const WS_URL = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/home/api/ws`

let socket = null
let reconnectTimer = null

// Red until the first socket opens, so the sidebar's light never claims a connection it doesn't have.
export const apiOnline = ref(false)

const _listeners = {}

export function onEvent(type, fn) {
    if (!_listeners[type]) _listeners[type] = []
    _listeners[type].push(fn)
    return () => { _listeners[type] = _listeners[type].filter(f => f !== fn) }
}

function handle(store, type, data) {
    if (_listeners[type]) _listeners[type].forEach(fn => fn(data))
    if (!data || typeof data !== 'object') return

    if (type === 'scenes_updated') {
        store.loadScenes()
        return
    }

    const targets = data.id
        ? Object.keys(store.storage)
            .filter(cat => store.storage[cat] && data.id in store.storage[cat])
            .map(cat => store.storage[cat][data.id])
        : []

    switch (type) {

        case 'device_state':
            for (const item of targets) {
                // Blinds send { position, motor_state }, lights { on }
                item.state = { ...data.state }
            }
            break

        case 'device_online':
        case 'device_offline':
            for (const item of targets) {
                if (item.connection) item.connection.online = type === 'device_online'
            }
            break

        case 'device_info':
            for (const item of targets) {
                if (data.prefs) item.prefs = { ...data.prefs }
                if (data.hardware) item.hardware = { ...item.hardware, ...data.hardware }
                if (typeof data.config_synced === 'boolean') item.config_synced = data.config_synced
            }
            break

        case 'device_sync':
            for (const item of targets) {
                item.config_synced = !!data.config_synced
            }
            break

        case 'device_lock':
            for (const item of targets) {
                item.locked = data.locked
            }
            break
    }
}

function connect() {
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null }

    socket = new WebSocket(WS_URL)

    socket.onopen = async () => {
        console.log('[WS] Connected')
        apiOnline.value = true
        const devices = useDevices()
        const map = useBlueprint()
        // After a reconnect, catch up with whatever moved while the socket was down.
        if (devices.unconfigured) await devices.setup()
        else await devices.update()
        if (map.unconfigured) await map.setup()
    }

    socket.onmessage = (event) => {
        const { event: type, data } = JSON.parse(event.data)
        handle(useDevices(), type, data)
    }

    socket.onclose = () => {
        console.log('[WS] Disconnected, reconnecting in 3s...')
        apiOnline.value = false
        reconnectTimer = setTimeout(connect, 3000)
    }

    socket.onerror = (error) => console.error('[WS] Error:', error)
}

export const socket_manager = { connect }
