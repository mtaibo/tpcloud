// Whether the browser lets the desktop show through its tabs. No page can find that out, so the
// browser says it: `:root { --see-through: 1 !important }` in its user stylesheet, for this address.
export function applyGlass() {
  const root = document.documentElement
  const asked = getComputedStyle(root).getPropertyValue('--see-through').trim() === '1'
  // Working on the look locally: ?glass inside a blank tab, which Firefox keeps see-through.
  root.classList.toggle('see-through', asked || (import.meta.env.DEV && window.top !== window))
}
applyGlass()
