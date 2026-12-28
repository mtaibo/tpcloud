<script setup>
import { computed, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import Spinner from '@ui/Spinner.vue'
import { confirmDestructive, prompt, toast } from '@ui/dialog.js'
import { ago } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'

// What the brain reaches live besides its notes: the owner's Store files and their git repos.
const s = ref(null)
const busy = ref('')
const browsing = ref(null) // { repo, path, data }
const tokenInput = ref('')

async function load() { s.value = await get('/sources') }

async function saveToken() {
  await send('PUT', '/sources/github-token', { token: tokenInput.value.trim() || null })
  tokenInput.value = ''
  toast(t('Saved', 'Guardado'))
  load()
}

async function removeToken() {
  if (!(await confirmDestructive(t('Remove the GitHub token?', '¿Quitar el token de GitHub?'), t('Private repos stop updating.', 'Los repos privados dejarán de actualizarse.'), t('Remove', 'Quitar')))) return
  await send('PUT', '/sources/github-token', { token: null })
  load()
}

async function addRepo() {
  const name = await prompt({ title: t('Add a repo', 'Añadir un repo'), message: t('owner/name, like mtaibo/udc-so', 'propietario/nombre, como mtaibo/udc-so'), placeholder: 'mtaibo/udc-so', confirm: t('Add', 'Añadir') })
  if (!name) return
  try {
    await send('POST', '/sources/repos', { name: name.trim() })
    toast(t('Added: mirroring it now', 'Añadido: copiándolo ahora'))
    setTimeout(load, 2500)
    load()
  } catch (e) { toast(e.message, 'warning') }
}

async function discover() {
  busy.value = 'discover'
  try {
    const r = await send('POST', '/sources/discover')
    toast(t(`${r.added.length} new repos`, `${r.added.length} repos nuevos`))
    load()
    for (const n of r.added) send('POST', `/sources/repos/${n}/refresh`).then(load).catch(() => {})
  } catch (e) { toast(e.message, 'warning') } finally { busy.value = '' }
}

async function refresh(r) {
  busy.value = r.name
  try { await send('POST', `/sources/repos/${r.name}/refresh`); await load() } finally { busy.value = '' }
}

async function remove(r) {
  if (!(await confirmDestructive(t(`Stop mirroring ${r.name}?`, `¿Dejar de copiar ${r.name}?`), t('Its mirror here is deleted; the repo itself is untouched.', 'Se borra su copia aquí; el repo no se toca.'), t('Remove', 'Quitar')))) return
  await send('DELETE', `/sources/repos/${r.name}`)
  load()
}

async function browse(repo, path = '') {
  browsing.value = { repo, path, data: null, log: null }
  try {
    const [data, log] = await Promise.all([get(`/repos/${repo}/browse?path=${encodeURIComponent(path)}`), path ? Promise.resolve(null) : get(`/repos/${repo}/log?limit=12`)])
    browsing.value = { repo, path, data, log: log || browsing.value?.log }
  } catch (e) { toast(e.message, 'warning'); browsing.value = null }
}
const crumbs = computed(() => {
  if (!browsing.value) return []
  const parts = browsing.value.path ? browsing.value.path.split('/') : []
  return parts.map((p, i) => ({ name: p, path: parts.slice(0, i + 1).join('/') }))
})

onMounted(load)
</script>

<template>
  <div class="page">
    <header class="page-header">
      <h1 class="large-title">{{ t('Sources', 'Fuentes') }}</h1>
      <p class="subheadline secondary">{{ t('What the brain reads live besides its notes: your files and your code. Each AI only reaches what its connection allows.', 'Lo que el cerebro lee en vivo además de sus notas: tus archivos y tu código. Cada IA solo llega a lo que su conexión permite.') }}</p>
    </header>
    <div v-if="!s" class="centre"><Spinner /></div>
    <template v-else>
      <ListSection :header="t('Files', 'Archivos')" :footer="t('Your Store: statements, PDFs, notes from class. Give an AI folders in Connections (e.g. UDC/**).', 'Tu Store: enunciados, PDFs, apuntes. Dale carpetas a una IA en Conexiones (p. ej. UDC/**).')" icons>
        <ListRow icon="folder" :tint="s.files ? 'blue' : 'gray'" :title="s.files ? t('Store is connected', 'Store está conectado') : t('Store isn’t on', 'Store no está activo')"
          :subtitle="s.files ? t('PDFs and text files are read as text when an AI asks.', 'Los PDF y textos se leen como texto cuando una IA lo pide.') : ''" />
      </ListSection>

      <ListSection :header="t('GitHub', 'GitHub')" :footer="t('Public repos need nothing. For private ones, make a fine-grained token on GitHub with read-only «Contents» for your repos, and paste it here. It never leaves the server.', 'Los repos públicos no necesitan nada. Para los privados, crea en GitHub un token de grano fino con «Contents» solo lectura para tus repos y pégalo aquí. Nunca sale del servidor.')" icons>
        <ListRow v-if="s.github_token" icon="key" tint="green" :title="t('Token saved', 'Token guardado')" clickable @click="removeToken">
          <template #trailing><span class="danger small-link">{{ t('Remove', 'Quitar') }}</span></template>
        </ListRow>
        <div v-else class="token-row">
          <input v-model="tokenInput" type="password" placeholder="github_pat_…" autocomplete="off" />
          <button type="button" class="btn btn-prominent small" :disabled="!tokenInput.trim()" @click="saveToken">{{ t('Save', 'Guardar') }}</button>
        </div>
      </ListSection>

      <div class="repo-head">
        <h2 class="section-title">{{ t('Repos', 'Repos') }} <em>{{ s.repos.length }}</em></h2>
        <button v-if="s.github_token" type="button" class="btn btn-glass small" :disabled="busy === 'discover'" @click="discover">{{ t('Add all mine', 'Añadir todos los míos') }}</button>
        <button type="button" class="btn btn-glass small" @click="addRepo"><Icon name="plus" :size="15" />{{ t('Add', 'Añadir') }}</button>
      </div>
      <ListSection icons>
        <ListRow v-for="r in s.repos" :key="r.name" :icon="r.last_error ? 'warning' : 'terminal'" :tint="r.last_error ? 'orange' : r.head ? 'indigo' : 'gray'"
          :title="r.name" small-subtitle clickable chevron
          :subtitle="r.last_error ? r.last_error : r.head ? `${r.branch || ''} · ${r.head.slice(0, 8)} · ${t('updated', 'actualizado')} ${ago(r.last_fetch * 1000)}` : t('Mirroring…', 'Copiando…')"
          @click="r.head && browse(r.name)">
          <template #trailing>
            <span class="actions" @click.stop>
              <button type="button" class="icon-btn" :title="t('Update now', 'Actualizar ahora')" @click="refresh(r)"><Spinner v-if="busy === r.name" :size="14" /><Icon v-else name="refresh" :size="15" /></button>
              <button type="button" class="icon-btn" :title="t('Remove', 'Quitar')" @click="remove(r)"><Icon name="trash" :size="15" /></button>
            </span>
          </template>
        </ListRow>
        <div v-if="!s.repos.length" class="empty-row">{{ t('No repos yet.', 'Aún no hay repos.') }}</div>
      </ListSection>

      <section v-if="browsing" class="browser card">
        <header>
          <button type="button" class="crumb" @click="browse(browsing.repo)"><Icon name="terminal" :size="14" />{{ browsing.repo }}</button>
          <template v-for="c in crumbs" :key="c.path"><span class="sep">/</span><button type="button" class="crumb" @click="browse(browsing.repo, c.path)">{{ c.name }}</button></template>
          <button type="button" class="icon-btn close" @click="browsing = null"><Icon name="xmark" :size="15" /></button>
        </header>
        <div v-if="!browsing.data" class="centre"><Spinner /></div>
        <ul v-else-if="browsing.data.kind === 'dir'" class="entries">
          <li v-for="e in browsing.data.entries" :key="e.name">
            <button type="button" @click="browse(browsing.repo, (browsing.path ? browsing.path + '/' : '') + e.name)">
              <Icon :name="e.type === 'dir' ? 'folder' : 'pages'" :size="15" :class="e.type === 'dir' ? 'tint' : 'tertiary'" />{{ e.name }}
            </button>
          </li>
        </ul>
        <pre v-else class="code">{{ browsing.data.text ?? t('(binary file)', '(fichero binario)') }}</pre>
        <ol v-if="browsing.log && !browsing.path" class="log">
          <li v-for="c in browsing.log" :key="c.commit"><span class="mono">{{ c.commit.slice(0, 7) }}</span> {{ c.message }} <em>{{ c.date }}</em></li>
        </ol>
      </section>
    </template>
  </div>
</template>

<style scoped>
.centre { display: grid; place-items: center; padding: 40px; }
.token-row { display: flex; gap: 10px; padding: 10px 14px; }
.token-row input { flex: 1; min-width: 0; padding: 9px 12px; border: 0; border-radius: 10px; background: var(--fill-4); font: 14px ui-monospace, Menlo, monospace; color: var(--label); outline: none; }
.btn.small { height: 32px; padding: 0 13px; font-size: 14px; gap: 5px; }
.small-link { font-size: 14px; }
.repo-head { display: flex; align-items: center; gap: 8px; margin: 6px 4px 8px; }
.section-title { flex: 1; font-size: 20px; font-weight: 700; }
.section-title em { font-style: normal; color: var(--label-3); font-weight: 500; }
.actions { display: flex; gap: 2px; }
.actions .icon-btn { width: 30px; height: 30px; }
.empty-row { padding: 14px 16px; color: var(--label-3); font-size: 14px; }
.browser { margin-top: 18px; background: var(--cell); border-radius: 22px; padding: 12px 14px; }
.browser header { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; padding-bottom: 8px; border-bottom: 0.5px solid var(--separator); }
.crumb { display: inline-flex; align-items: center; gap: 5px; padding: 3px 6px; border-radius: 6px; font-size: 13.5px; color: var(--label); font-weight: 500; }
.crumb:hover { background: var(--fill-4); }
.sep { color: var(--label-3); }
.close { margin-left: auto; width: 28px; height: 28px; }
.entries { list-style: none; margin: 6px 0 0; padding: 0; columns: 2 220px; }
.entries button { display: flex; align-items: center; gap: 8px; width: 100%; padding: 5px 6px; border-radius: 7px; font-size: 13.5px; color: var(--label); text-align: left; }
.entries button:hover { background: var(--fill-4); }
.code { margin-top: 8px; max-height: 60vh; overflow: auto; padding: 12px; border-radius: 12px; background: var(--fill-4); font: 12.5px/1.5 ui-monospace, "SF Mono", Menlo, monospace; white-space: pre; }
.log { list-style: none; margin: 10px 0 0; padding: 8px 0 0; border-top: 0.5px solid var(--separator); font-size: 13px; }
.log li { padding: 3px 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.log .mono { color: var(--accent); font-size: 12px; }
.log em { font-style: normal; color: var(--label-3); font-size: 12px; }

@media (max-width: 767px) {
  .section-title { white-space: nowrap; }
  .repo-head { margin-top: 0; }
  .actions .icon-btn { width: 38px; height: 38px; }
  .entries { columns: 1; }
  .entries button { min-height: 44px; font-size: 16px; }
}
@media (max-width: 360px) { .repo-head { flex-wrap: wrap; } .section-title { flex-basis: 100%; } }
</style>
