(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const controls = ['mobileEnableTailscale', 'mobileEnable', 'mobileDisable', 'mobileRotate', 'mobileRefresh'];
  async function update(action = 'status') {
    for (const id of controls) el(id).disabled = true;
    try {
      const data = await window.pywebview.api.controle_celular(action);
      el('mobileStatus').textContent = data.enabled ? 'Acesso ativo enquanto a Verna estiver aberta.' : 'Acesso pelo celular desativado.';
      el('mobileTailscaleStatus').textContent = data.tailscale_address
        ? `Tailscale conectado · ${data.tailscale_address}`
        : `Para usar o Tailscale, conecte-o ${window.vernaPlatform === 'windows' ? 'no Windows' : 'neste computador (tailscale up)'} e atualize os endereços.`;
      el('mobilePairing').hidden = el('mobileDisable').hidden = el('mobileRotate').hidden = !data.enabled;
      el('mobileEnableTailscale').hidden = el('mobileEnable').hidden = data.enabled;
      // Warn before the LAN choice, and while a non-loopback, non-Tailscale address is live.
      const lanLive = data.enabled && data.urls.some(url => !url.includes('127.0.0.1')
        && !(data.tailscale_address && url.includes(data.tailscale_address)));
      el('mobileLanWarning').hidden = data.enabled && !lanLive;
      el('mobileToken').value = data.token;
      el('mobileToken').type = 'password';
      el('mobileReveal').textContent = 'Mostrar chave';
      el('mobileAddress').replaceChildren(...data.urls.map(url => new Option(url, url)));
    } catch (error) {
      el('mobileStatus').textContent = `Não foi possível alterar o acesso: ${error.message || error}`;
    } finally {
      for (const id of controls) el(id).disabled = false;
    }
  }
  el('mobileEnable').onclick = () => update('start');
  el('mobileEnableTailscale').onclick = () => update('start_tailscale');
  el('mobileRefresh').onclick = () => update();
  el('mobileDisable').onclick = () => update('stop');
  el('mobileRotate').onclick = () => update('rotate');
  el('mobileReveal').onclick = () => {
    const reveal = el('mobileToken').type === 'password';
    el('mobileToken').type = reveal ? 'text' : 'password';
    el('mobileReveal').textContent = reveal ? 'Ocultar chave' : 'Mostrar chave';
  };
  window.addEventListener('pywebviewready', () => update());
})();
