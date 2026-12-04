import { ref, reactive, computed, nextTick } from 'vue'
import { api } from '@/config/api'
import { useDevices } from '@/config/devices'
import { ask, toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'

// Asks before something that can't be undone; resolves to true to go ahead.
const confirmAction = (title, message, label, destructive = false) => ask({
    title,
    message,
    actions: [
        { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
        { label, role: destructive ? 'destructive' : 'default', value: true },
    ],
})

// The API's metadata names each preference in Spanish.
const LABELS_EN = {
    'Tiempo de subida': 'Raise time', 'Tiempo de bajada': 'Lower time', 'Posición de bajada': 'Lowered position',
    'Invertir relés': 'Swap relays', 'Tras corte de luz': 'After power cut', Ancho: 'Width', Alto: 'Height',
}
const label = es => t(LABELS_EN[es] ?? es, es)

const defaultBinding = ch => ({
    channel:   ch,
    name:      '',
    light_id:  '',
    role:      ch === 0 ? 1 : 0,
    relay_idx: ch === 0 ? 0 : 255,
    power_on:  2,
    locked:    false,
})

export function useDeviceDetail() {

    const store = useDevices()

    const selectedDevice   = ref(null)
    const devicePrefs      = reactive({})
    const originalPrefs    = reactive({})
    const deviceMap        = reactive({})
    const originalMap      = reactive({})
    const firmwareList     = ref([])
    const selectedFirmware = ref(null)
    const savingPrefs      = ref(false)
    const savingMap        = ref(false)
    const flashingFirmware = ref(false)
    const focusedPrefKey   = ref(null)

    // Light switch (1G/2G) state
    const switchName     = ref('')
    const switchChannels = ref(1)
    const savingSwitch   = ref(false)
    const channelForms   = ref([])
    const savingChannel  = reactive({})
    const showPins       = ref(false)
    const savingPins     = ref(false)
    const pinsForm       = reactive({
        channels: 1, led_net: 7, backlight: 9, zero_cross: 23,
        btn0: 8, btn1: 255, led0: 20, led1: 255, relay0: 24, relay1: 255,
    })

    const prefLabels  = reactive({})
    const mapLabels   = reactive({})
    const timeKeys    = ref(new Set())
    const percentKeys = ref(new Set())

    const prefsChanged = computed(() =>
        Object.keys(devicePrefs).some(k => String(devicePrefs[k]) !== String(originalPrefs[k]))
    )
    const mapChanged = computed(() =>
        Object.keys(deviceMap).some(k => String(deviceMap[k]) !== String(originalMap[k]))
    )

    function formatPrefDisplay(key, value) {
        if (timeKeys.value.has(key))    return (Number(value) / 100).toFixed(2) + ' s'
        if (percentKeys.value.has(key)) return (Number(value) / 100).toFixed(2) + ' %'
        return value
    }

    async function startEditPref(key) {
        focusedPrefKey.value = key
        await nextTick()
        document.querySelector(`[data-pref-input="${key}"]`)?.focus()
    }

    function resetObj(obj, source) {
        Object.keys(obj).forEach(k => delete obj[k])
        Object.assign(obj, source)
    }

    function syncSwitchForms(device) {
        switchName.value     = device.name ?? device.id
        switchChannels.value = device.channels ?? 1
        pinsForm.channels    = switchChannels.value

        const byIdx = Object.fromEntries((device.bindings ?? []).map(b => [b.channel, b]))
        const list = []
        for (let ch = 0; ch < switchChannels.value; ch++) {
            const b = byIdx[ch] ?? defaultBinding(ch)
            list.push({
                channel:   ch,
                name:      b.name ?? '',
                light_id:  b.light_id ?? '',
                role:      b.role ?? (ch === 0 ? 1 : 0),
                relay_idx: b.relay_idx ?? (ch === 0 ? 0 : 255),
                power_on:  b.power_on ?? 2,
                locked:    !!b.locked,
            })
        }
        channelForms.value = list
    }

    async function open(device) {
        selectedDevice.value = device
        resetObj(devicePrefs,   device.category === 'blinds' ? (device.prefs ?? {}) : {})
        resetObj(originalPrefs, device.category === 'blinds' ? (device.prefs ?? {}) : {})
        resetObj(deviceMap,     device.map ?? {})
        resetObj(originalMap,   device.map ?? {})
        selectedFirmware.value = null
        firmwareList.value = []
        showPins.value = false

        if (device.category === 'switches') {
            syncSwitchForms(device)
        }

        try {
            const allFw = await api.getFirmwares()
            const wantLights = device.category === 'switches' || device.category === 'lights'
            firmwareList.value = allFw.filter(fw => wantLights ? fw.target === 'lights' : fw.target !== 'lights')
        } catch {}

        try {
            const meta      = await api.getMetadata()
            const category  = device.category === 'switches' ? 'lights' : (device.category ?? 'blinds')
            const catMeta   = meta[category] ?? {}

            resetObj(prefLabels, Object.fromEntries(
                Object.entries(catMeta.prefs ?? {}).map(([k, v]) => [k, label(v.label)])
            ))
            resetObj(mapLabels, Object.fromEntries(
                Object.entries(catMeta.map ?? {}).map(([k, v]) => [k, label(v.label)])
            ))
            timeKeys.value    = new Set(Object.entries(catMeta.prefs ?? {}).filter(([, v]) => v.type === 'time').map(([k]) => k))
            percentKeys.value = new Set(Object.entries(catMeta.prefs ?? {}).filter(([, v]) => v.type === 'percent').map(([k]) => k))
        } catch {}
    }

    function close() { selectedDevice.value = null }

    async function ping() {
        try { await api.sendCommand(selectedDevice.value.id, 'ping'); toast(t('Ping sent', 'Ping enviado')) }
        catch (e) { console.error('TPHome - Ping error:', e); toast(t('Couldn’t send the ping', 'No se pudo enviar el ping'), 'warning') }
    }

    async function getInfo() {
        try { await api.getDeviceInfo(selectedDevice.value.id); toast(t('Information requested', 'Información pedida')) }
        catch (e) { console.error('TPHome - Info error:', e); toast(t('Couldn’t request information', 'No se pudo pedir la información'), 'warning') }
    }

    async function reboot() {
        if (!await confirmAction(t(`Restart ${selectedDevice.value.name}?`, `¿Reiniciar ${selectedDevice.value.name}?`), t('The switch will restart and reconnect in a few seconds.', 'El interruptor se reiniciará y volverá a conectarse en unos segundos.'), t('Restart', 'Reiniciar'))) return
        try { await api.rebootDevice(selectedDevice.value.id); toast(t('Restart sent', 'Reinicio enviado')) }
        catch (e) { console.error('TPHome - Reboot error:', e); toast(t('Couldn’t restart', 'No se pudo reiniciar'), 'warning') }
    }

    async function toggleLock() {
        const { id, category } = selectedDevice.value
        const locked = !store.storage[category]?.[id]?.locked
        try {
            await api.setLocked(id, locked)
            if (store.storage[category]?.[id]) store.storage[category][id].locked = locked
            toast(locked ? t('Locked', 'Bloqueado') : t('Unlocked', 'Desbloqueado'))
            await store.update()
        } catch (e) {
            const detail = e.response?.data?.detail
            toast(detail ? t(`Couldn’t ${locked ? 'lock' : 'unlock'}: ${detail}`, `No se pudo ${locked ? 'bloquear' : 'desbloquear'}: ${detail}`) : t('Couldn’t change the lock', 'No se pudo cambiar el bloqueo'), 'warning')
            console.error('TPHome - Lock error:', e)
        }
    }

    async function resetPosition() {
        if (!await confirmAction(t(`Reset the position of ${selectedDevice.value.name}?`, `¿Reiniciar la posición de ${selectedDevice.value.name}?`), t('The switch will assume the blind is at 50%, without moving it.', 'El interruptor dará por hecho que la persiana está al 50 %, sin moverla.'), t('Reset', 'Reiniciar'))) return
        try { await api.resetPosition(selectedDevice.value.id); toast(t('Position reset to 50%', 'Posición reiniciada al 50 %')) }
        catch (e) { console.error('TPHome - Reset position error:', e) }
    }

    async function deleteDevice() {
        if (!await confirmAction(t(`Delete ${selectedDevice.value.name}?`, `¿Eliminar ${selectedDevice.value.name}?`), t('It will disappear from the house and the map. The switch will have to be set up again.', 'Desaparecerá de la casa y del plano. El interruptor tendrá que volver a configurarse.'), t('Delete', 'Eliminar'), true)) return
        try {
            await api.deleteDevice(selectedDevice.value.id)
            close()
            await store.setup()
        } catch (e) { console.error('TPHome - Delete error:', e) }
    }

    async function saveSwitchMeta() {
        savingSwitch.value = true
        try {
            const id = selectedDevice.value.id
            const res = await api.patchSwitch(id, {
                name: switchName.value,
                channels: Number(switchChannels.value),
            })
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            } else {
                syncSwitchForms({ id, name: res.name, channels: res.channels, bindings: res.bindings })
            }
            toast(t('Switch updated', 'Interruptor actualizado'))
        } catch (e) {
            console.error('TPHome - Patch switch error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t save switch settings', 'No se pudieron guardar los ajustes'), 'warning')
        } finally {
            savingSwitch.value = false
        }
    }

    async function saveChannel(chForm) {
        const ch = chForm.channel
        savingChannel[ch] = true
        try {
            const id = selectedDevice.value.id
            await api.putSwitchChannel(id, ch, {
                channel:   ch,
                name:      chForm.name ?? '',
                light_id:  chForm.light_id || null,
                role:      Number(chForm.role),
                relay_idx: Number(chForm.role) === 1 ? Number(chForm.relay_idx) : 255,
                power_on:  Number(chForm.power_on),
                locked:    !!chForm.locked,
            })
            await store.update()
            toast(t(`Button ${ch + 1} saved and sent`, `Botón ${ch + 1} guardado y enviado`))
        } catch (e) {
            console.error('TPHome - Save channel error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t save channel', 'No se pudo guardar el canal'), 'warning')
        } finally {
            savingChannel[ch] = false
        }
    }

    async function savePins() {
        const id = selectedDevice.value.id
        if (!await confirmAction(
            t(`Send hardware pins to ${selectedDevice.value.name}?`, `¿Enviar mapa de pines a ${selectedDevice.value.name}?`),
            t('The switch will save the new pin map in flash and restart.', 'El interruptor guardará el nuevo mapa de pines en flash y se reiniciará.'),
            t('Send & restart', 'Enviar y reiniciar')
        )) return
        savingPins.value = true
        try {
            await api.sendPins(id, {
                channels:   Number(pinsForm.channels),
                led_net:    Number(pinsForm.led_net),
                backlight:  Number(pinsForm.backlight),
                zero_cross: Number(pinsForm.zero_cross),
                btn:        [Number(pinsForm.btn0),   Number(pinsForm.channels) >= 2 ? Number(pinsForm.btn1) : 255],
                led:        [Number(pinsForm.led0),   Number(pinsForm.channels) >= 2 ? Number(pinsForm.led1) : 255],
                relay:      [Number(pinsForm.relay0), Number(pinsForm.channels) >= 2 ? Number(pinsForm.relay1) : 255],
            })
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            }
            toast(t('Pins sent, restarting switch', 'Pines enviados, reiniciando interruptor'))
        } catch (e) {
            console.error('TPHome - Save pins error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t send pins', 'No se pudieron enviar los pines'), 'warning')
        } finally {
            savingPins.value = false
        }
    }

    async function savePrefs() {
        savingPrefs.value = true
        try {
            const { id, category } = selectedDevice.value
            const original = selectedDevice.value.prefs ?? {}
            const parsed = {}
            for (const [k, v] of Object.entries(devicePrefs)) {
                const orig = original[k]
                if (typeof orig === 'number')       parsed[k] = Number(v)
                else if (typeof orig === 'boolean') parsed[k] = (v === 'true' || v === true)
                else parsed[k] = v
            }
            await api.patchDeviceConfig(id, 'prefs', parsed)
            store.storage[category][id].prefs = parsed
            await api.sendPrefs(id, parsed)
            resetObj(originalPrefs, parsed)
            toast(t('Preferences saved and sent', 'Preferencias guardadas y enviadas'))
        } catch (e) { console.error('TPHome - Save prefs error:', e); toast(t('Couldn’t save', 'No se pudieron guardar'), 'warning') }
        finally { savingPrefs.value = false }
    }

    async function saveMap() {
        savingMap.value = true
        try {
            const { id, category } = selectedDevice.value
            const parsed = {}
            for (const [k, v] of Object.entries(deviceMap)) parsed[k] = Number(v)
            await api.patchDeviceConfig(id, 'map', parsed)
            store.storage[category][id].map = parsed
            resetObj(originalMap, parsed)
            toast(t('Map position saved', 'Posición en el plano guardada'))
        } catch (e) { console.error('TPHome - Save map error:', e); toast(t('Couldn’t save', 'No se pudo guardar'), 'warning') }
        finally { savingMap.value = false }
    }

    async function flashFirmware() {
        if (!selectedFirmware.value) return
        if (!await confirmAction(t(`Install version ${selectedFirmware.value} on ${selectedDevice.value.name}?`, `¿Instalar la versión ${selectedFirmware.value} en ${selectedDevice.value.name}?`), t('The switch will download it and restart.', 'El interruptor la descargará y se reiniciará.'), t('Install', 'Instalar'))) return
        flashingFirmware.value = true
        try { await api.sendOTA(selectedDevice.value.id, selectedFirmware.value); toast(t('Update sent', 'Actualización enviada')) }
        catch (e) { console.error('TPHome - OTA error:', e); toast(t('Couldn’t send the update', 'No se pudo enviar la actualización'), 'warning') }
        finally { flashingFirmware.value = false }
    }

    return {
        selectedDevice, devicePrefs, deviceMap,
        firmwareList, selectedFirmware,
        savingPrefs, savingMap, flashingFirmware, focusedPrefKey,
        switchName, switchChannels, savingSwitch, channelForms, savingChannel,
        showPins, savingPins, pinsForm,
        prefLabels, mapLabels, timeKeys, percentKeys,
        prefsChanged, mapChanged,
        formatPrefDisplay, startEditPref,
        open, close, ping, getInfo, reboot, toggleLock, resetPosition, deleteDevice,
        savePrefs, saveMap, saveSwitchMeta, saveChannel, savePins, flashFirmware,
    }
}
