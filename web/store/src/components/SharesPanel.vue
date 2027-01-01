<script setup>
import { computed, onMounted, ref } from 'vue'
import { ChevronRight, Copy, FolderOpen, Link, MoreHorizontal, Pencil, Trash2 } from 'lucide-vue-next'
import Spinner from '@ui/Spinner.vue'
import { confirmDestructive, toast } from '@ui/dialog.js'
import { openMenu } from '@ui/menu.js'
import { navigate } from '../store.js'
import FileIcon from './FileIcon.vue'
import ShareSheet from './ShareSheet.vue'
import { t } from '@ui/i18n.js'

// Every link you've made, with what it allows and a way to copy, change or delete it, then the
// public links other people have listed.
const emit = defineEmits(['open'])

const shares = ref(null)
const others = ref([])
const editing = ref(null)

async function load() {
  const [mine, listed] = await Promise.all([
    fetch('/store/api/shares').then(r => (r.ok ? r.json() : [])).catch(() => []),
    fetch('/store/api/share').then(r => (r.ok ? r.json() : [])).catch(() => []),
  ])
  const own = new Set(mine.map(s => s.token))
  shares.value = mine
  others.value = listed.filter(s => !own.has(s.token))
}
onMounted(load)

const nameOf = s => s.path?.split('/').filter(Boolean).at(-1) || s.label || s.token
const sorted = computed(() => [...(shares.value || [])].sort((a, b) => nameOf(a).localeCompare(nameOf(b), ['es', 'en'])))

async function copy(s) {
  try {
    await navigator.clipboard.writeText(s.url)
    toast(t('Link copied', 'Enlace copiado'))
  } catch { toast(t('The browser didn’t let me copy it', 'El navegador no me deja copiarlo'), 'warning') }
}
function allows(s) {
  const what = s.editable ? t('They can change things', 'Pueden cambiar cosas') : t('Only to look at', 'Solo para ver')
  return [what, s.has_password && t('with a password', 'con contraseña'), s.public && t('on the public page', 'en la página pública')].filter(Boolean).join(', ')
}

function folderOf(s) {
  return s.is_file ? s.path.split('/').slice(0, -1).join('/') : s.path
}

async function remove(s) {
  const ok = await confirmDestructive(t(`Delete the link to “${nameOf(s)}”?`, `¿Eliminar el enlace de «${nameOf(s)}»?`), t('Anyone who has it won’t be able to open it any more. The files aren’t deleted.', 'Quien lo tenga dejará de poder abrirlo. Los archivos no se borran.'), t('Delete link', 'Eliminar enlace'))
  if (!ok) return
  const res = await fetch(`/store/api/shares/${s.token}`, { method: 'DELETE' })
  if (res.ok) { toast(t('Link deleted', 'Enlace eliminado')); load() }
}

function menu(s, e) {
  e.preventDefault()
  openMenu(e.currentTarget instanceof Element && e.type === 'click' ? e.currentTarget : e, [
    { label: t('Copy link', 'Copiar enlace'), icon: Copy, action: () => copy(s) },
    { label: t('Show in Files', 'Mostrar en Archivos'), icon: FolderOpen, action: () => navigate(s.location, folderOf(s)) },
    { label: t('Options…', 'Opciones…'), icon: Pencil, action: () => { editing.value = s } },
    { separator: true },
    { label: t('Stop sharing', 'Dejar de compartir'), icon: Trash2, danger: true, action: () => remove(s) },
  ])
}

function otherMenu(s, e) {
  e.preventDefault()
  openMenu(e.currentTarget instanceof Element && e.type === 'click' ? e.currentTarget : e, [
    { label: t('Open', 'Abrir'), icon: FolderOpen, action: () => openOther(s) },
    { label: t('Copy link', 'Copiar enlace'), icon: Copy, action: () => copy(s) },
  ])
}

