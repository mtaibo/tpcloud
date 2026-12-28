<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import Sheet from '@ui/Sheet.vue'
import AccessEditor from '../components/AccessEditor.vue'
import { confirmDestructive, toast } from '@ui/dialog.js'
import { ago, formatDateTime } from '@ui/format.js'
import { t } from '@ui/i18n.js'

import { get, send } from '../api.js'
import { route } from '../router.js'
import { refreshStatus, state } from '../state.js'

const grants = ref([])
const loading = ref(true)
const detail = ref(null)
const activity = ref([])
const blankAccess = () => ({ allow: [], deny: [], ceiling: 'normal', write: 'append', system: false, files: [], files_write: [], files_delete: [], repos: [], albums: [], deletes: [], custody: false, grade: 'none', modules: [] })
const edit = reactive({ name: '', access: blankAccess() })
const busy = ref(false)
const creating = ref(false)
const created = ref(null)
const form = reactive({ name: '', kind: 'claude-code', access: { ...blankAccess(), allow: ['projects/**', 'topics/**', 'udc/**'] } })
const grade = ref({ configured: false, url: 'https://mcp.grade.migueltaibo.com' })
const gradeOpen = ref(false)
const gradeBusy = ref(false)
const gradeForm = reactive({ token: '', url: 'https://mcp.grade.migueltaibo.com' })

const active = computed(() => grants.value.filter(g => g.active))
const revoked = computed(() => grants.value.filter(g => !g.active).slice(0, 10))

const writeOptions = computed(() => [
  { value: 'none', label: t('Read', 'Leer') },
  { value: 'append', label: t('Add', 'Añadir') },
  { value: 'propose', label: t('Propose', 'Proponer') },
  { value: 'write', label: t('Write', 'Escribir') },
])

const KIND_ICON = { claude: 'bolt', 'claude-code': 'terminal', chatgpt: 'globe', gemini: 'globe', codex: 'terminal', cursor: 'terminal', local: 'desktop', other: 'app' }
const KIND_TINT = { claude: 'orange', 'claude-code': 'orange', chatgpt: 'green', gemini: 'blue', codex: 'gray', cursor: 'indigo', local: 'teal', other: 'purple' }

function summary(g) {
  const parts = [g.allow.includes('**') ? t('everything', 'todo') : g.allow.map(p => p.replace(/\/\*\*$/, '')).join(', ') || t('only the map', 'solo el mapa')]
  parts.push(writeOptions.value.find(o => o.value === g.write)?.label || g.write)
  if (g.ceiling === 'private') parts.push(t('private too', 'también privadas'))
  if (g.system) parts.push(t('may edit the rules', 'puede editar las reglas'))
  if (g.files?.length) parts.push(t(`files: ${g.files.join(', ')}`, `archivos: ${g.files.join(', ')}`))
  if (g.files_write?.length) parts.push(t(`upload: ${g.files_write.join(', ')}`, `subir: ${g.files_write.join(', ')}`))
  if (g.files_delete?.length) parts.push(t(`delete files: ${g.files_delete.join(', ')}`, `borrar archivos: ${g.files_delete.join(', ')}`))
  if (g.repos?.length) parts.push(t(`repos: ${g.repos.join(', ')}`, `repos: ${g.repos.join(', ')}`))
  if (g.custody) parts.push(t('custody', 'custodia'))
  if (g.grade === 'read') parts.push(t('Grade (read)', 'Grade (leer)'))
  if (g.grade === 'write') parts.push(t('Grade (edit)', 'Grade (editar)'))
  if (g.modules?.length) parts.push(t(`modules: ${g.modules.join(', ')}`, `módulos: ${g.modules.join(', ')}`))
  if (g.albums?.length) parts.push(t(`albums: ${g.albums.join(', ')}`, `álbumes: ${g.albums.join(', ')}`))
  if (g.elevations?.length) parts.push(t(`${g.elevations.length} temporary`, `${g.elevations.length} temporales`))
  return parts.join(' · ')
}
function lastUse(g) {
  return g.last_used ? ago(g.last_used * 1000) : t('never', 'nunca')
}

