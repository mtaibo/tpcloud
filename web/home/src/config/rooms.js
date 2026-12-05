import { t } from '@ui/i18n.js'

const ROOM_NAMES_EN = {
    Pasillo: 'Hall',
    Cocina: 'Kitchen',
    'Salón': 'Lounge',
    'Baño': 'Bath',
    'Hab.': 'Bedroom',
    Entrada: 'Entry',
    Exterior: 'Exterior',
}

export function translateRoomName(text) {
    if (!text) return ''
    return t(ROOM_NAMES_EN[text] ?? text, text)
}

// Resolve a device's room name dynamically from the house floor plan (rooms + labels).
// Falls back cleanly to zone number when the map isn't loaded or coordinates are missing.
export function roomForPoint(point, mapStorage, fallbackId = '') {
    const rooms = mapStorage?.rooms ?? []
    const labels = mapStorage?.labels ?? []

    if (point && typeof point.x === 'number' && typeof point.y === 'number') {
        const { x, y } = point
        const pad = 16
        const room = rooms.find(r =>
            x >= r.x - pad && x <= r.x + r.w + pad &&
            y >= r.y - pad && y <= r.y + r.h + pad
        )
        if (room) {
            const inside = labels.find(l =>
                l.x >= room.x && l.x <= room.x + room.w &&
                l.y >= room.y && l.y <= room.y + room.h
            )
            if (inside?.text) return translateRoomName(inside.text)
        }
        if (labels.length) {
            let best = null
            let bestDist = Infinity
            for (const l of labels) {
                const d = Math.hypot(l.x - x, l.y - y)
                if (d < bestDist) { bestDist = d; best = l }
            }
            if (best && bestDist < 160) return translateRoomName(best.text)
        }
    }

    const zone = fallbackId?.slice(1, 3)
    if (zone && /^\d\d$/.test(zone)) return t(`Zone ${Number(zone)}`, `Zona ${Number(zone)}`)
    return t('Other', 'Otros')
}

export function groupLightsByRoom(lights, mapStorage) {
    const groups = new Map()
    for (const light of lights) {
        const room = roomForPoint(light.map, mapStorage, light.id)
        if (!groups.has(room)) groups.set(room, [])
        groups.get(room).push(light)
    }
    return [...groups.entries()].map(([name, items]) => ({
        name,
        lights: items,
        onCount: items.filter(l => l.connection?.online && l.state?.on).length,
    }))
}
