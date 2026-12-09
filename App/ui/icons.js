/* Small local SVG vocabulary; labels stay on the buttons, never on the artwork. */
(() => {
  const paths = {
    plus: ['M12 5v14M5 12h14'],
    monitor: ['M4 4h16a1 1 0 0 1 1 1v12H3V5a1 1 0 0 1 1-1Z', 'M8 21h8M12 17v4'],
    mic: ['M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0Z', 'M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M9 22h6'],
    stop: ['M6 6h12v12H6Z'],
    arrowUp: ['M12 19V5M5 12l7-7 7 7'],
    loader: ['M12 3a9 9 0 1 1-9 9'],
    panel: ['M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM9 3v18'],
    activity: ['M3 12h4l3-8 4 16 3-8h4'],
    cpu: ['M7 7h10v10H7ZM9 1v3M15 1v3M9 20v3M15 20v3M1 9h3M1 15h3M20 9h3M20 15h3'],
    settings: ['m10 3-.5 3-2 1-2.8-1L3 9l2.3 2v2L3 15l1.7 3L7.5 17l2 1 .5 3h4l.5-3 2-1 2.8 1 1.7-3-2.3-2v-2L21 9l-1.7-3-2.8 1-2-1-.5-3Z', 'M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'],
    grid: ['M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z'],
    search: ['M19 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM17 15l5 5'],
    paperclip: ['m8 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7L13 2', 'm6 15 8-8'],
    compass: ['M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z', 'm16 8-3 5-5 3 3-5Z'],
    code: ['m8 6-6 6 6 6M16 6l6 6-6 6M14 3l-4 18'],
    folder: ['M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z'],
    tasks: ['M9 6h11M9 12h11M9 18h11', 'm3 6 1.2 1.2L6.5 5M3 12l1.2 1.2 2.3-2.2M3 18l1.2 1.2 2.3-2.2'],
    memory: ['M12 5a3 3 0 0 0-5.6-1.5A3 3 0 0 0 4 9a3 3 0 0 0 0 5 3 3 0 0 0 3 5 3 3 0 0 0 5 1Z', 'M12 5a3 3 0 0 1 5.6-1.5A3 3 0 0 1 20 9a3 3 0 0 1 0 5 3 3 0 0 1-3 5 3 3 0 0 1-5 1Z', 'M12 5v15'],
    repeat: ['m17 2 4 4-4 4', 'M3 11V9a3 3 0 0 1 3-3h15', 'm7 22-4-4 4-4', 'M21 13v2a3 3 0 0 1-3 3H3'],
    box: ['M21 8 12 3 3 8v8l9 5 9-5Z', 'M3 8l9 5 9-5M12 13v8'],
    spark: ['M12 3v4M12 17v4M3 12h4M17 12h4', 'm6 6 2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6'],
    bell: ['M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9', 'M10 21a2 2 0 0 0 4 0'],
    history: ['M3 12a9 9 0 1 0 3-6.7L3 8', 'M3 3v5h5', 'M12 7v5l3 2'],
    inbox: ['M22 12h-6l-2 3h-4l-2-3H2', 'M5.5 5h13L22 12v6a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-6Z'],
    check: ['m5 12 5 5L20 7'],
    continue: ['m6 17 5-5-5-5', 'm13 17 5-5-5-5'],
    star: ['m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9Z']
  };
  function create(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.classList.add('ui-icon');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.65');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    for (const d of paths[name] || paths.plus) {
      const path = document.createElementNS(svg.namespaceURI, 'path');
      path.setAttribute('d', d);
      svg.append(path);
    }
    if (name === 'loader') svg.classList.add('icon-spinning');
    return svg;
  }
  function setButton(button, name, label, iconOnly = false) {
    const text = document.createElement('span');
    text.className = iconOnly ? 'sr-only' : 'icon-label';
    text.textContent = label;
    button.replaceChildren(create(name), text);
    button.classList.add('has-icon');
    button.classList.toggle('icon-only', iconOnly);
    button.setAttribute('aria-label', label);
    button.title = label;
  }
  window.vernaIcons = {create, setButton};
  const buttons = [
    ['toolsMenuBtn', 'plus', 'Anexos e modos', true],
    ['screenBtn', 'monitor', 'Capturar tela', true],
    ['voiceBtn', 'mic', 'Gravar mensagem', true],
    ['sendBtn', 'arrowUp', 'Enviar mensagem', true],
    ['autonomoCancelBtn', 'stop', 'Interromper'],
    ['toggleSidebar', 'panel', 'Alternar navegação', true],
    ['openExecution', 'activity', 'Atividade'],
    ['openInference', 'cpu', 'Inferência'],
    ['openSettings', 'settings', 'Configurações', true],
    ['manageProjects', 'folder', 'Gerenciar projetos', true],
    ['convNewBtn', 'plus', 'Nova conversa'],
    ['openToolPanel', 'grid', 'Ferramentas'],
    ['openCommands', 'search', 'Comandos (Ctrl+K)', true],
    ['attachBtn', 'paperclip', 'Anexar arquivos']
  ];
  for (const [id, name, label, iconOnly] of buttons) {
    const button = document.getElementById(id);
    if (button) setButton(button, name, label, iconOnly);
  }
})();
