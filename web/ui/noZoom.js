// The apps don't zoom as a page: pinching belongs to what has something to look closer at (a photo,
// the house's plan, Brain's map, a PDF), and each of those handles it itself. The browser's own text
// size (Ctrl +) is left alone, for whoever needs bigger letters.
const stop = e => e.preventDefault()
document.addEventListener('wheel', e => { if (e.ctrlKey) stop(e) }, { passive: false }) // a trackpad's pinch
document.addEventListener('gesturestart', stop) // Safari's
document.addEventListener('gesturechange', stop)
document.documentElement.style.touchAction = 'pan-x pan-y'
