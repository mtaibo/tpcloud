import { createApp, h, shallowReactive } from 'vue'
import '@ui/styles.css'
import AppBar from '@ui/AppBar.vue'
import { api } from '@ui/api.js'
import { syncLang } from '@ui/i18n.js'

// TPCloud's bar for a page that isn't built with it: an external module's. `props` are AppBar's;
// with no `user`, it asks who's signed in by itself. Gives back how to change them and take it away.
export function mount(el, props = {}) {
  const now = shallowReactive({ ...props })
  const app = createApp({ render: () => h(AppBar, now) })
  const update = changes => {
    Object.assign(now, changes)
    syncLang(now.user)
  }
  update({})
  app.mount(el)
  if (!('user' in props)) api('/auth/passkey/me').then(user => update({ user })).catch(() => {}) // the bar still leads to TPCloud
  return { update, unmount: () => app.unmount() }
}
