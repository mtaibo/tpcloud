<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Copy, Link, Share } from 'lucide-vue-next'
import Sheet from '@ui/Sheet.vue'
import Spinner from '@ui/Spinner.vue'
import Toggle from '@ui/Toggle.vue'
import PasswordInput from '@ui/PasswordInput.vue'
import { api } from '@ui/api.js'
import { confirmDestructive, toast } from '@ui/dialog.js'
import FileIcon from './FileIcon.vue'
import { t } from '@ui/i18n.js'
import { apiError } from '../apiErrors.js'

// Sharing is one button: it makes the link and copies it. Everything else is optional, and can be
// changed later from here too. Opened with `entry` from a folder, or `share` from the links.
const props = defineProps({
  entry: { type: Object, default: null },
  share: { type: Object, default: null },
  location: String,
  currentPath: String,
})
const emit = defineEmits(['close', 'changed'])

const open = ref(true)
const loading = ref(!props.share)
const existing = ref(props.share)
const busy = ref(false)
const error = ref('')

const editable = ref(false)
const usePassword = ref(false)
const password = ref('')
const isPublic = ref(false)
const ownAddress = ref(false)
const slug = ref('')

const name = computed(() => props.entry?.name || existing.value?.path.split('/').filter(Boolean).at(-1) || existing.value?.label || '')
const isFolder = computed(() => (props.entry ? props.entry.type === 'directory' : !existing.value?.is_file))
const path = computed(() => (props.currentPath ? `${props.currentPath}/${props.entry.name}` : props.entry?.name))
const url = computed(() => existing.value?.url || (existing.value ? `${window.location.origin}/share/${existing.value.token}` : ''))
const says = computed(() => {
  const who = usePassword.value ? t('Anyone with the link and the password', 'Quien tenga el enlace y la contraseña') : t('Anyone with the link', 'Quien tenga el enlace')
  return editable.value && isFolder.value ? t(`${who} can see it, and add, change and delete what’s inside.`, `${who} podrá verlo, y también añadir, cambiar y borrar lo que hay dentro.`) : t(`${who} can see it.`, `${who} podrá verlo.`)
})

function fill(s) {
  editable.value = s.editable
  isPublic.value = s.public
  usePassword.value = s.has_password
  password.value = ''
}
onMounted(async () => {
  if (!existing.value) {
    existing.value = await api(`/store/api/shares?${new URLSearchParams({ path: path.value, location: props.location })}`).then(l => l[0] ?? null, () => null)
    slug.value = name.value.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9-]+/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '')
  }
  if (existing.value) fill(existing.value)
  loading.value = false
})
watch(usePassword, on => { if (!on) password.value = '' })

const dirty = computed(() => {
  const s = existing.value
  return Boolean(s) && (editable.value !== s.editable || isPublic.value !== s.public || usePassword.value !== s.has_password || Boolean(password.value))
})
const ready = computed(() => {
  if (usePassword.value && !existing.value?.has_password && !password.value) return false
  return existing.value ? true : !ownAddress.value || Boolean(slug.value)
})

async function copy(done = t('Link copied', 'Enlace copiado')) {
  try {
    await navigator.clipboard.writeText(url.value)
    toast(done)
  } catch {
    toast(t('The link is ready, but the browser didn’t let me copy it', 'El enlace está listo, pero el navegador no me deja copiarlo'), 'warning')
  }
}

// Making a link, or letting people do more with it, asks for a recent sign-in: api() handles it.
async function go() {
  busy.value = true
  error.value = ''
  try {
    if (!existing.value) {
      existing.value = await api('/store/api/shares', { method: 'POST', body: {
        location: props.location,
        path: path.value,
        hidden: !ownAddress.value,
        slug: ownAddress.value ? slug.value : undefined,
        password: password.value || undefined,
        editable: editable.value,
        public: isPublic.value,
      } })
      await copy(t('Link created and copied', 'Enlace creado y copiado'))
    } else {
      existing.value = await api(`/store/api/shares/${existing.value.token}`, { method: 'PATCH', body: {
        editable: editable.value,
        public: isPublic.value,
        clear_password: !usePassword.value && existing.value.has_password,
        password: password.value || undefined,
      } })
      toast(t('Link updated', 'Enlace actualizado'))
    }
    fill(existing.value)
    emit('changed')
  } catch (e) {
    error.value = apiError(e.message) || e.message
  } finally {
    busy.value = false
  }
}

async function remove() {
  const ok = await confirmDestructive(t('Stop sharing it?', '¿Dejar de compartirlo?'), t('The link stops working for everyone who has it. The files aren’t deleted.', 'El enlace dejará de funcionar para quien lo tenga. Los archivos no se borran.'), t('Stop sharing', 'Dejar de compartir'))
  if (!ok) return
  try {
    await api(`/store/api/shares/${existing.value.token}`, { method: 'DELETE' })
    toast(t('No longer shared', 'Ya no está compartido'))
    emit('changed')
    open.value = false
    emit('close')
  } catch (e) { error.value = e.message }
}

const canShare = typeof navigator.share === 'function'
async function shareNative() {
  try { await navigator.share({ title: name.value, url: url.value }) } catch { /* cancelled */ }
}
</script>

