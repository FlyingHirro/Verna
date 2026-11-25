# pyright: reportAttributeAccessIssue=false
# (mixin: attributes come from VernaCore.__init__, which pyright cannot see here)
"""Parsing model output: URLs observed in tool results and tool calls the
model wrote as plain JSON text instead of native calls.

Mixed into App.verna_core.VernaCore; methods use state set in its __init__.
"""
import re
import json
from tools.registry import TOOLS

_PADRAO_URL = re.compile(r'https?://[^\s<>\]"\'}]+')

def _candidatos_json(texto):
    candidatos = []
    for inicio, ch in enumerate(texto):
        if ch != "{":
            continue
        profundidade = 0
        dentro_string = False
        escapando = False
        for fim in range(inicio, len(texto)):
            c = texto[fim]
            if escapando:
                escapando = False
                continue
            if c == "\\":
                escapando = True
                continue
            if c == '"':
                dentro_string = not dentro_string
                continue
            if dentro_string:
                continue
            if c == "{":
                profundidade += 1
            elif c == "}":
                profundidade -= 1
                if profundidade == 0:
                    candidatos.append(texto[inicio:fim + 1])
                    break
    return candidatos


class ResponseParsingMixin:
    def _registrar_urls_de_resultado(self, resultado_texto):
        for url in _PADRAO_URL.findall(resultado_texto or ""):
            self._urls_vistas.add(self._normalizar_url(url))

    @staticmethod
    def _normalizar_url(url):
        url = (url or "").rstrip(".,;")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        return url

    def _url_e_conhecida(self, url):
        return self._normalizar_url(url) in self._urls_vistas

    def _extrair_tool_call_manual(self, texto, autonomo=False):
        # Parsing must not overwrite a restricted agent's execution policy.
        nomes = (set(self._nomes_de_tools) if self._restrito
                 else {t['function']['name'] for t in TOOLS})
        if autonomo and not self._restrito:
            nomes.add('concluir_tarefa_autonoma')
        if self._tool_allowlist is not None:
            nomes.intersection_update(self._tool_allowlist)
        texto = texto.strip()
        texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", texto).strip()
        candidatos = _candidatos_json(texto)
        for blob in candidatos:
            try:
                data = json.loads(blob)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            nome = data.get("name")
            if not isinstance(nome, str) or nome not in nomes:
                continue
            # A call written as text names its arguments and is (nearly) the whole
            # reply. An answer that merely shows JSON whose "name" happens to be a
            # tool (a package.json with "name": "calculate", a schema example)
            # must be delivered, not executed.
            if 'parameters' not in data and 'arguments' not in data:
                continue
            restante = texto.replace(blob, '', 1)
            restante = re.sub(r"```(?:json)?", "", restante).strip()
            if len(restante) > 200 or any(outro is not blob and outro not in blob for outro in candidatos):
                continue
            args = data.get('parameters', data.get('arguments', {}))
            if not isinstance(args, dict):
                continue
            return nome, args
        return None