async function load() {
  try {
    const [g, gr] = await Promise.all([get('/grants'), get('/grade').catch(() => ({ configured: false, url: 'https://mcp.grade.migueltaibo.com' }))])
    grants.value = g
    grade.value = gr
  } finally { loading.value = false }
}

const gradeSubtitle = computed(() => {
  const gr = grade.value
  if (!gr?.configured) return t('Not connected · paste a personal token from Grade', 'Sin conectar · pega un token personal de Grade')
  const bits = []
  if (gr.study_name) bits.push(gr.study_name)
  if (gr.subjects_count) bits.push(t(`${gr.subjects_count} subjects`, `${gr.subjects_count} asignaturas`))
  if (gr.fetched_at) bits.push(t(`synced ${ago(gr.fetched_at * 1000)}`, `actualizado ${ago(gr.fetched_at * 1000)}`))
  if (gr.last_error) bits.push(t('sync warning', 'aviso de sincronización'))
  return bits.join(' · ') || gr.token_hint
})

function openGrade() {
  gradeForm.token = ''
  gradeForm.url = grade.value?.url || 'https://mcp.grade.migueltaibo.com'
  gradeOpen.value = true
}

async function saveGrade() {
  gradeBusy.value = true
  try {
    grade.value = await send('PUT', '/grade', { token: gradeForm.token.trim() || null, url: gradeForm.url.trim() || null })
    gradeForm.token = ''
    toast(grade.value.last_error ? t('Saved (sync failed: cached/retry later)', 'Guardado (falló la sincronización; reintenta luego)') : t('Grade connected', 'Grade conectado'), grade.value.last_error ? 'warning' : undefined)
    if (!grade.value.last_error) gradeOpen.value = false
  } catch (e) {
    toast(e.message, 'warning')
  } finally { gradeBusy.value = false }
}

async function syncGrade() {
  gradeBusy.value = true
  try {
    grade.value = await send('POST', '/grade/sync')
    toast(grade.value.last_error ? grade.value.last_error : t('Synced', 'Actualizado'), grade.value.last_error ? 'warning' : undefined)
  } catch (e) {
    toast(e.message, 'warning')
  } finally { gradeBusy.value = false }
}

async function disconnectGrade() {
  if (!(await confirmDestructive(t('Disconnect Grade?', '¿Desconectar Grade?'), t('The token and cached snapshot will be removed from the Brain. Grade itself isn’t touched.', 'Se borran el token y la caché del Brain. Grade no se toca.'), t('Disconnect', 'Desconectar')))) return
  await send('DELETE', '/grade')
  grade.value = { configured: false, url: 'https://mcp.grade.migueltaibo.com' }
  gradeOpen.value = false
  toast(t('Disconnected', 'Desconectado'))
}

async function open(g) {
  detail.value = g
  Object.assign(edit, { name: g.name, access: { allow: [...g.allow], deny: [...g.deny], ceiling: g.ceiling, write: g.write, system: g.system,
    files: [...(g.files || [])], files_write: [...(g.files_write || [])], files_delete: [...(g.files_delete || [])], repos: [...(g.repos || [])], albums: [...(g.albums || [])], deletes: [...(g.deletes || [])], custody: !!g.custody, grade: g.grade || 'none', modules: [...(g.modules || [])] } })
  activity.value = []
  activity.value = await get(`/activity?grant=${g.id}&limit=60`)
}

async function saveDetail() {
  busy.value = true
  try {
    await send('PATCH', `/grants/${detail.value.id}`, { name: edit.name, ...edit.access })
    toast(t('Saved', 'Guardado'))
    detail.value = null
    await load()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busy.value = false
  }
}

