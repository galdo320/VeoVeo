'use strict';

// Resolve before the first paint, even on the standalone installer demo.
// Appearance is a device preference. Changing it never rebuilds a player.
const appearance = (() => {
  const system = matchMedia('(prefers-color-scheme: dark)');
  const key = 'veoveo.appearance';
  const modes = ['light', 'dark', 'system'];
  const normalize = value => modes.includes(value) ? value : 'dark';
  let mode = 'dark';
  try { mode = normalize(localStorage.getItem(key)); } catch {}

  function paint() {
    const theme = mode === 'system' ? (system.matches ? 'dark' : 'light') : mode;
    document.documentElement.dataset.theme = theme;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === 'dark' ? '#0e1015' : '#f4f5f8';
    for (const control of document.querySelectorAll('[data-do^="appearance:"]')) {
      control.setAttribute('aria-pressed', String(control.dataset.do === 'appearance:' + mode));
    }
    for (const image of document.querySelectorAll('.brand img')) {
      image.src = logo();
    }
  }
  function logo() {
    return document.documentElement.dataset.theme === 'light'
      ? window.inkBrandImage || 'veoveo-ink.svg?v=088'
      : window.brandImage || 'veoveo.svg?v=088';
  }
  function choose(value) {
    mode = normalize(value);
    try { localStorage.setItem(key, mode); } catch {}
    paint();
  }
  system.addEventListener('change', () => { if (mode === 'system') paint(); });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) {
      mode = normalize(event.newValue);
      paint();
    }
  });
  paint();
  return {choose, logo, get mode() {return mode;}};
})();
