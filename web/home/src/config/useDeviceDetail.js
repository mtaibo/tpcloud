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

function channelEquals(a, b) {
    if (!a || !b) return false
    return (
        a.name === b.name &&
        (a.light_id || '') === (b.light_id || '') &&
        Number(a.role) === Number(b.role) &&
        (Number(a.role) !== 1 || Number(a.relay_idx) === Number(b.relay_idx)) &&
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
                relay_idx: b.role === 1 ? (b.relay_idx === 255 ? ch : (b.relay_idx ?? ch)) : ch,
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
                relay_idx: role === 1 ? Number(chForm.relay_idx) : 255,
                power_on:  Number(chForm.power_on),
                locked:    !!chForm.locked,
                scene_id:  chForm.scene_id ? Number(chForm.scene_id) : null,
            }
        })
    }

    async function saveChannels() {
        if (!channelsChanged.value) return
        const payload = buildChannelsPayload(channelForms.value)
        const masters = payload.filter(b => b.role === 1 && b.relay_idx !== 255)
        if (masters.length === 2 && masters[0].relay_idx === masters[1].relay_idx) {
            toast(t('Both primary buttons cannot share the same physical relay.', 'Los dos botones principales no pueden usar el mismo relé físico.'), 'warning')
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

    // Alternates Primary/Multi-way on a Bseed 2G so Button 1 is Primary (R1) and Button 2 is Multi-way (P22).
    // Requires physical rewiring (moving the lamp wire to terminal L1 on this switch) first.
    async function applyMultiWayFix(plan) {
        if (!plan || channelForms.value.length < 2 || fixingRelays.value) return

        const msg = plan.kind === 'local-move'
            ? t(
                `Before applying, cut power at the breaker and move the lamp wire of “${plan.lightName}” from terminal L2 to L1 on this switch. Applying swaps the buttons so “${plan.lightName}” is Primary (R1) on Button 1 and “${plan.otherLightName}” is Multi-way on Button 2 (P22).`,
                `Antes de aplicar, baja el automático y mueve el cable de «${plan.lightName}» del borne L2 al borne L1 en este interruptor. Al aplicar, se intercambiarán los botones para dejar «${plan.lightName}» como Principal (R1) en el Botón 1 y «${plan.otherLightName}» como Conmutada en el Botón 2 (P22).`
            )
            : t(
                `Before applying, cut power at the breaker and move the lamp wire of “${plan.lightName}” from terminal ${plan.masterTerminal} of ${plan.masterSwitchName} (${plan.masterSwitchId}) to terminal L1 of this switch. Applying makes this switch Primary (R1) on Button 1 and automatically switches ${plan.masterSwitchName} to Multi-way.`,
                `Antes de aplicar, baja el automático y mueve el cable de «${plan.lightName}» del borne ${plan.masterTerminal} de ${plan.masterSwitchName} (${plan.masterSwitchId}) al borne L1 de este interruptor. Al aplicar, este interruptor pasará a Principal (R1) en el Botón 1 y ${plan.masterSwitchName} cambiará automáticamente a Conmutada.`
            )

        const ok = await confirmAction(
            t('Did you move the lamp wire?', '¿Has movido ya el cable de la lámpara?'),
            msg,
            t('I moved the wire · Apply', 'Ya moví el cable · Aplicar')
        )
        if (!ok) return

        fixingRelays.value = true
        try {
            const [old0, old1] = channelForms.value.map(cloneChannel)
            let nextForms
            if (plan.kind === 'local-move' || plan.pickChannel === 1) {
                nextForms = [
                    { ...old1, channel: 0, role: 1, relay_idx: 0 },
                    { ...old0, channel: 1, role: old0.role, relay_idx: 255 },
                ]
            } else {
                nextForms = [
                    { ...old0, channel: 0, role: 1, relay_idx: 0 },
                    { ...old1, channel: 1, role: old1.role, relay_idx: 255 },
                ]
            }

            const id = selectedDevice.value.id
            await api.putSwitchChannels(id, buildChannelsPayload(nextForms))
            await store.setup()
            const updated = store.storage.switches?.[id]
            if (updated) {
                selectedDevice.value = { id, ...updated, category: 'switches' }
                syncSwitchForms(selectedDevice.value)
            }
            toast(t('Updated to Primary (B1) + Multi-way (B2)', 'Actualizado a Principal (B1) + Conmutada (B2)'))
        } catch (e) {
            console.error('TPHome - Multi-way fix error:', e)
            toast(e.response?.data?.detail ?? t('Couldn’t apply fix', 'No se pudo aplicar el cambio'), 'warning')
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
        savePrefs, saveMap, saveSwitchMeta, saveChannels, fixSwappedRelays, applyMultiWayFix, savePins, flashFirmware,
    }
}
