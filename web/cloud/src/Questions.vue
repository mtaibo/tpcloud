<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { toast } from '@ui/dialog.js'
import { formatDateTime } from '@ui/format.js'
import { locale, t } from '@ui/i18n.js'
import { question } from '@ui/requests.js'

// What waits for an answer, one at a time and answered right here: failed sign-ins nobody has
// explained yet, then what the AIs ask.
const props = defineProps({ user: { type: Object, required: true } })
const emit = defineEmits(['waiting'])

const list = ref([])
const loaded = ref(false)
const busy = ref(false)
const locked = ref(null) // { until, email }: three wrong passwords or codes lock them for a day
const first = computed(() => list.value[0])

async function failures() {
  const [profile, activity] = await Promise.all([api('/auth/account/profile'), api('/auth/account/activity?limit=40')])
  const until = profile.locked_until && new Date(profile.locked_until)
  locked.value = until > Date.now() ? { until: new Intl.DateTimeFormat(locale(), { weekday: 'long', hour: '2-digit', minute: '2-digit' }).format(until), email: profile.email } : null
  const reviewed = profile.failures_reviewed_at ? new Date(profile.failures_reviewed_at) : 0
  const failed = activity.filter(e => e.kind === 'failed' && Date.now() - new Date(e.at) < 7 * 86400000 && new Date(e.at) > reviewed)
  if (!failed.length) return []
  const n = failed.length
  return [{
    title: n === 1 ? t('Was it you? Someone failed to get into your account', '¿Fuiste tú? Alguien falló al entrar en tu cuenta') : t(`Was it you? ${n} failed tries to get into your account`, `¿Fuiste tú? ${n} intentos fallidos de entrar en tu cuenta`),
    detail: n === 1 ? formatDateTime(failed[0].at) : t(`The last one, ${formatDateTime(failed[0].at)}`, `El último, ${formatDateTime(failed[0].at)}`),
    yes: t('Yes, it was me', 'Sí, fui yo'),
    no: t('Not me', 'No fui yo'),
    accept: () => api('/auth/account/failures/reviewed', { method: 'POST' }),
    refuse: () => { window.location.href = '/accounts/activity'; return new Promise(() => {}) },
  }]
}
async function requests() {
  if (!props.user.modules?.includes('brain')) return []
  return (await api('/brain/api/proposals')).map(p => ({
    ...question(p),
    accept: q => api(`/brain/api/requests/${p.id}/approve`, { method: 'POST', body: { duration: q.duration } }),
    refuse: () => api(`/brain/api/proposals/${p.id}/reject`, { method: 'POST' }),
  }))
}

async function load() {
  const found = await Promise.allSettled([failures(), requests()])
  list.value = found.flatMap(r => r.value || [])
  loaded.value = true
}
async function answer(yes) {
  const q = first.value
  busy.value = true
  try {
    await (yes ? q.accept(q) : q.refuse(q))
    list.value = list.value.slice(1)
    toast(yes ? t('Done', 'Hecho') : t('Okay, not allowed', 'Vale, no se lo permito'))
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busy.value = false
  }
}
watch(list, () => emit('waiting', list.value.length > 0))
onMounted(load)
</script>

<template>
  <section v-if="locked" class="pane locked">
    <h2><Icon name="lock" :size="20" />{{ t(`Your password is locked until ${locked.until}`, `Tu contraseña está bloqueada hasta el ${locked.until}`) }}</h2>
    <p>{{ t('There were three wrong tries. Your fingerprint or face still works. To unlock it sooner, run this on the server:', 'Hubo tres intentos fallidos. Tu huella o tu cara siguen funcionando. Para desbloquearla antes, ejecuta esto en el servidor:') }}</p>
    <code>sudo tpcloud users unlock {{ locked.email }}</code>
  </section>
  <section v-if="first" class="ask" aria-live="polite">
    <h2>{{ first.title }}</h2>
    <p v-if="first.detail">{{ first.detail }}</p>
    <div>
      <a v-if="first.see" href="/brain/requests" class="yes">{{ first.see }}</a>
      <button v-else type="button" class="yes" :disabled="busy" @click="answer(true)">{{ first.yes }}</button>
      <button type="button" :disabled="busy" @click="answer(false)">{{ first.no }}</button>
      <small v-if="list.length > 1">{{ t(`and ${list.length - 1} more`, `y ${list.length - 1} más`) }}</small>
    </div>
  </section>
  <section v-else-if="loaded" class="pane calm"><Icon name="check-circle" :size="24" />{{ t('Nobody is waiting for you', 'Nadie espera tu respuesta') }}</section>
</template>

<style scoped>
.locked { padding: 18px 22px; }
.locked h2 { display: flex; align-items: center; gap: 10px; font-size: 18px; line-height: 1.25; font-weight: 600; letter-spacing: -0.012em; }
.locked h2 .icon { flex-shrink: 0; color: var(--red); }
.locked p { margin: 6px 0 10px; font-size: 15px; color: var(--label-2); }
.locked code { display: block; padding: 10px 14px; border-radius: 12px; background: var(--fill-3); font: 14px/1.4 var(--font-mono); overflow-wrap: anywhere; user-select: all; }
.ask { padding: 20px 22px; border-radius: var(--radius-card); background: var(--accent); color: var(--on-accent); }
.ask h2 { font-size: 21px; line-height: 1.2; font-weight: 600; letter-spacing: -0.015em; text-wrap: balance; overflow-wrap: anywhere; }
.ask p { margin-top: 7px; font-size: 15px; opacity: 0.88; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden; }
.ask div { display: flex; align-items: center; gap: 8px; margin-top: 16px; }
.ask button, .ask a { display: grid; place-items: center; height: 38px; padding: 0 17px; border-radius: 999px; font-size: 15px; font-weight: 600; background: color-mix(in srgb, var(--on-accent) 15%, transparent); }
.ask .yes { background: var(--on-accent); color: light-dark(var(--accent), #dbe9fb); }
.ask button:disabled { opacity: 0.5; }
.ask small { margin-left: auto; font-size: 14px; opacity: 0.8; }
.calm { display: flex; align-items: center; gap: 12px; padding: 18px 22px; font-weight: 500; }
.calm .icon { color: var(--green); }
</style>