async function revoke(g) {
  if (!(await confirmDestructive(t(`Disconnect ${g.name}?`, `¿Desconectar ${g.name}?`), t('Its tokens stop working now. Its past changes stay in the history.', 'Sus tokens dejan de funcionar ya. Sus cambios anteriores se quedan en el historial.'), t('Disconnect', 'Desconectar')))) return
  await send('DELETE', `/grants/${g.id}`)
  detail.value = null
  toast(t('Disconnected', 'Desconectada'))
  await load()
  refreshStatus()
}

async function dropElevation(e) {
  await send('DELETE', `/elevations/${e.id}`)
  detail.value.elevations = detail.value.elevations.filter(x => x.id !== e.id)
  load()
}

function startCreate() {
  created.value = null
  Object.assign(form, { name: '', kind: 'claude-code', access: { ...blankAccess(), allow: ['projects/**', 'topics/**', 'udc/**'] } })
  creating.value = true
}

async function create() {
  busy.value = true
  try {
    const { deletes, ...access } = form.access
    const g = await send('POST', '/grants', { name: form.name.trim(), kind: form.kind, ...access })
    created.value = g
    await load()
    refreshStatus()
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    busy.value = false
  }
}

const mcpUrl = computed(() => state.status?.mcp_url || `${location.origin}/brain/mcp`)
const snippets = computed(() => {
  if (!created.value) return []
  const tok = created.value.token
  const url = mcpUrl.value
  return [
    { name: 'Claude Code', code: `claude mcp add --scope user --transport http brain ${url} --header "Authorization: Bearer ${tok}"` },
    { name: 'Codex (~/.codex/config.toml)', code: `[mcp_servers.brain]\nurl = "${url}"\nbearer_token_env_var = "BRAIN_TOKEN"\n\n# and in your shell: export BRAIN_TOKEN=${tok}` },
    { name: 'Gemini CLI (~/.gemini/settings.json)', code: `"mcpServers": {\n  "brain": { "httpUrl": "${url}", "headers": { "Authorization": "Bearer ${tok}" } }\n}` },
  ]
})

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t('Copied', 'Copiado')) } catch { /* selectable anyway */ }
}

const ACTIONS = {
  overview: ['Read the map', 'Leyó el mapa'], search: ['Searched', 'Buscó'], read: ['Read', 'Leyó'], list: ['Listed', 'Listó'],
  context: ['Read a branch', 'Leyó una rama'], remember: ['Captured', 'Capturó'], save_session: ['Saved a session', 'Guardó una sesión'],
  write: ['Wrote', 'Escribió'], propose: ['Proposed a change', 'Propuso un cambio'], request_access: ['Asked for access', 'Pidió acceso'],
  access_given: ['Was given access', 'Recibió acceso'], connect: ['Connected', 'Se conectó'],
  files_list: ['Listed files', 'Listó archivos'], files_search: ['Searched files', 'Buscó archivos'], files_read: ['Read a file', 'Leyó un archivo'],
  file_download: ['Downloaded a file', 'Descargó un archivo'],
  file_upload: ['Uploaded a file', 'Subió un archivo'], file_move: ['Moved a file', 'Movió un archivo'],
  file_delete: ['Deleted from Store', 'Borró del Store'],
  repos: ['Listed repos', 'Listó repos'], repo_read: ['Read code', 'Leyó código'], repo_search: ['Searched code', 'Buscó en el código'],
  repo_log: ['Read a repo’s history', 'Leyó el historial de un repo'], upcoming: ['Checked deadlines', 'Miró las entregas'],
  grade_read: ['Read Grade', 'Leyó Grade'], grade_write: ['Changed Grade', 'Editó Grade'], module_change: ['Changed a module', 'Cambió un módulo'],
}
const actionName = a => t(...(ACTIONS[a] || [a, a]))

onMounted(async () => {
  await load()
  if (route.query.new) startCreate()
})
</script>

