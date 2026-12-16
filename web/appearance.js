'use strict';

// Resolve before the first paint, even on the standalone installer demo.
// Appearance is a device preference. Changing it never rebuilds a player.
const appearance = (() => {
  const system = matchMedia('(prefers-color-scheme: dark)');
  const key = 'veoveo.appearance';
  const modes = ['light', 'dark', 'system'];
  const normalize = value => modes.includes(value) ? value : 'dark';
  let mode = 'dark';
  let persisted = true;
  let contrastTimer;
  function restore() {
    // A backgrounded Safari tab can miss a preference or system change.
    if (persisted) {
      try { mode = normalize(localStorage.getItem(key)); } catch {}
    }
    paint();
  }
  function syncControls(root) {
    for (const control of root.querySelectorAll('[data-do^="appearance:"]')) {
      const active = control.dataset.do === 'appearance:' + mode;
      control.setAttribute('aria-pressed', String(active));
      if (control.classList.contains('menuItem')) {
        control.classList.toggle('selected', active);
        const check = control.querySelector('svg + svg');
        if (!active) check?.remove();
        else if (!check) control.insertAdjacentHTML('beforeend', icon('check',16));
      }
    }
  }

  function paint() {
    const theme = mode === 'system' ? (system.matches ? 'dark' : 'light') : mode;
    const root = document.documentElement;
    root.dataset.theme = theme;
    root.dataset.appearance = mode;
    root.style.colorScheme = theme;
    const scheme = document.querySelector('meta[name="color-scheme"]');
    if (scheme) scheme.content = theme;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === 'dark' ? '#0e1015' : '#f4f5f8';
    syncControls(document);
    updateLogos();
    requestAnimationFrame(checkContrast);
    // Some browser color filters apply only after the first paint.
    clearTimeout(contrastTimer);
    contrastTimer = setTimeout(checkContrast, 400);
  }
  // Read the effective page surface, not the camera. Browser styling can
  // override the chosen palette. Keep the wordmark legible in that case.
  function checkContrast() {
    const root = document.documentElement;
    if (!document.body) return;
    const rgb = getComputedStyle(document.body).backgroundColor.match(/^rgba?\((\d+), (\d+), (\d+)/);
    if (!rgb) return;
    const dark = .2126*rgb[1] + .7152*rgb[2] + .0722*rgb[3] < 128;
    const actual = dark ? 'dark' : 'light';
    root.toggleAttribute('data-palette-override', actual !== root.dataset.theme);
    updateLogos(actual);
  }
  function updateLogos(theme) {
    for (const image of document.querySelectorAll('.brand img')) {
      const src = logo(theme);
      if (image.getAttribute('src') !== src) image.src = src;
    }
  }
  function logo(theme = document.documentElement.dataset.theme) {
    return theme === 'light'
      ? window.inkBrandImage || 'veoveo-ink.svg?v=0810'
      : window.brandImage || 'veoveo.svg?v=0810';
  }
  function choose(value) {
    mode = normalize(value);
    try { localStorage.setItem(key, mode); persisted = true; } catch { persisted = false; }
    paint();
  }
  system.addEventListener('change', () => { if (mode === 'system') paint(); });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) {
      persisted = true;
      restore();
    }
  });
  window.addEventListener('pageshow', event => { if (event.persisted) restore(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) restore(); });
  window.addEventListener('load', checkContrast);
  restore();
  return {choose, logo, syncControls, checkContrast, get mode() {return mode;}};
})();
