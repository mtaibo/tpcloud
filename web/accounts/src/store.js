import { reactive } from 'vue'
import { api } from '@ui/api.js'
import { syncLang } from '@ui/i18n.js'

// What every screen shares: who's signed in and their profile (passkeys, sessions…), reloaded
// after anything changes it.
export const store = reactive({
  me: null,
  profile: null,
  async load() {
    this.me = await api('/auth/passkey/me')
    syncLang(this.me)
    await this.reload()
  },
  async reload() {
    this.profile = await api('/auth/account/profile')
  },
})
