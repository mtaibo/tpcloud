import { ref, reactive, computed, nextTick } from 'vue'
import { api } from '@/config/api'
import { useDevices } from '@/config/devices'
import { SWITCH_PRESETS, formToPins, pinsToForm, presetForChannels } from '@/config/presets'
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
    relay_idx: ch === 0 ? 0 : 1,
    power_on:  2,
    locked:    false,
    scene_id:  null,
})

const cloneChannel = b => ({
    channel:   Number(b.channel),
    name:      b.name ?? '',
    light_id:  b.light_id ?? '',
    role:      Number(b.role ?? 0),
    relay_idx: Number(b.relay_idx ?? b.channel ?? 0),
    power_on:  Number(b.power_on ?? 2),
    locked:    !!b.locked,
    scene_id:  b.scene_id ? Number(b.scene_id) : null,
})

function effectiveRelay(ch) {
    const role = Number(ch.role)
    if (role === 1) return Number(ch.relay_idx) === 255 ? Number(ch.channel) : Number(ch.relay_idx)
    if (role === 2 && Number(ch.channel) === 0 && Number(ch.relay_idx) === 0) return 0
    return 255
}

function channelEquals(a, b) {
    if (!a || !b) return false
    return (
        a.name === b.name &&
        (a.light_id || '') === (b.light_id || '') &&
        Number(a.role) === Number(b.role) &&
        effectiveRelay(a) === effectiveRelay(b) &&
        (Number(a.role) !== 1 || Number(a.power_on) === Number(b.power_on)) &&
        !!a.locked === !!b.locked &&
        (a.scene_id || null) === (b.scene_id || null)
    )
}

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
    const switchName           = ref('')
    const switchChannels       = ref(1)
    const originalSwitchName   = ref('')
    const originalSwitchCh     = ref(1)
    const savingSwitch         = ref(false)
    const activeChannel        = ref(0)
    const channelForms         = ref([])
    const originalChannels     = ref([])
    const savingChannels       = ref(false)
    const fixingRelays         = ref(false)
    const showPins             = ref(false)
    const savingPins           = ref(false)
    const pinsForm             = reactive(pinsToForm(SWITCH_PRESETS[1].pins))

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
    const switchModelChanged = computed(() => Number(switchChannels.value) !== Number(originalSwitchCh.value))
    const switchMetaChanged = computed(() =>
        switchName.value.trim() !== originalSwitchName.value.trim() || switchModelChanged.value
    )
    const dirtyChannels = computed(() =>
        channelForms.value.filter((ch, i) => !channelEquals(ch, originalChannels.value[i]))
    )
    const channelsChanged = computed(() => dirtyChannels.value.length > 0)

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

    function applyPresetPins(channels) {
        Object.assign(pinsForm, pinsToForm(presetForChannels(channels).pins))
    }

    function syncSwitchForms(device) {
        const chCount = Number(device.channels ?? 1) === 2 ? 2 : 1
        switchName.value         = device.name ?? device.id
        switchChannels.value     = chCount
        originalSwitchName.value = switchName.value
        originalSwitchCh.value   = chCount
        if (device.board_pins) {
            Object.assign(pinsForm, pinsToForm(device.board_pins))
        } else {
            applyPresetPins(chCount)
        }

        const byIdx = Object.fromEntries((device.bindings ?? []).map(b => [b.channel, b]))
        const list = []
        for (let ch = 0; ch < chCount; ch++) {
            const b = byIdx[ch] ?? defaultBinding(ch)
            list.push(cloneChannel({
                ...b,
                channel: ch,
                relay_idx: b.role === 1
                    ? (b.relay_idx === 255 ? ch : (b.relay_idx ?? ch))
                    : (b.role === 2 && ch === 0 && b.relay_idx === 0 ? 0 : 255),
            }))
        }
        channelForms.value = list
        originalChannels.value = list.map(cloneChannel)
        if (activeChannel.value >= chCount) activeChannel.value = 0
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
        activeChannel.value = 0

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
        const id = selectedDevice.value.id
        const nextCh = Number(switchChannels.value)
        const modelChanged = nextCh !== Number(originalSwitchCh.value)

        if (modelChanged) {
            const preset = presetForChannels(nextCh)
            const ok = await confirmAction(
                t(`Switch to ${preset.name}?`, `¿Cambiar a ${preset.name}?`),
                t('This updates the model and sends the verified Bseed GPIO pin map to the switch, which will restart.', 'Se actualizará el modelo y se enviará el mapa de pines verificado de Bseed al interruptor, que se reiniciará.'),
                t('Apply & restart', 'Aplicar y reiniciar')
            )
            if (!ok) return
        }

        savingSwitch.value = true
        try {
            const res = await api.patchSwitch(id, {
                name: switchName.value.trim() || id,
                channels: nextCh,
            })
            if (modelChanged) {
                const preset = presetForChannels(nextCh)
                await api.sendPins(id, { preset: preset.presetId })
            }
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            } else {
                syncSwitchForms({ id, name: res.name, channels: res.channels, bindings: res.bindings })
            }
            toast(modelChanged
                ? t('Model updated and pins sent', 'Modelo actualizado y pines enviados')
                : t('Switch name saved', 'Nombre guardado'))
        } catch (e) {
            console.error('TPHome - Patch switch error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t save switch settings', 'No se pudieron guardar los ajustes'), 'warning')
        } finally {
            savingSwitch.value = false
        }
    }

    function buildChannelsPayload(forms) {
        return forms.map(chForm => {
            const role = chForm.light_id ? Number(chForm.role) : 0
            return {
                channel:   chForm.channel,
                name:      chForm.name ?? '',
                light_id:  chForm.light_id || null,
                role,
                relay_idx: effectiveRelay({ ...chForm, role }),
                power_on:  Number(chForm.power_on),
                locked:    !!chForm.locked,
                scene_id:  chForm.scene_id ? Number(chForm.scene_id) : null,
            }
        })
    }

    async function saveChannels() {
        if (!channelsChanged.value) return
        const payload = buildChannelsPayload(channelForms.value)
        const activeRelays = payload.filter(b => b.role !== 0 && b.relay_idx !== 255)
        if (activeRelays.length === 2 && activeRelays[0].relay_idx === activeRelays[1].relay_idx) {
            toast(t('Both buttons cannot share the same physical relay.', 'Los dos botones no pueden usar el mismo relé físico.'), 'warning')
            return
        }
        savingChannels.value = true
        try {
            const id = selectedDevice.value.id
            await api.putSwitchChannels(id, payload)
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            }
            toast(t('Buttons saved and sent', 'Botones guardados y enviados'))
        } catch (e) {
            console.error('TPHome - Save channels error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t save button settings', 'No se pudieron guardar los botones'), 'warning')
        } finally {
            savingChannels.value = false
        }
    }

    // Fixes swapped relays on a 2G switch by swapping Button 1 and Button 2's assignments
    // and aligning each button with its native physical relay (B1 -> R1, B2 -> R2),
    // keeping each physical relay on the same lamp while restoring LED 1/2 parity.
    async function fixSwappedRelays() {
        if (channelForms.value.length < 2 || fixingRelays.value) return
        fixingRelays.value = true
        try {
            const [old0, old1] = channelForms.value.map(cloneChannel)
            const nextForms = [
                { ...old1, channel: 0, relay_idx: Number(old1.role) === 1 ? 0 : 255 },
                { ...old0, channel: 1, relay_idx: Number(old0.role) === 1 ? 1 : 255 },
            ]

            const id = selectedDevice.value.id
            await api.putSwitchChannels(id, buildChannelsPayload(nextForms))
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            }
            toast(t('Buttons and relays fixed', 'Botones y relés corregidos'))
        } catch (e) {
            console.error('TPHome - Fix relays error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t fix button mapping', 'No se pudo corregir la asignación'), 'warning')
        } finally {
            fixingRelays.value = false
        }
    }

    // Enables Relay 1 (P24) as LED-only mirror for Button 1 in multi-way mode on Bseed 2G
    // when terminal L1 is unwired and no other channel uses Relay 1.
    async function enableSatelliteLedRelay() {
        if (channelForms.value.length < 2 || fixingRelays.value) return
        const ok = await confirmAction(
            t('Use Relay 1 for Button 1’s LED?', '¿Usar el Relé 1 para el LED del Botón 1?'),
            t(
                'Only enable this if no lamp wire is connected to terminal L1 on this switch. Relay 1 will click in sync with the multi-way light so Button 1’s blue LED matches.',
                'Actívalo solo si no hay ningún cable de lámpara conectado al borne L1 de este interruptor. El Relé 1 hará clic sincronizado con la luz conmutada para que el LED azul del Botón 1 coincida.'
            ),
            t('Use Relay 1 for LED', 'Usar Relé 1 para LED')
        )
        if (!ok) return

        fixingRelays.value = true
        try {
            const nextForms = channelForms.value.map(cloneChannel)
            nextForms[0].relay_idx = 0

            const id = selectedDevice.value.id
            await api.putSwitchChannels(id, buildChannelsPayload(nextForms))
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            }
            toast(t('LED 1 synced via Relay 1', 'LED 1 sincronizado con el Relé 1'))
        } catch (e) {
            console.error('TPHome - Satellite LED relay error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t enable LED relay', 'No se pudo activar el relé para LED'), 'warning')
        } finally {
            fixingRelays.value = false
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
            await api.sendPins(id, formToPins(pinsForm))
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
        switchName, switchChannels, switchModelChanged, switchMetaChanged, savingSwitch,
        activeChannel, channelForms, channelsChanged, savingChannels, fixingRelays,
        showPins, savingPins, pinsForm,
        prefLabels, mapLabels, timeKeys, percentKeys,
        prefsChanged, mapChanged,
        formatPrefDisplay, startEditPref, applyPresetPins,
        open, close, ping, getInfo, reboot, toggleLock, resetPosition, deleteDevice,
        savePrefs, saveMap, saveSwitchMeta, saveChannels, fixSwappedRelays, enableSatelliteLedRelay, savePins, flashFirmware,
    }
}
