// One colour per top-level branch, from the system colours, used by the graph and the lists.
const BY_BRANCH = {
  projects: 'blue', tasks: 'indigo', me: 'pink', topics: 'orange', udc: 'green', journal: 'teal', inbox: 'yellow', _system: 'gray',
}
const SPARE = ['indigo', 'mint', 'cyan', 'red', 'purple']

export function branchOf(path) {
  return path.includes('/') ? path.split('/')[0] : ''
}

export function tintOf(path) {
  const b = branchOf(path)
  if (!b) return 'purple'
  if (BY_BRANCH[b]) return BY_BRANCH[b]
  let h = 0
  for (const c of b) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return SPARE[h % SPARE.length]
}

export function cssColor(tint) {
  return getComputedStyle(document.documentElement).getPropertyValue(`--${tint}`).trim() || '#8e8e93'
}

export const SENSITIVITY = {
  public: { label: ['Public', 'Pública'], tint: 'green' },
  normal: { label: ['Normal', 'Normal'], tint: 'gray' },
  private: { label: ['Private', 'Privada'], tint: 'orange' },
  secret: { label: ['Secret', 'Secreta'], tint: 'red' },
}
