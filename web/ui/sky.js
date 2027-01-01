// The sky at each hour, for the dashboard's landscape and what's seen through a blind: the colours
// at the top, the middle and the horizon, and the hills' far and near ones.
const HOURS = [
  [0, '#0b1226', '#16223f', '#2b3b5e', '#2a3a5a', '#070b16'],
  [5.5, '#121a36', '#2c3560', '#6a5d84', '#3c4468', '#0a0f1e'],
  [7.5, '#3a5488', '#c08a95', '#f6b98a', '#8c7f9b', '#141b2e'],
  [9.5, '#4f86c0', '#9cc0dc', '#f0dcc2', '#8ea9c0', '#1b2f45'],
  [13, '#3f7fc4', '#86b6df', '#d8e8ef', '#8db0c8', '#1a3348'],
  [17, '#4a7db8', '#a6bdd2', '#f1d6b0', '#90a2b4', '#1c2d40'],
  [19.5, '#374a80', '#b56f80', '#f39a68', '#83688a', '#151a2d'],
  [21, '#1a2347', '#4a406e', '#a5647a', '#463f67', '#0c1020'],
  [23, '#0b1226', '#16223f', '#2b3b5e', '#2a3a5a', '#070b16'],
  [24, '#0b1226', '#16223f', '#2b3b5e', '#2a3a5a', '#070b16'],
]

const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
export function mix(a, b, t) {
  const [x, y] = [rgb(a), rgb(b)]
  return `#${x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, '0')).join('')}`
}

export function skyAt(date = new Date()) {
  const hour = date.getHours() + date.getMinutes() / 60
  const i = HOURS.findIndex(h => h[0] > hour)
  const [a, b] = [HOURS[i - 1], HOURS[i]]
  const t = (hour - a[0]) / (b[0] - a[0])
  const [top, middle, horizon, far, near] = [1, 2, 3, 4, 5].map(k => mix(a[k], b[k], t))
  return { hour, top, middle, horizon, far, near, night: hour < 6 || hour > 21 }
}