<template>
  <Sheet v-model:open="open" :title="t('Share', 'Compartir')" @close="emit('close')">
    <div class="what">
      <FileIcon :entry="entry || { type: isFolder ? 'directory' : 'file', name }" :size="52" />
      <div><h3>{{ name }}</h3><p>{{ says }}</p></div>
    </div>

    <div v-if="loading" class="loading"><Spinner :size="22" /></div>
    <template v-else>
      <p v-if="existing" class="url">{{ url }}</p>
      <div class="main">
        <button v-if="existing && dirty" type="button" class="btn btn-prominent" :disabled="busy || !ready" @click="go">{{ t('Save changes', 'Guardar cambios') }}</button>
        <button v-else-if="existing" type="button" class="btn btn-prominent" @click="copy()"><Copy :size="19" />{{ t('Copy link', 'Copiar enlace') }}</button>
        <button v-else type="button" class="btn btn-prominent" :disabled="busy || !ready" @click="go"><Link :size="19" />{{ t('Create and copy link', 'Crear y copiar enlace') }}</button>
        <button v-if="existing && canShare" type="button" class="btn btn-bordered" :aria-label="t('Send', 'Enviar')" @click="shareNative"><Share :size="19" /></button>
      </div>
      <p v-if="existing?.locked" class="err">{{ t('Three wrong passwords locked this link: nobody can open it until you set a new one here.', 'Tres contraseñas incorrectas han bloqueado este enlace: nadie puede abrirlo hasta que pongas una nueva aquí.') }}</p>
      <p v-if="error" class="err">{{ error }}</p>

      <label v-if="isFolder" class="opt"><span>{{ t('They can add and change things', 'Pueden añadir y cambiar cosas') }}</span><Toggle v-model="editable" :label="t('They can add and change things', 'Pueden añadir y cambiar cosas')" /></label>
      <label class="opt"><span>{{ t('Ask for a password', 'Pedir contraseña') }}</span><Toggle v-model="usePassword" :label="t('Ask for a password', 'Pedir contraseña')" /></label>
      <div v-if="usePassword" class="field slug"><PasswordInput v-model="password" :placeholder="existing?.has_password && !existing.locked ? t('New password (optional)', 'Contraseña nueva (opcional)') : t('Password', 'Contraseña')" autocomplete="new-password" :aria-label="t('Password', 'Contraseña')" /></div>
      <label class="opt"><span>{{ t('List it on the public page', 'Mostrarlo en la página pública') }}<small>{{ t('Anybody can find it there, without the link', 'Cualquiera lo encontrará allí, sin el enlace') }}</small></span><Toggle v-model="isPublic" :label="t('List it on the public page', 'Mostrarlo en la página pública')" /></label>
      <template v-if="!existing">
        <label class="opt"><span>{{ t('Choose its address', 'Elegir la dirección') }}<small>{{ t('Easier to say, and easier to guess', 'Más fácil de dictar, y de adivinar') }}</small></span><Toggle v-model="ownAddress" :label="t('Choose its address', 'Elegir la dirección')" /></label>
        <div v-if="ownAddress" class="field slug"><span>/share/</span><input v-model="slug" spellcheck="false" autocomplete="off" :aria-label="t('Address', 'Dirección')" /></div>
      </template>
      <button v-else type="button" class="stop" @click="remove">{{ t('Stop sharing', 'Dejar de compartir') }}</button>
    </template>
  </Sheet>
</template>

<style scoped>
.what { display: flex; align-items: center; gap: 16px; margin-bottom: 20px; }
.what h3 { font-size: 20px; line-height: 1.25; font-weight: 600; letter-spacing: -0.015em; overflow-wrap: anywhere; }
.what p { margin-top: 3px; font-size: 15px; color: var(--label-2); }
.loading { display: grid; place-items: center; padding: 30px; }
.url { margin-bottom: 12px; padding: 12px 16px; border-radius: 14px; background: var(--fill-3); font-size: 15px; color: var(--label-2); overflow-wrap: anywhere; user-select: all; }
.main { display: flex; gap: 8px; margin-bottom: 10px; }
.main .btn { min-height: 52px; gap: 10px; }
.main .btn-prominent { flex: 1; }
.err { margin: 6px 0; color: var(--red); }
.opt { display: flex; align-items: center; gap: 16px; padding: 13px 2px; cursor: pointer; }
.opt + .opt, .field + .opt { border-top: 1px solid var(--separator); }
.opt > span:first-child { flex: 1; }
.opt small { display: block; font-size: 14px; color: var(--label-2); }
.field { display: flex; align-items: center; width: 100%; height: 46px; margin-bottom: 12px; padding: 0 16px; border-radius: 14px; background: var(--fill-3); }
.slug span { color: var(--label-2); }
.slug :deep(input) { flex: 1; min-width: 0; padding: 0; border: 0; outline: 0; background: none; }
.stop { width: 100%; margin-top: 8px; padding: 13px; border-radius: 999px; font-weight: 500; color: var(--red); }
.stop:hover { background: var(--fill-3); }
</style>
