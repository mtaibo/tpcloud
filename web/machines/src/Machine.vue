<script setup>
import { computed } from 'vue'
import Icon from '@ui/Icon.vue'
import ListRow from '@ui/ListRow.vue'
import ListSection from '@ui/ListSection.vue'
import { ago } from '@ui/format.js'
import { lang, locale, t } from '@ui/i18n.js'
import { heat, isLive, modeName, share, stateName, stateSince, stateTint, troubles, uses } from '@ui/machines.js'
import Meter from './Meter.vue'

// One machine: its state, who's using it and how it's doing.
const props = defineProps({ machine: { type: Object, required: true } })
defineEmits(['rename', 'remove'])

const r = computed(() => props.machine.report)
const live = computed(() => isLive(props.machine))

const number = (v, digits = 0) => new Intl.NumberFormat(locale(), { maximumFractionDigits: digits }).format(v)
const pct = v => `${number(v)}${lang.value === 'es' ? ' ' : ''}%`
const gb = (v, digits = 0) => number(v / 1024 ** 3, digits)
const of = (part, digits) => t(`${gb(part.used, digits)} of ${gb(part.total, digits)} GB`, `${gb(part.used, digits)} de ${gb(part.total, digits)} GB`)
const degrees = v => (v == null ? '' : `${number(v)} °C`)
const join = (...parts) => parts.filter(Boolean).join(' · ')
function rate(v) {
  if (v == null) return '–'
  return v >= 1024 ** 2 ? `${number(v / 1024 ** 2, 1)} MB/s` : `${number(v / 1024)} KB/s`
}
const memory = v => (v >= 1024 ** 3 ? `${gb(v, 1)} GB` : `${number(v / 1024 ** 2)} MB`)

const mode = computed(() => {
  const m = r.value?.mode
  if (!live.value || !m) return null
  return { name: modeName(props.machine), user: m.user, since: m.since ? ago(m.since * 1000) : '' }
})
const diskName = d => (d.mount === '/' ? t('System', 'Sistema') : d.name || d.mount)
</script>

