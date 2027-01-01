import { t } from './i18n.js'

// What an AI asks of the brain's owner, as one plain question: { title, detail, yes, no, see }.
// `see` is set when the answer needs the whole change in view, in Brain.
export function question(p) {
  const who = p.grant_name || p.author?.split(' <')[0] || t('An AI', 'Una IA')
  const detail = p.reason || ''
  if (p.kind === 'access') return { title: t(`${who} wants to ${access(p.path)}`, `${who} quiere ${access(p.path)}`), detail, yes: t('Yes, for today', 'Sí, por hoy'), duration: 'day', no: t('No', 'No') }
  if (p.kind === 'action') return { title: t(`${who} wants to ${action(p)}`, `${who} quiere ${action(p)}`), detail, yes: t('Go ahead', 'Adelante'), duration: 'hour', no: t('No', 'No') }
  if (p.kind === 'profile') return { title: t('Is this true about you?', '¿Es verdad esto sobre ti?'), detail: p.content, yes: t('Yes, remember it', 'Sí, recuérdalo'), duration: 'forever', no: t('No', 'No') }
  const note = p.path.split('/').pop().replace(/\.md$/, '').replace(/[-_]+/g, ' ')
  return { title: p.current === null ? t(`${who} wants to add the note “${note}”`, `${who} quiere crear la nota «${note}»`) : t(`${who} wants to change the note “${note}”`, `${who} quiere cambiar la nota «${note}»`), detail, see: t('See the change', 'Ver el cambio'), no: t('No', 'No') }
}

// «quiere…»: a verb that follows the name.
export function access(path) {
  const [kind, value] = path.split(/:(.*)/s)
  return {
    allow: t(`see and use your notes in ${value}`, `ver y usar tus notas de ${value}`),
    ceiling: t('see your private notes', 'ver tus notas privadas'),
    write: t(`write in ${value}`, `escribir en ${value}`),
    system: t('change the manual the AIs follow', 'cambiar el manual que siguen las IA'),
    files: t(`read your files in ${value}`, `leer tus archivos de ${value}`),
    files_write: t(`upload and move files in ${value}`, `subir y mover archivos en ${value}`),
    files_delete: t(`delete files and folders in ${value}`, `borrar archivos y carpetas en ${value}`),
    repos: t(`read the repo ${value}`, `leer el repo ${value}`),
    albums: t(`put recent photos in the album ${value}`, `meter fotos recientes en el álbum ${value}`),
    modules: t(`use ${value}, and change things in it`, `usar ${value}, también para cambiar cosas`),
    delete: t(`delete notes in ${value}`, `borrar notas de ${value}`),
    grade: value === 'write' ? t('read and edit Grade (grades, exams and classes)', 'leer y editar Grade (notas, exámenes y clases)') : t('read Grade (grades, dates and timetable)', 'leer Grade (notas, fechas y horario)'),
  }[kind] || path
}

export function action(p) {
  try {
    const spec = JSON.parse(p.content || '{}')
    if (spec.action === 'backup') return t('back up the server now', 'hacer ahora una copia del servidor')
    if (spec.action === 'renew_ca') return t('renew the certificate at home', 'renovar el certificado de casa')
    if (spec.action === 'scene') return t(`run scene ${spec.target} at home`, `poner la escena ${spec.target} en casa`)
  } catch { /* said as it came */ }
  return p.path
}
