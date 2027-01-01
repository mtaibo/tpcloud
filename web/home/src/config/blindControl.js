import { watch } from 'vue'

import { api } from './api'
import { useDevices } from './devices'
import { go, halt, motion, report } from '@ui/blindMotion.js'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// Moving a blind from any screen (its tile, its sheet): it sets off at once (ui/blindMotion.js) and the
// WebSocket's states then keep it true.

// Called once by the app: every state the API sends goes to the blind's movement.
export function syncBlinds() {
    const store = useDevices()
    watch(() => store.blinds, blinds => {
        for (const [id, device] of Object.entries(blinds)) report(id, device.state, device.prefs)
    }, { immediate: true, deep: true })
}

export const shown = id => motion[id]?.shown ?? useDevices().blinds[id]?.state?.position ?? 0

function send(id, command, value = null) {
    return api.sendCommand(id, command, value).catch(e => {
        console.error('TPHome - command error:', e)
        halt(id)
        toast(t('It didn’t respond', 'No ha respondido'), 'warning')
    })
}
export function moveBlind(id, dir) {
    // Down stops first at the blind's own resting place, and from there goes to the floor.
    const halfway = (useDevices().blinds[id]?.prefs?.down_pos ?? 0) / 100
    go(id, dir === 'up' ? 100 : shown(id) > halfway + 0.5 ? halfway : 0)
    return send(id, dir)
}
export function stopBlind(id) {
    halt(id)
    return send(id, 'stop')
}
export function setBlind(id, pos) {
    go(id, pos)
    return send(id, 'set', pos)
}

// Admins only (the API checks it again): a locked blind ignores its wall switch and everybody else.
export async function toggleLock(id) {
    const blind = useDevices().storage.blinds[id]
    const lock = !blind.locked
    try {
        await api.setLocked(id, lock)
        blind.locked = lock
        toast(lock ? t('Locked', 'Bloqueada') : t('Unlocked', 'Desbloqueada'))
    } catch (e) {
        toast(e.response?.data?.detail || t('Couldn’t change the lock', 'No se pudo cambiar el bloqueo'), 'warning')
    }
}

// "Abierta 60 %", "Cerrada", "Sin conexión"…: what a tile or the sheet says under the name.
export function blindStatus(device, pos, going = 0) {
    if (!device.connection?.online) return t('Offline', 'Sin conexión')
    if (going) return going > 0 ? t('Going up…', 'Subiendo…') : t('Going down…', 'Bajando…')
    const p = Math.round(pos ?? device.state?.position ?? 0)
    if (p <= 0) return t('Closed', 'Cerrada')
    if (p >= 100) return t('Open', 'Abierta')
    return t(`${p}% open`, `Abierta ${p} %`)
}
