import axios from 'axios'

const client = axios.create({
    baseURL: '/home/api',
    headers: { 'Content-Type': 'application/json' }
})

export const api = {

    async getDevices() {
        const response = await client.get('/devices')
        return response.data
    },

    async getDevicesByCategory(category) {
        const response = await client.get(`/devices/${category}`)
        return response.data
    },

    async getSwitches() {
        const response = await client.get('/devices/switches')
        return response.data
    },

    async patchSwitch(switchId, data) {
        const response = await client.patch(`/devices/switches/${switchId}`, data)
        return response.data
    },

    async putSwitchChannel(switchId, channel, binding) {
        const response = await client.put(`/devices/switches/${switchId}/channels/${channel}`, binding)
        return response.data
    },

    async putSwitchChannels(switchId, bindings) {
        const response = await client.put(`/devices/switches/${switchId}/channels`, { bindings })
        return response.data
    },

    async sendPins(id, pins) {
        const response = await client.post(`/admin/${id}/pins`, pins)
        return response.data
    },

    async getScenes() {
        const response = await client.get('/scenes')
        return response.data
    },

    async createScene(scene) {
        const response = await client.post('/scenes', scene)
        return response.data
    },

    async updateScene(id, scene) {
        const response = await client.put(`/scenes/${id}`, scene)
        return response.data
    },

    async deleteScene(id) {
        const response = await client.delete(`/scenes/${id}`)
        return response.data
    },

    async runScene(id) {
        const response = await client.post(`/scenes/${id}/run`)
        return response.data
    },

    async getPending() {
        const response = await client.get('/devices/pending')
        return response.data
    },

    async getConfig(subject) {
        const response = await client.get(`/config/${subject}`)
        return response.data
    },

    async postConfig(subject, newConfig) {
        return client.put(`/config/${subject}`, newConfig)
    },

    async getMetadata() {
        const response = await client.get('/config/metadata')
        return response.data
    },

    async patchDeviceConfig(id, key, data) {
        return client.patch(`/config/devices/${id}/${key}`, data)
    },

    async sendCommand(id, command, value = null, channel = null) {
        const path = command === 'set' && value !== null
            ? `/commands/${id}/set/${value}`
            : `/commands/${id}/${command}`
        const params = channel !== null ? { channel } : undefined
        return client.post(path, null, { params })
    },

    async sendPrefs(id, prefs) {
        return client.post(`/admin/${id}/prefs`, prefs)
    },

    async resetPosition(id) {
        return client.post(`/admin/${id}/set/50`)
    },

    async rebootDevice(id) {
        return client.post(`/admin/${id}/reboot`)
    },

    // Admin only, checked by the API against tpcloud
    async setLocked(id, locked, channel = null) {
        const params = channel !== null ? { channel } : undefined
        return client.post(`/admin/${id}/${locked ? 'lock' : 'unlock'}`, null, { params })
    },

    async getDeviceInfo(id) {
        return client.post(`/admin/${id}/info`)
    },

    async configurePending(mac, id, prefs = {}, extra = {}) {
        return client.post('/devices/pending/configure', { mac, id, prefs, ...extra })
    },

    async deleteDevice(id) {
        return client.delete(`/devices/${id}`)
    },

    async sendOTA(id, version) {
        return client.post(`/admin/${id}/ota`, null, { params: { version } })
    },

    // Bulk OTA: { target: lights|blinds|all } or { ids: [...] }, plus force, include_offline, dry_run…
    async startBulkOTA(body) {
        const response = await client.post('/admin/ota', body)
        return response.data
    },

    async getBulkOTA() {
        const response = await client.get('/admin/ota')
        return response.data
    },

    async cancelBulkOTA() {
        const response = await client.delete('/admin/ota')
        return response.data
    },

    async uploadFirmware(file, metadata) {
        const formData = new FormData()
        formData.append('file', file)
        formData.append('name', metadata.name)
        formData.append('chip', metadata.chip)
        formData.append('target', metadata.target)
        formData.append('version', metadata.version)
        formData.append('notes', metadata.notes || '')
        if (metadata.features) formData.append('features', metadata.features)
        if (metadata.activate) formData.append('activate', 'true')
        const response = await client.post('/firmware/upload', formData, {
            headers: { 'Content-Type': 'multipart/form-data' }
        })
        return response.data
    },

    async getFirmwares() {
        const response = await client.get('/firmware/list')
        return response.data
    },

    async activateFirmware(id) {
        return client.post(`/firmware/${id}/activate`)
    },

    async deleteFirmware(id) {
        return client.delete(`/firmware/${id}`)
    },

    async getLogs(deviceId, limit = 200) {
        const response = await client.get(`/logs/${deviceId}?limit=${limit}`)
        return response.data
    },
}
