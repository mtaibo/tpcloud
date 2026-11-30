<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ListSection from '@ui/ListSection.vue'
import ListRow from '@ui/ListRow.vue'
import { api, signOut } from '@ui/api.js'
import { confirmDestructive, toast } from '@ui/dialog.js'
import Page from '../components/Page.vue'
import SessionInfo from '../components/SessionInfo.vue'
import { store } from '../store.js'
import { t } from '@ui/i18n.js'

const route = useRoute()
const router = useRouter()
const session = computed(() => store.profile.sessions.find(s => String(s.id) === route.params.id))
const label = computed(() => session.value?.name || session.value?.device?.label || t('this device', 'este dispositivo'))

// Its name and kind, from the device section (each device is one session).
async function save(change) {
  const s = session.value
  if (!s) return
  try {
    await api(`/auth/account/session/${s.id}`, { method: 'PATCH', body: change })
    await store.reload()
    if ('name' in change) toast(change.name.trim() ? t('Name saved', 'Nombre guardado') : t('Name removed', 'Nombre quitado'))
  } catch (e) {
    toast(e.message, 'warning')
  }
}

async function revoke() {
  const s = session.value
  if (s.current) {
    const ok = await confirmDestructive(t('Log out on this device?', '¿Cerrar sesión en este dispositivo?'), t('You’ll have to sign in again here.', 'Tendrás que volver a iniciar sesión aquí.'), t('Log out', 'Cerrar sesión'))
    if (ok) signOut()
    return
  }
  const ok = await confirmDestructive(
    t(`Log out ${label.value}?`, `¿Cerrar la sesión de ${label.value}?`),
    t('It will have to sign in again to get in.', 'Tendrá que volver a iniciar sesión para entrar.'),
    t('Log out', 'Cerrar sesión'),
  )
  if (!ok) return
  try {
    await api(`/auth/account/session/${s.id}`, { method: 'DELETE' })
    await store.reload()
    toast(t('Session logged out', 'Sesión cerrada'))
    router.replace('/sessions')
  } catch (e) {
    toast(e.message, 'warning')
  }
}
</script>

<template>
  <Page :title="t('Device', 'Dispositivo')">
    <template #header><span /></template>
    <SessionInfo v-if="session" :session="session" editable @update="save">
      <ListSection>
        <ListRow
          :title="session.current ? t('Log out on this device', 'Cerrar sesión en este dispositivo') : t('Log out this device', 'Cerrar sesión en este dispositivo')"
          clickable
          destructive
          centered
          @click="revoke"
        />
      </ListSection>
    </SessionInfo>
    <div v-else class="empty">
      <h3>{{ t('This device is no longer signed in', 'Este dispositivo ya no tiene la sesión iniciada') }}</h3>
      <p class="subheadline">{{ t('It was logged out or expired.', 'Se cerró o caducó.') }}</p>
      <router-link to="/sessions" class="btn btn-bordered small" style="margin-top: 12px">{{ t('See devices', 'Ver dispositivos') }}</router-link>
    </div>
  </Page>
</template>
