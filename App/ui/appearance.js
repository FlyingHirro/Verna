/* Apply local appearance before first paint; no bridge or network is required. */
(() => {
  const key = 'verna.appearance';
  const defaults = {theme: 'system', font: 'system', scale: '100', width: 'balanced'};
  const choices = {
    theme: ['system', 'dark', 'light', 'sepia', 'ocean', 'forest', 'amethyst', 'aurora', 'rose'],
    font: ['system', 'humanist', 'serif', 'mono'],
    scale: ['90', '100', '110', '120'],
    width: ['focused', 'balanced', 'wide']
  };
  const fonts = {
    system: '"Segoe UI", system-ui, -apple-system, sans-serif',
    humanist: 'Candara, Calibri, "Trebuchet MS", sans-serif',
    serif: 'Georgia, "Palatino Linotype", serif',
    mono: 'Consolas, "Cascadia Code", ui-monospace, monospace'
  };
  const systemTheme = matchMedia('(prefers-color-scheme: dark)');
  function normalize(value) {
    return Object.fromEntries(Object.entries(defaults).map(([name, fallback]) =>
      [name, choices[name].includes(value?.[name]) ? value[name] : fallback]));
  }
  let stored;
  try { stored = JSON.parse(localStorage.getItem(key)); } catch { /* Defaults also work with storage blocked. */ }
  let preferences = normalize(stored);
  function apply() {
    const root = document.documentElement;
    root.dataset.theme = preferences.theme === 'system' ? (systemTheme.matches ? 'dark' : 'light') : preferences.theme;
    root.dataset.colorScheme = ['light', 'sepia', 'aurora', 'rose'].includes(root.dataset.theme) ? 'light' : 'dark';
    root.dataset.font = preferences.font;
    root.style.setProperty('--font-sans', fonts[preferences.font]);
    root.style.setProperty('--ui-font-size', `${16 * Number(preferences.scale) / 100}px`);
    root.style.setProperty('--conversation-width', {focused:'45rem', balanced:'54rem', wide:'68rem'}[preferences.width]);
    window.dispatchEvent(new Event('verna:appearance'));
  }
  systemTheme.addEventListener('change', () => { if (preferences.theme === 'system') apply(); });
  window.vernaAppearance = {
    get preferences() { return {...preferences}; },
    set(value) {
      preferences = normalize({...preferences, ...value});
      let saved = true;
      try { localStorage.setItem(key, JSON.stringify(preferences)); } catch { saved = false; }
      apply();
      return saved;
    },
    reset() { return this.set(defaults); }
  };
  apply();
})();