<template>
  <header>
    <h1>{{ machine.name }}</h1>
    <p class="state">
      <i class="dot" :style="{ background: `var(--${stateTint(machine)})` }" />
      <span>{{ stateName(machine) }}</span>
      <span class="secondary">{{ stateSince(machine) }}</span>
    </p>
  </header>

  <p v-for="text in troubles(machine)" :key="text" class="trouble"><Icon name="warning" :size="20" />{{ text }}</p>

  <p v-if="machine.state === 'lost'" class="note secondary">
    {{ t('It stopped answering without saying goodbye: a power cut, or no network.', 'Dejó de responder sin despedirse: un corte de luz, o sin red.') }}
  </p>
  <p v-if="machine.state === 'silent'" class="note secondary">
    {{ t('It’s on, but the program that reports from it has stopped.', 'Está encendido, pero el programa que informa desde él se ha parado.') }}
  </p>

  <ListSection v-if="mode || uses(machine).length" icons :header="t('Now', 'Ahora')">
    <ListRow
      v-if="mode"
      :icon="r.mode.name === 'remote' ? 'network' : 'desktop'"
          :title="mode.name" :subtitle="join(mode.user, mode.since)" small-subtitle
    />
    <ListRow v-for="u in uses(machine)" :key="u.text" :icon="u.icon" tint="gray" :title="u.text" :subtitle="u.icon === 'terminal' ? [...new Set(r.use.ssh)].join(', ') : ''" small-subtitle />
  </ListSection>

  <template v-if="r">
    <p v-if="!live && machine.seen" class="note secondary">
      {{ t(`What it last said, ${ago(machine.seen * 1000)}:`, `Lo último que dijo, ${ago(machine.seen * 1000)}:`) }}
    </p>

    <div class="parts">
    <ListSection :class="{ past: !live }" :header="t('Performance', 'Rendimiento')">
      <div class="meters">
        <Meter v-if="r.cpu" :label="t('Processor', 'Procesador')" :value="pct(r.cpu.load ?? 0)" :percent="r.cpu.load ?? 0">
          <b v-if="r.cpu.temp != null" :class="heat(r.cpu.temp)">{{ degrees(r.cpu.temp) }}</b>{{ r.cpu.temp != null && r.cpu.name ? ' · ' : '' }}{{ r.cpu.name }}
        </Meter>
        <Meter v-if="r.gpu" :label="t('Graphics', 'Gráfica')" :value="pct(r.gpu.load ?? 0)" :percent="r.gpu.load ?? 0">
          <b v-if="r.gpu.temp != null" :class="heat(r.gpu.temp, 'gpu')">{{ degrees(r.gpu.temp) }}</b>{{ r.gpu.temp != null ? ' · ' : '' }}{{ join(r.gpu.watts != null && `${number(r.gpu.watts)} W`, r.gpu.name) }}
        </Meter>
        <Meter v-if="r.memory" :label="t('Memory', 'Memoria')" :value="of(r.memory, 1)" :percent="share(r.memory)" />
        <Meter v-if="r.gpu?.total" :label="t('Graphics memory', 'Memoria gráfica')" :value="of(r.gpu, 1)" :percent="share(r.gpu)" />
        <Meter v-if="r.battery" :label="t('Battery', 'Batería')" :value="pct(r.battery.level)" :percent="r.battery.level" :tint="r.battery.level <= 20 ? 'red' : 'green'" :detail="r.battery.charging ? t('Charging', 'Cargando') : ''" />
      </div>
    </ListSection>

    <ListSection v-if="r.disks.length" :class="{ past: !live }" :header="t('Disks', 'Discos')">
      <div class="meters">
        <Meter v-for="d in r.disks" :key="d.mount" :label="diskName(d)" :value="of(d)" :percent="share(d)" :detail="d.mount" />
      </div>
    </ListSection>

    <ListSection v-if="live && r.processes.length" :header="t('Using it most', 'Lo que más consume')">
      <div v-for="p in r.processes" :key="p.name" class="row no-icon process">
        <span class="row-body"><span class="row-title">{{ p.name }}<span v-if="p.count > 1" class="secondary"> ×{{ p.count }}</span></span></span>
        <span class="figure secondary">{{ pct(p.cpu) }}</span>
        <span class="figure wide secondary">{{ memory(p.memory) }}</span>
      </div>
    </ListSection>

    <ListSection :header="t('Details', 'Detalles')">
      <ListRow v-if="r.os" :title="t('System', 'Sistema')" :value="r.os" />
      <ListRow v-if="live && r.network" :title="t('Network', 'Red')" :value="`↓ ${rate(r.network.down)}  ↑ ${rate(r.network.up)}`" />
      <ListRow v-if="r.network?.ip" :title="t('Address at home', 'Dirección en casa')" :value="r.network.ip" />
      <ListRow v-if="r.network?.tailscale" title="Tailscale" :value="r.network.tailscale" />
      <ListRow title="TPCloud" :value="r.version" />
    </ListSection>
    </div>
  </template>

  <ListSection v-if="!machine.host">
    <ListRow :title="t('Rename', 'Cambiar nombre')" clickable accent @click="$emit('rename')" />
    <ListRow :title="t('Remove', 'Quitar')" clickable destructive @click="$emit('remove')" />
  </ListSection>
</template>

<style scoped>
header { margin-bottom: 22px; }
h1 { font-size: 34px; line-height: 1.1; font-weight: 600; letter-spacing: -0.03em; overflow-wrap: anywhere; }
.parts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); gap: 0 20px; align-items: start; }
.state { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; margin-top: 6px; }
.dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
.note { padding: 0; margin-bottom: 18px; }
.trouble {
  display: flex; align-items: center; gap: 12px;
  padding: 14px 20px; margin-bottom: 14px; border-radius: 20px;
  background: color-mix(in srgb, var(--orange) 16%, var(--cell));
}
.trouble .icon { flex-shrink: 0; color: var(--orange); }
.meters { display: flex; flex-direction: column; gap: 20px; padding: 18px 20px 20px; }
.past { opacity: 0.6; }
b { font-weight: 600; }
b.orange { color: var(--orange); }
b.red { color: var(--red); }
.process { gap: 8px; }
.figure { flex-shrink: 0; width: 56px; text-align: right; font-variant-numeric: tabular-nums; }
.figure.wide { width: 76px; }
</style>
