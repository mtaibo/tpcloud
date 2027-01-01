// One colour per top-level branch, from the system colours, used by the graph and the lists.
const BY_BRANCH = {
  projects: 'blue', tasks: 'indigo', me: 'pink', topics: 'orange', udc: 'green', journal: 'teal', inbox: 'yellow', manual: 'gray',
}
const SPARE = ['indigo', 'mint', 'cyan', 'red', 'purple']

export function branchOf(path) {
  return path.includes('/') ? path.split('/')[0] : ''
}

export function tintOf(path) {
  const b = branchOf(path)
  if (!b) return 'blue'
  if (BY_BRANCH[b]) return BY_BRANCH[b]
  let h = 0
  for (const c of b) h = (h * 31 + c.charCodeAt(0)) >>> 0
  return SPARE[h % SPARE.length]
}

// A colour of the theme as rgb(), for the canvas: the tokens are light-dark() pairs, which only the
// browser can settle.
export function cssColor(name) {
  const probe = document.createElement('i')
  probe.style.color = `var(--${name})`
  document.documentElement.append(probe)
  const color = getComputedStyle(probe).color
  probe.remove()
  return color || '#8e8e93'
}

export const SENSITIVITY = {
  public: { label: ['Public', 'Pública'], tint: 'green' },
  normal: { label: ['Normal', 'Normal'], tint: 'gray' },
  private: { label: ['Private', 'Privada'], tint: 'orange' },
  secret: { label: ['Secret', 'Secreta'], tint: 'red' },
}
