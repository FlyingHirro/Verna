(() => {
  'use strict';
  const el = id => document.getElementById(id);
  let loaded = false;
  const example = {mcpServers: {local: {command: 'python', args: ['C:/caminho/servidor_mcp.py'], enabled: false}, remoto: {url: 'http://localhost:8000/mcp', enabled: false}}};
  function servers(config) {
    el('mcpServer').replaceChildren(...Object.entries(config.mcpServers)
      .filter(([, value]) => value.enabled !== false).map(([name]) => new Option(name, name)));
    el('mcpTest').disabled = !el('mcpServer').options.length;
  }
  async function run(action) {
    const buttons = ['mcpSave', 'mcpReload', 'mcpTest', 'mcpExample'].map(el);
    buttons.forEach(button => { button.disabled = true; });
    el('mcpStatus').textContent = action === 'test' ? 'Conectando ao servidor…' : 'Carregando…';
    try {
      const raw = el('mcpConfig').value;
      if (action === 'save') JSON.parse(raw);
      const result = await window.pywebview.api.configurar_mcp(action, action === 'save' ? raw : null, el('mcpServer').value || null);
      if (action === 'get') {
        el('mcpConfig').value = result.config;
        servers(JSON.parse(result.config));
        loaded = true;
        el('mcpStatus').textContent = result.installed ? 'Suporte MCP disponível.' : 'Instale o suporte no ambiente da Verna: python -m pip install -r requirements-mcp.txt';
      } else if (action === 'save') {
        servers(JSON.parse(raw));
        el('mcpStatus').textContent = 'Servidores salvos. Você já pode pedir à Verna para usar o MCP.';
      } else {
        el('mcpStatus').textContent = `${result.tools.length} ferramenta(s): ${result.tools.join(', ') || 'nenhuma'}`;
      }
    } catch (error) {
      el('mcpStatus').textContent = `Não foi possível concluir: ${error.message || error}`;
    } finally {
      buttons.forEach(button => { button.disabled = false; });
      el('mcpTest').disabled = !el('mcpServer').options.length;
    }
  }
  el('mcpSave').onclick = () => run('save');
  el('mcpReload').onclick = () => run('get');
  el('mcpTest').onclick = () => run('test');
  el('mcpExample').onclick = () => {
    el('mcpConfig').value = JSON.stringify(example, null, 2);
    el('mcpStatus').textContent = 'Substitua os caminhos e URLs, ative os servidores desejados com enabled: true e salve.';
  };
  window.addEventListener('verna:settings', () => { if (!loaded) run('get'); });
})();