<template>
  <div class="page">
    <header class="page-header head">
      <div>
        <h1 class="large-title">{{ t('Connections', 'Conexiones') }}</h1>
        <p class="subheadline secondary">{{ t('Which AI sees what, and what it may write.', 'Qué IA ve qué, y qué puede escribir.') }}</p>
      </div>
      <button type="button" class="btn btn-prominent" @click="startCreate"><Icon name="plus" :size="17" :weight="2.4" />{{ t('Connect an AI', 'Conectar una IA') }}</button>
    </header>

    <ListSection v-if="active.length" :header="t('Connected', 'Conectadas')" icons>
      <ListRow v-for="g in active" :key="g.id" :icon="KIND_ICON[g.kind] || 'app'" :tint="KIND_TINT[g.kind] || 'purple'"
        :value="lastUse(g)" class="grant" clickable chevron @click="open(g)">
        <span class="row-title">{{ g.name }}</span>
        <span class="row-subtitle small what">{{ summary(g) }}</span>
        <span class="row-subtitle small when">{{ t('Last used', 'Último uso') }}: {{ lastUse(g) }}</span>
      </ListRow>
    </ListSection>
    <ListSection v-else-if="!loading" :footer="t('Nothing connected yet. Connect Claude Code or another tool with a token, or add the MCP address as a connector in claude.ai, ChatGPT or Gemini.', 'Aún no hay nada conectado. Conecta Claude Code u otra herramienta con un token, o añade la dirección MCP como conector en claude.ai, ChatGPT o Gemini.')">
      <ListRow icon="link" tint="purple" :title="t('Connect an AI', 'Conectar una IA')" clickable chevron @click="startCreate" />
    </ListSection>

    <ListSection :header="t('Connected services', 'Servicios conectados')" :footer="t('Paste a personal token from Grade so your AIs and Brain calendar see your grades, exams and classes (control per AI inside each connection).', 'Pega un token personal de Grade para que tus IA y el calendario del Brain vean tus notas, exámenes y clases (se controla por IA dentro de cada conexión).')" icons>
      <ListRow icon="calendar" tint="indigo" title="Grade" :subtitle="gradeSubtitle"
        :value="grade.configured ? t('Connected', 'Conectado') : t('Off', 'No')" small-subtitle clickable chevron @click="openGrade" />
    </ListSection>

    <ListSection v-if="revoked.length" :header="t('Disconnected', 'Desconectadas')" icons>
      <ListRow v-for="g in revoked" :key="g.id" icon="xmark" tint="gray" :title="g.name" :subtitle="g.revoked ? formatDateTime(g.revoked * 1000) : t('Expired', 'Caducada')" small-subtitle />
    </ListSection>

    <!-- One connection -->
    <Sheet :open="!!detail" :title="detail?.name || ''" confirmable :busy="busy" @update:open="v => { if (!v) detail = null }" @confirm="saveDetail">
      <template v-if="detail">
        <p v-if="detail.client" class="footnote secondary pad">{{ t('Signed in with OAuth as', 'Conectada con OAuth como') }} «{{ detail.client.name }}»</p>
        <label class="field"><span>{{ t('Name', 'Nombre') }}</span><input v-model="edit.name" /></label>
        <AccessEditor v-model="edit.access" />

        <ListSection v-if="detail.elevations?.length" :header="t('Temporary permissions', 'Permisos temporales')" icons>
          <ListRow v-for="e in detail.elevations" :key="e.id" icon="clock" tint="orange" :title="`${e.kind}: ${e.value}`"
            :subtitle="e.expires ? t(`until ${formatDateTime(e.expires * 1000)}`, `hasta ${formatDateTime(e.expires * 1000)}`) : ''" small-subtitle>
            <template #trailing><button type="button" class="btn btn-plain small danger" @click.stop="dropElevation(e)">{{ t('Remove', 'Quitar') }}</button></template>
          </ListRow>
        </ListSection>

        <ListSection :header="t('Activity', 'Actividad')">
          <div v-if="!activity.length" class="footnote tertiary pad">{{ t('Nothing yet.', 'Nada todavía.') }}</div>
          <div v-for="a in activity" :key="a.ts + a.action" class="act">
            <span class="act-what">{{ actionName(a.action) }}</span>
            <span class="act-detail">{{ a.paths?.length ? a.paths.slice(0, 3).join(', ') + (a.paths.length > 3 ? ` +${a.paths.length - 3}` : '') : a.detail }}</span>
            <span class="act-when">{{ ago(a.ts * 1000) }}</span>
          </div>
        </ListSection>

        <ListSection>
          <ListRow :title="t('Disconnect', 'Desconectar')" destructive centered clickable @click="revoke(detail)" />
        </ListSection>
      </template>
    </Sheet>

    <!-- A new connection -->
    <Sheet v-model:open="creating" :title="created ? t('Connected', 'Conectada') : t('Connect an AI', 'Conectar una IA')"
      :confirmable="!created" :can-confirm="!!form.name.trim()" :busy="busy" @confirm="create">
      <template v-if="!created">
        <p class="footnote secondary pad">{{ t('For tools that take a token: Claude Code, Codex, Gemini CLI, local models. Apps like claude.ai or ChatGPT only need the MCP address: they sign in and you choose there.', 'Para herramientas que usan un token: Claude Code, Codex, Gemini CLI, modelos locales. Apps como claude.ai o ChatGPT solo necesitan la dirección MCP: inician sesión y eliges ahí.') }}</p>
        <label class="field"><span>{{ t('Name', 'Nombre') }}</span><input v-model="form.name" :placeholder="t('Claude Code on the Mac', 'Claude Code en el Mac')" /></label>
        <label class="field"><span>{{ t('Kind', 'Tipo') }}</span>
          <select v-model="form.kind"><option value="claude-code">Claude Code</option><option value="codex">Codex</option><option value="gemini">Gemini CLI</option><option value="cursor">Cursor</option><option value="local">{{ t('Local model', 'Modelo local') }}</option><option value="other">{{ t('Other', 'Otra') }}</option></select></label>
        <AccessEditor v-model="form.access" />
      </template>
      <template v-else>
        <p class="callout pad">{{ t('Copy the token now: it isn’t shown again. Whoever has it gets this access, so keep it like a password.', 'Copia el token ahora: no se vuelve a mostrar. Quien lo tenga obtiene este acceso, así que guárdalo como una contraseña.') }}</p>
        <div class="code"><div class="code-head"><span>{{ t('Address', 'Dirección') }}</span><button type="button" class="btn btn-plain small" @click="copy(mcpUrl)">{{ t('Copy', 'Copiar') }}</button></div><pre>{{ mcpUrl }}</pre></div>
        <div class="code"><div class="code-head"><span>Token</span><button type="button" class="btn btn-plain small" @click="copy(created.token)">{{ t('Copy', 'Copiar') }}</button></div><pre>{{ created.token }}</pre></div>
        <div v-for="s in snippets" :key="s.name" class="code"><div class="code-head"><span>{{ s.name }}</span><button type="button" class="btn btn-plain small" @click="copy(s.code)">{{ t('Copy', 'Copiar') }}</button></div><pre>{{ s.code }}</pre></div>
      </template>
    </Sheet>

    <!-- Grade integration -->
    <Sheet v-model:open="gradeOpen" title="Grade" confirmable :can-confirm="!!gradeForm.token.trim() || grade.configured" :busy="gradeBusy" @confirm="saveGrade">
      <p class="footnote secondary pad">{{ t('In Grade → Cuenta → Datos → Conectar con IA → Avanzado → Crear token personal, create a token named «Brain» and paste it here. It is stored server-side and never shown to AIs.', 'En Grade → Cuenta → Datos → Conectar con IA → Avanzado → Crear token personal, crea un token llamado «Brain» y pégalo aquí. Se guarda en el servidor y nunca se muestra a las IA.') }}</p>
      <div v-if="grade.configured" class="grade-meta">
        <p v-if="grade.study_name"><b>{{ grade.study_name }}</b><span v-if="grade.institution" class="secondary"> · {{ grade.institution }}</span></p>
        <p class="footnote secondary">
          {{ t('Token', 'Token') }}: <code>{{ grade.token_hint }}</code>
          <template v-if="grade.fetched_at"> · {{ t('synced', 'actualizado') }} {{ ago(grade.fetched_at * 1000) }}</template>
          <template v-if="grade.pending_count"> · {{ grade.pending_count }} {{ t('pending sync to Grade', 'pendientes de aplicar en Grade') }}</template>
        </p>
        <p v-if="grade.last_error" class="callout danger">{{ grade.last_error }}</p>
        <div class="grade-actions">
          <button type="button" class="btn btn-glass small" :disabled="gradeBusy" @click="syncGrade"><Icon name="refresh" :size="14" />{{ t('Refresh now', 'Actualizar ahora') }}</button>
        </div>
      </div>
      <label class="field">
        <span>{{ grade.configured ? t('Replace personal token (optional)', 'Cambiar token personal (opcional)') : t('Personal token', 'Token personal') }}</span>
        <input v-model="gradeForm.token" type="password" autocomplete="off" placeholder="grt_…" />
      </label>
      <label class="field">
        <span>{{ t('Worker address', 'Dirección del Worker') }}</span>
        <input v-model="gradeForm.url" placeholder="https://mcp.grade.migueltaibo.com" />
      </label>
      <ListSection v-if="grade.configured">
        <ListRow :title="t('Disconnect Grade', 'Desconectar Grade')" destructive centered clickable @click="disconnectGrade" />
      </ListSection>
    </Sheet>
  </div>
