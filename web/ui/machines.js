// A computer's state in plain words, for Machines and the dashboard's card.
import { ago } from './format.js'
import { t } from './i18n.js'

const HOT = 80
const TOO_HOT = { cpu: 90, gpu: 83 }

export const isOn = m => m.state === 'on'
/** Its report says what it's doing now, not what it was doing when it was last heard. */
export const isLive = m => isOn(m) && Boolean(m.report)

export function span(seconds) {
  const s = Math.max(0, seconds)
  if (s < 3600) return `${Math.floor(s / 60)} min`
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
  return `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h`
}

export function stateTint(m) {
  return { on: 'green', silent: 'orange', restarting: 'orange', lost: 'orange', asleep: 'indigo' }[m.state] || 'gray'
}

export function stateName(m) {
  return {
    on: t('On', 'Encendido'),
    off: t('Off', 'Apagado'),
    asleep: t('Asleep', 'En reposo'),
    restarting: t('Restarting', 'Reiniciando'),
    silent: t('On, not reporting', 'Encendido, sin datos'),
    new: t('Not heard from yet', 'Aún no ha dicho nada'),
  }[m.state] || t('Not answering', 'No responde')
}

export function stateSince(m) {
  if (!m.since) return ''
  if (isOn(m)) return t(`for ${span(Date.now() / 1000 - m.since)}`, `desde hace ${span(Date.now() / 1000 - m.since)}`)
  return m.state === 'new' || m.state === 'restarting' ? '' : ago(m.since * 1000)
}

export function modeName(m) {
  const mode = isLive(m) ? m.report.mode : null
  if (!mode) return ''
  return mode.name === 'remote' ? t('Remote mode', 'Modo remoto') : t('Local mode', 'Modo local')
}

/** Who's using it and how, one phrase each. */
export function uses(m) {
  const use = isLive(m) ? m.report.use : null
  if (!use) return []
  const list = []
  if (use.streaming) list.push({ icon: 'desktop', text: t('Streaming with Moonlight', 'En uso con Moonlight') })
  if (use.ssh.length) list.push({ icon: 'terminal', text: use.ssh.length === 1 ? t('1 SSH connection', '1 conexión SSH') : t(`${use.ssh.length} SSH connections`, `${use.ssh.length} conexiones SSH`) })
  if (use.screen) list.push({ icon: 'person', text: t(`${use.screen} signed in`, `Sesión de ${use.screen}`) })
  else if (use.login_screen) list.push({ icon: 'lock', text: t('At the login screen', 'En la pantalla de inicio') })
  return list
}

export function heat(temp, part = 'cpu') {
  if (temp == null) return ''
  return temp >= TOO_HOT[part] ? 'red' : temp >= HOT ? 'orange' : ''
}

export const share = part => (part?.total ? Math.min(100, (part.used / part.total) * 100) : 0)

/** What needs a look, if anything. */
export function troubles(m) {
  if (!isLive(m)) return []
  const r = m.report
  const list = []
  if (r.undervoltage) list.push(t('Its power supply isn’t giving enough voltage.', 'Su fuente de alimentación no da voltaje suficiente.'))
  if (heat(r.cpu?.temp) === 'red') list.push(t(`The processor is at ${Math.round(r.cpu.temp)} °C.`, `El procesador está a ${Math.round(r.cpu.temp)} °C.`))
  if (heat(r.gpu?.temp, 'gpu') === 'red') list.push(t(`The graphics card is at ${Math.round(r.gpu.temp)} °C.`, `La gráfica está a ${Math.round(r.gpu.temp)} °C.`))
  for (const d of r.disks) {
    if (share(d) >= 90) list.push(t(`${d.mount} is ${Math.round(share(d))}% full.`, `${d.mount} está al ${Math.round(share(d))} %.`))
  }
  return list
}