function openOther(s) {
  emit('open', { type: 'share-link', name: s.label, token: s.token, url: s.url, share: { ...s, isOwn: false } })
}
</script>

<template>
  <section class="pane links">
    <header><h1>{{ t('Links', 'Enlaces') }}</h1><p>{{ t('What you’ve shared, and who can do what with it.', 'Lo que has compartido, y qué se puede hacer con ello.') }}</p></header>

    <div v-if="!shares" class="state"><Spinner :size="24" /></div>
    <template v-else>
      <div v-if="!shares.length" class="state">
        <Link :size="40" :stroke-width="1.6" />
        <h3>{{ t('You haven’t shared anything', 'No has compartido nada') }}</h3>
        <p>{{ t('Pick a file or a folder and press “Share”.', 'Elige un archivo o una carpeta y pulsa «Compartir».') }}</p>
      </div>
      <ul v-else>
        <li v-for="s in sorted" :key="s.token" @click="editing = s" @contextmenu="menu(s, $event)">
          <FileIcon :entry="{ type: s.is_file ? 'file' : 'directory', name: nameOf(s) }" :size="42" />
          <div><b>{{ nameOf(s) }}</b><small v-if="s.locked" class="locked">{{ t('Locked after three wrong passwords: set a new one', 'Bloqueado tras tres contraseñas incorrectas: pon una nueva') }}</small><small v-else>{{ allows(s) }}</small></div>
          <button type="button" class="btn btn-bordered" @click.stop="copy(s)"><Copy :size="17" /><span>{{ t('Copy link', 'Copiar enlace') }}</span></button>
          <button type="button" class="round" :aria-label="t('More', 'Más')" @click.stop="menu(s, $event)"><MoreHorizontal :size="19" /></button>
        </li>
      </ul>

      <template v-if="others.length">
        <h2>{{ t('Shared by others', 'Compartido por otros') }}</h2>
        <ul>
          <li v-for="s in others" :key="s.token" @click="openOther(s)" @contextmenu="otherMenu(s, $event)">
            <FileIcon :entry="{ type: s.is_file ? 'file' : 'directory', name: s.label }" :size="42" />
            <div><b>{{ s.label }}</b><small>{{ t('On the public page', 'En la página pública') }}</small></div>
            <ChevronRight :size="18" class="chevron" />
          </li>
        </ul>
      </template>
    </template>

    <ShareSheet v-if="editing" :share="editing" @close="editing = null" @changed="load" />
  </section>
</template>

<style scoped>
.links { flex: 1; min-width: 0; overflow-y: auto; padding: 24px 28px calc(28px + var(--under-nav)); }
header { margin-bottom: 18px; }
h1 { font-size: 30px; line-height: 1.12; font-weight: 600; letter-spacing: -0.025em; }
header p { margin-top: 4px; color: var(--label-2); }
h2 { margin: 30px 0 6px; font-size: 20px; font-weight: 600; letter-spacing: -0.015em; }
ul { list-style: none; margin: 0 -12px; padding: 0; }
li { display: flex; align-items: center; gap: 16px; padding: 11px 12px; border-radius: 16px; cursor: pointer; }
li:hover { background: var(--fill-4); }
li > div { flex: 1; min-width: 0; }
b { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
small { display: block; font-size: 14px; color: var(--label-2); }
.btn { min-height: 38px; gap: 8px; padding: 0 16px; font-size: 15px; }
.round { width: 38px; height: 38px; flex-shrink: 0; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.chevron { flex-shrink: 0; color: var(--label-3); }
.state { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 12vh 20px; text-align: center; color: var(--label-2); }
.state h3 { margin-top: 6px; font-size: 20px; font-weight: 600; color: var(--label); }
@media (max-width: 767px) { .links { padding: 10px 18px var(--under-nav); } .btn span { display: none; } .btn { width: 40px; padding: 0; } li { gap: 12px; } }
small.locked { color: var(--red); }
</style>