</template>

<style scoped>
.head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.head .btn { gap: 6px; height: 40px; padding: 0 18px; font-size: 15px; }
.pad { padding: 0 4px 12px; }
div.pad { padding: 14px 20px; }
.field { display: flex; flex-direction: column; gap: 7px; margin: 0 0 16px; }
.field > span { font-size: 13px; font-weight: 600; color: var(--label-2); padding: 0 4px; }
.field input, .field textarea, .field select { width: 100%; padding: 10px 13px; border: 0; border-radius: 12px; background: var(--cell); font: inherit; font-size: 15px; color: var(--label); outline: none; box-shadow: 0 0 0 0.5px var(--separator); }
.field textarea { font: 13.5px/1.45 ui-monospace, "SF Mono", Menlo, monospace; resize: vertical; }
.field .footnote { padding: 0 4px; }
.row-toggle { flex-direction: row; align-items: center; justify-content: space-between; }
.btn.small { height: 28px; padding: 0 10px; font-size: 13px; }
.act { display: grid; grid-template-columns: auto 1fr auto; gap: 10px; align-items: baseline; padding: 9px 16px; border-bottom: 0.5px solid var(--separator); font-size: 13px; }
.act:last-child { border-bottom: 0; }
.act-what { font-weight: 600; white-space: nowrap; }
.act-detail { color: var(--label-2); min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.act-when { color: var(--label-3); white-space: nowrap; font-size: 12px; }
.code { margin: 0 0 12px; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); overflow: hidden; }
.code-head { display: flex; align-items: center; justify-content: space-between; padding: 6px 8px 0 14px; font-size: 12.5px; font-weight: 600; color: var(--label-2); }
.code pre { margin: 0; padding: 6px 14px 12px; white-space: pre-wrap; word-break: break-all; font: 12.5px/1.45 ui-monospace, "SF Mono", Menlo, monospace; color: var(--label); user-select: all; }
.grade-meta { margin: 0 0 16px; padding: 12px 14px; border-radius: 14px; background: var(--cell); box-shadow: 0 0 0 0.5px var(--separator); display: flex; flex-direction: column; gap: 6px; }
.grade-meta p { margin: 0; }
.grade-actions { display: flex; gap: 8px; margin-top: 4px; }
.when { display: none; }
@media (max-width: 767px) {
  /* The last use goes under the name: beside it, it leaves no room for what the AI sees. */
  .grant > :deep(.row-value) { display: none; }
  .when { display: block; color: var(--label-3); }
  .what { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .act { grid-template-columns: 1fr auto; gap: 2px 10px; }
  .act-detail { grid-column: 1 / -1; grid-row: 2; }
}
</style>
