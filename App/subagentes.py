"""
App/subagentes.py

Sub-agentes da Verna: um VernaCore descartável (histórico próprio, sem
persistência na sidebar, whitelist de tools por tipo) que executa UMA tarefa
até o fim e devolve só o resultado pro core principal.

Por que existe: a tarefa longa (pesquisar várias páginas, ler/escrever vários
arquivos) acontece num contexto isolado, então o histórico do chat principal
não enche de páginas inteiras, e quem decide "terminei" é o CÓDIGO, não o
modelo de 9B. Cada tipo só entrega quando uma condição verificável foi
cumprida:

  pesquisa -> >= MIN_FONTES páginas abertas com sucesso + relatório com corpo
  leitura  -> pelo menos uma leitura bem-sucedida antes de responder
  escrita  -> N arquivos realmente salvos (arquivos_esperados, padrão 1)

Se o modelo tentar encerrar antes, o código devolve uma mensagem dizendo o
que falta. Depois de MAX_REJEICOES tentativas, o sub-agente desiste e devolve
um resultado marcado "[INCOMPLETE ...]" — nunca finge que terminou.

A lista de fontes e de arquivos salvos que o core principal recebe é montada
pelo código a partir do que os resultados das tools mostraram, não pelo que o
modelo escreveu — ele não consegue citar uma fonte que não abriu.

O fim da tarefa é uma resposta em texto puro (não uma tool call com o
relatório dentro de um argumento JSON): relatórios longos dentro de
argumentos de tool call são frágeis num 9B (mesmo tipo de truncamento que já
aconteceu com create_chart).

Uso: não é instanciado direto — VernaCore._delegar() faz isso quando o modelo
chama a tool delegar_tarefa.
"""

import json
import copy
import os
import re
import threading

from tools.inference_support import inference_client, INFERENCE_ERRORS

from App.verna_core import (
    VernaCore,
    MODELO,
    NUM_PREDICT_TOOL_RETRY,
    _PADRAO_TOOL_CALL_QUEBRADO,
)
from tools.registry import TOOLS, dispatch
from tools import action_log, tool_result, execution_control as execution
from tools.tool_call_recovery import recover_tool_calls
from App.runtime_harness import task_turn

def inherit_folders(child, parent):
    """A helper core works where its caller works: same project and session (CLI) folder."""
    child._project_folder = getattr(parent, '_project_folder', None)
    child._session_folder = getattr(parent, '_session_folder', None)
    return child


def _save_report(owner, path, report):
    writer = VernaCore(None, persistir=False, confirm=owner._confirm,
                       on_tool_start=owner._on_tool_start, on_tool_result=owner._on_tool_result)
    inherit_folders(writer, owner)
    writer._cancelar_autonomo = owner._cancelado
    writer._action_conversation_id = getattr(owner, '_action_conversation_id', None)
    writer._desktop_task_id = getattr(owner, '_desktop_task_id', None)
    writer._agent_id = getattr(owner, '_agent_id', 'research')
    args = {'path': path, 'conteudo': report, 'overwrite': owner.sobrescrever}
    result = writer._run_recorded_tool('write_file', args, lambda: writer._executar_uma_chamada('write_file', args))
    return tool_result.text(result)


TIPOS_VALIDOS = ("pesquisa", "leitura", "escrita")

_FERRAMENTAS_LEITURA = (
    "file_ops", "read_pdf",
    "compare_field_across_files",
)
_FERRAMENTAS_QUE_LEEM_CONTEUDO = (
    "file_ops", "read_pdf", "compare_field_across_files",
)

# Sub-agentes NUNCA recebem delegar_tarefa (sem recursão), nem open_app,
# run_command, download_*, etc.
FERRAMENTAS_POR_TIPO = {
    "pesquisa": ("web_search", "fetch_page", "fetch_page_js"),
    "secao": ("web_search", "fetch_page", "fetch_page_js"),
    "leitura": _FERRAMENTAS_LEITURA,
    "escrita": _FERRAMENTAS_LEITURA + ("write_file",),
}

MAX_RODADAS = {"pesquisa": 22, "leitura": 15, "escrita": 30, "secao": 16}
MAX_REJEICOES = 5

MIN_FONTES = 4
# Pesquisa profunda: cada seção é um sub-agente próprio ("secao").
MIN_FONTES_SECAO = 2
MIN_CHARS_SECAO = 1800
SECOES_PADRAO = 6
SECOES_MAX = 10
NUM_PREDICT_PLANO = 800
MAX_CHARS_RETORNO_PROFUNDO = 24000
MIN_CHARS_RELATORIO = 3500
MAX_CHARS_PAGINA_SUBAGENTE = 10000  # texto por página que o sub-agente recebe (o chat normal fica em 6000)
MIN_CHARS_FALLBACK = 1200  # depois de MAX_REJEICOES, entrega mesmo curto se for pesquisa com fontes reais
MAX_CHARS_RETORNO = 12000  # teto do que volta pro contexto do core principal

# Ajustes de inferência dos sub-agentes. Ficam fixos aqui (em vez de herdar
# os "níveis de pensamento" do chat) porque o trabalho deles é chamar tools
# em sequência, e raciocínio longo só deixa cada rodada mais lenta.
THINK_SUBAGENTE = False  # campo de nível raiz do payload, não dentro de "options"
NUM_CTX_SUBAGENTE = 32768
NUM_PREDICT_SUBAGENTE = 4000
MAX_HISTORICO_SUBAGENTE_TOKENS = 22500  # ~90000 caracteres na estimativa de 4 chars/token
TEMPERATURA_SUBAGENTE = 0.4
TIMEOUT_SUBAGENTE = 180

_RE_URL_RESULTADO = re.compile(r"\[URL:\s*(\S+?)\]")
_RE_ARQUIVO_SALVO = re.compile(r"^Arquivo salvo em (.+?) \(\d+ caracteres\)", re.MULTILINE)

# Heurística: resultados de tools de leitura que começam assim são falha.
_PREFIXOS_ERRO = (
    "error", "blocked", "nenhum", "nenhuma", "pasta inválida", "pasta não",
    "arquivo não", "caminho inválido", "the user did not confirm",
    "não foi possível", "nao foi possivel", "erro ", "pypdf não está instalado",
    "o pdf está", "o pdf '",
)

# Frases de "narração" que o modelo às vezes mete DENTRO do relatório
# ("Now I have enough content, let me proceed...") — parágrafos curtos que
# começam assim e falam do próprio trabalho são removidos.
_RE_NARRACAO = re.compile(
    r"^\s*(now,?\s+(that\s+)?i\b|(okay|ok|alright|sure|great)[,.!]|here('s| is) (the|a|my)\b|"
    r"let me\b|i('ll| will| have| now| need|'ve)\b|"
    r"agora,?\s+(que\s+)?(eu\s+)?(tenho|já)\b|vou (continuar|escrever|seguir)\b)",
    re.IGNORECASE,
)
_RE_META_TRABALHO = re.compile(
    r"\b(fetched|pages?|section|report|proceed|continue|citations?|content|"
    r"seção|relatório|páginas?)\b",
    re.IGNORECASE,
)


def _limpar_secao(texto):
    paragrafos = re.split(r"\n\s*\n", (texto or "").strip())
    mantidos = [
        p for p in paragrafos
        if not (len(p) < 400 and _RE_NARRACAO.match(p) and _RE_META_TRABALHO.search(p))
    ]
    limpo = "\n\n".join(mantidos).strip()
    return limpo or (texto or "").strip()


_REGRAS_BASE = (
    "You are a focused sub-agent working for Verna. Your final plain-text "
    "reply is handed back to Verna, not shown to the user, so write it as a "
    "deliverable, not as chat. "
    "Only call tools you were actually given. When you decide to call a tool, "
    "emit only the tool call. "
    "Never invent a URL or a file path: use only ones that appeared in tool "
    "results or in your instructions. "
    "Write in the same language as the instruction. "
    "Reply with plain text (no tool call) only when the task is fully done."
)

_PROMPT_PESQUISA = (
    "\n\nTask: research. Run web_search (one or two queries from different "
    "angles), then call fetch_page on at least 4 DIFFERENT URLs taken from "
    "the results. Prefer primary sources (vendor documentation, whitepapers, "
    "official specs, papers) over generic blogs and SEO pages. Call "
    "fetch_page_js on a URL only if fetch_page already returned nothing "
    "usable for that same URL. Then write the final report as plain text "
    "with clear section headings. Concrete facts only: names, numbers, "
    "versions, and how things differ. No filler and no generalities. Do NOT "
    "write a sources list: the system appends the pages you actually opened. "
    "Target length: 700-1000 words (roughly 4000-6000 characters), organized "
    "in 4-6 sections. Cover each page you opened with at least a few concrete "
    "facts. "
    "IMPORTANT: never reply with a plan like 'I will open more pages' — if you "
    "still need pages, emit the fetch_page tool call itself. "
    "Start the report directly with its title: no introduction such as 'Now I "
    "have all the information'. Plain text only, no markdown symbols (#, *, "
    "---); put each section heading on its own line. "
    "Use ONLY facts that appear in the page texts you received. Never add "
    "figures, dates or claims from memory, and omit anything the pages do not "
    "state or that two pages contradict. After each key fact, name its source "
    "in parentheses (the site name). Some pages return junk (menus, ads, "
    "unrelated articles): ignore that text and rely on the pages that really "
    "cover the topic."
)

_PROMPT_LEITURA = (
    "\n\nTask: read files and answer a specific question. Use file_ops with action=glob/list to locate things, action=read or read_pdf to read them, and "
    "compare_field_across_files (rather than reading every file separately) when "
    "comparing or aggregating a field across a folder. Answer only from what "
    "the tools returned, quoting exact values. If something is not there, "
    "say so plainly instead of guessing."
)

_PROMPT_ESCRITA = (
    "\n\nTask: create or update files. Read what you need first, then write "
    "with write_file using absolute paths. Use 'dados' (a real JSON "
    "object/array, not an escaped string) for .json files and 'conteudo' for "
    "plain text. Write every file that was requested, one write_file call "
    "per file. After the last one, reply with a short plain-text summary of "
    "what was written and anything that failed."
)

_PROMPT_SECAO = (
    "\n\nTask: research ONE section of a larger technical report. Run "
    "web_search, then call fetch_page on at least 2 DIFFERENT URLs from the "
    "results (fetch_page_js only if fetch_page returned nothing usable for "
    "that same URL). Prefer primary technical sources (vendor documentation, "
    "papers, university course notes) over blogs, listicles and SEO pages. "
    "Pages often contain junk (menus, ads, unrelated articles): ignore it. "
    "Then write the section as plain text (no markdown symbols). Do NOT "
    "write a title (the system adds it) and do not comment on your own work "
    "(no 'here is the section', no 'now I have enough'). Use ONLY facts present in the "
    "page texts you received; never add figures from memory; after each key "
    "fact name the source site in parentheses. Never reply with a plan: if "
    "you need pages, emit the tool call itself. Do NOT write a sources list. "
    "Ignore the language rule above: write in the language of the ORIGINAL "
    "REQUEST given in the instruction."
)

_PROMPTS = {
    "pesquisa": _REGRAS_BASE + _PROMPT_PESQUISA,
    "leitura": _REGRAS_BASE + _PROMPT_LEITURA,
    "escrita": _REGRAS_BASE + _PROMPT_ESCRITA,
    "secao": _REGRAS_BASE + _PROMPT_SECAO,
}


class SubAgente(VernaCore):

    def __init__(self, tipo, on_tool_start=None, on_tool_result=None, confirm=None,
                 salvar_em=None, sobrescrever=False, arquivo_referencia=None,
                 arquivos_esperados=None):
        if tipo not in FERRAMENTAS_POR_TIPO:
            raise ValueError(f"tipo de sub-agente inválido: {tipo!r}")
        super().__init__(
            conversation_id=None,
            on_tool_start=on_tool_start,
            on_tool_result=on_tool_result,
            confirm=confirm,
            persistir=False,
        )
        self.max_historico_tokens = MAX_HISTORICO_SUBAGENTE_TOKENS

        self.tipo = tipo
        self._agent_id = f"research:{tipo}:{id(self)}"
        self.salvar_em = salvar_em if tipo == "pesquisa" else None
        self.sobrescrever = sobrescrever
        self.arquivo_referencia = arquivo_referencia if tipo == "escrita" else None
        self.arquivos_esperados = arquivos_esperados if tipo == "escrita" else None

        # whitelist: só estas tools são enviadas ao modelo E só estas rodam
        # (VernaCore._executar_chamadas checa _restrito/_nomes_de_tools).
        permitidas = set(FERRAMENTAS_POR_TIPO[tipo])
        self._restrito = True
        self._tools_envio = [copy.deepcopy(t) for t in TOOLS if t["function"]["name"] in permitidas]
        self._nomes_de_tools = {t["function"]["name"] for t in self._tools_envio}
        self._tool_action_allowlist = {'file_ops': frozenset({'read','list','glob','grep','csv'})}
        for tool in self._tools_envio:
            if tool['function']['name'] == 'file_ops':
                params = tool['function']['parameters']
                params['properties']['action']['enum'] = sorted(self._tool_action_allowlist['file_ops'])
                read_keys = {'action','path','pattern','regex','literal','ignore_case','files_only',
                             'context_lines','include_ignored','recursive','limit','offset','max_chars',
                             'start_line','max_lines','encoding','column','equals','delimiter'}
                params['properties'] = {key: value for key, value in params['properties'].items() if key in read_keys}
                params['anyOf'] = [
                    {'properties': {'action': {'enum': ['grep']}}, 'required': ['regex']},
                    {'properties': {'action': {'enum': ['read','list','glob','csv']}}}]

        prompt = _PROMPTS[tipo]
        if self.arquivo_referencia:
            prompt += (
                f"\n\nA reference file is set: {self.arquivo_referencia}. Read "
                "it first and keep exactly its fields and nesting in every file "
                "you write. The system applies its key order automatically."
            )
        self.historico = [{"role": "system", "content": prompt}]

        self._cancelado = self._cancelar_autonomo

        # Estado verificado pelo código a partir dos RESULTADOS das tools.
        self._fontes = []           # URLs de páginas abertas com sucesso
        self._arquivos_salvos = []  # caminhos confirmados pelo write_file
        self._leituras_ok = 0

        # intercepta os resultados antes de repassar pra UI
        self._repassar_resultado = self._on_tool_result
        self._on_tool_result = self._ao_resultado

    # -- controle --------------------------------------------------------

    def cancelar(self):
        """Safe to call from another thread."""
        self.cancelar_modo_autonomo()

    # -- verificação de progresso ---------------------------------------

    def _ao_resultado(self, nome, resultado):
        texto = tool_result.text(resultado)
        data = tool_result.payload(resultado)
        file_contents = isinstance(data, dict) and (
            'text' in data or 'rows' in data or any(isinstance(row, dict) and 'text' in row
                                                    for row in data.get('entries', [])))
        if not tool_result.normalize(resultado)["ok"]:
            self._repassar_resultado(nome, resultado)
            return

        if nome in ("fetch_page", "fetch_page_js") and texto.lstrip().startswith(("[Título:", "[URL:")):
            m = _RE_URL_RESULTADO.search(texto)
            if m:
                url = m.group(1).rstrip(".,;)")
                if url not in self._fontes:
                    self._fontes.append(url)

        elif nome == "write_file":
            m = _RE_ARQUIVO_SALVO.search(texto)
            if m and m.group(1) not in self._arquivos_salvos:
                self._arquivos_salvos.append(m.group(1))

        elif (
            nome in _FERRAMENTAS_QUE_LEEM_CONTEUDO
            and (nome != 'file_ops' or file_contents)
            and not texto.strip().lower().startswith(_PREFIXOS_ERRO)
            and texto.strip()
        ):
            self._leituras_ok += 1

        self._repassar_resultado(nome, resultado)

    def _min_fontes(self):
        return MIN_FONTES_SECAO if self.tipo == "secao" else MIN_FONTES

    def _min_chars(self):
        return MIN_CHARS_SECAO if self.tipo == "secao" else MIN_CHARS_RELATORIO

    def _validar_fim(self, texto):
        """Devolve uma mensagem dizendo o que falta, ou None se pode entregar."""
        if self.tipo in ("pesquisa", "secao"):
            if len(self._fontes) < self._min_fontes():
                return (
                    f"You have only opened {len(self._fontes)} page(s) with fetch_page "
                    f"so far. Open at least {self._min_fontes()} different pages (URLs from your "
                    "web_search results) before writing the report. Call fetch_page now."
                )
            if len(texto) < self._min_chars():
                return (
                    f"That report is only {len(texto)} characters; I need at least "
                    f"{self._min_chars()}. Rewrite it much longer: cover each page you "
                    "opened with several concrete facts (names, numbers, "
                    "versions, comparisons) taken from those pages. Do not summarize "
                    "in a few sentences."
                )

        elif self.tipo == "leitura":
            if self._leituras_ok == 0:
                return (
                    "You haven't successfully read anything yet. Use the file tools "
                    "first, then answer from what they return."
                )

        elif self.tipo == "escrita":
            esperados = self.arquivos_esperados or 1
            if len(self._arquivos_salvos) < esperados:
                return (
                    f"Only {len(self._arquivos_salvos)} file(s) were actually written "
                    f"so far; {esperados} expected. Call write_file for the remaining "
                    "ones (one call per file) before replying."
                )

        return None

    # -- entrega ---------------------------------------------------------

    @staticmethod
    def _limitar(texto):
        if len(texto) <= MAX_CHARS_RETORNO:
            return texto
        return texto[:MAX_CHARS_RETORNO].rstrip() + f"\n[...truncated, {len(texto)} chars total]"

    def _resultado_incompleto(self, motivo, parcial=""):
        partes = [f"[INCOMPLETE sub-agent result: {motivo}]"]
        if self._fontes:
            partes.append("Pages opened: " + ", ".join(self._fontes))
        if self._arquivos_salvos:
            partes.append("Files written: " + ", ".join(self._arquivos_salvos))
        if parcial:
            partes.append("Partial output:\n" + self._limitar(parcial))
        return "\n".join(partes)

    def _salvar_relatorio(self, relatorio):
        caminho = self.salvar_em
        if not isinstance(caminho, str) or not caminho:
            return "The report has no valid save path; it was NOT saved.\n\nReport text:\n\n" + self._limitar(relatorio)
        if not self.sobrescrever and os.path.exists(caminho):
            base, ext = os.path.splitext(caminho)
            n = 1
            while os.path.exists(f"{base} ({n}){ext}"):
                n += 1
            caminho = f"{base} ({n}){ext}"

        resultado = _save_report(self, caminho, relatorio)

        if resultado.startswith("Arquivo salvo em"):
            return (
                f"Report saved. {resultado} Pages opened: {len(self._fontes)}.\n\n"
                f"Start of the report:\n{relatorio[:500]}"
            )

        return (
            f"The report was written but could NOT be saved: {resultado}\n\n"
            f"Report text:\n{self._limitar(relatorio)}"
        )

    def _finalizar_entrega(self, texto):
        texto = _limpar_secao(texto)
        if self.tipo == "pesquisa":
            fontes = "\n".join(f"- {u}" for u in self._fontes)
            relatorio = f"{texto}\n\nSOURCES (pages actually opened):\n{fontes}"
            if self.salvar_em:
                return self._salvar_relatorio(relatorio)
            return self._limitar(relatorio)

        if self.tipo == "escrita":
            arquivos = "\n".join(f"- {p}" for p in self._arquivos_salvos)
            return self._limitar(f"{texto}\n\nFILES WRITTEN (confirmed by write_file):\n{arquivos}")

        return self._limitar(texto)

    def _summarize_context(self, messages):
        """Sub-agents compact locally: a model summary of fetched pages is a full
        extra prefill plus 1,200 output tokens, repeated up to three times per
        agent, and the agent's own history is re-read right after anyway."""
        from App.context_compaction import source, extractive
        return extractive(source(messages, self._context_summary))

    # -- escrita: reference_path injetado pelo código -----------------------

    def _executar_chamadas(self, chamadas):
        ajustadas = []
        invalidas = []
        for nome, args in chamadas:
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (json.JSONDecodeError, TypeError):
                    args = None
            if not isinstance(args, dict):
                invalidas.append(nome)
                continue
            if (
                nome in ("fetch_page", "fetch_page_js")
                and isinstance(args, dict)
                and "max_chars" not in args
            ):
                args = {**args, "max_chars": MAX_CHARS_PAGINA_SUBAGENTE}
            if (
                nome == "write_file"
                and self.arquivo_referencia
                and isinstance(args, dict)
                and "dados" in args
                and not args.get("reference_path")
            ):
                args = {**args, "reference_path": self.arquivo_referencia}
            ajustadas.append((nome, args))
        pedido = self.historico[-1] if self.historico else {}
        ids = [c.get("id") for c in pedido.get("tool_calls", [])] if pedido.get("role") == "assistant" else []
        antes = len(self.historico)
        resultado = super()._executar_chamadas(ajustadas) if ajustadas else None
        # Error results go after the batch (the base class maps identities from the
        # assistant call at historico[-1]) and take the identities left unanswered.
        usados = {m.get("tool_call_id") for m in self.historico[antes:]}
        livres = [i for i in ids if i and i not in usados]
        for nome in invalidas:
            mensagem = {"role": "tool", "tool_name": nome,
                        "content": f"Error: invalid JSON arguments for tool '{nome}'. Retry with a JSON object."}
            if livres:
                mensagem["tool_call_id"] = livres.pop(0)
            self.historico.append(mensagem)
        return resultado

    # -- loop --------------------------------------------------------------

    @task_turn
    def executar(self, instrucao):
        """Blocking. Runs the task to completion and returns the result text
        (always a string, never raises for model/tool problems)."""
        self.historico.append({"role": "user", "content": instrucao})

        rejeicoes = 0
        num_predict = NUM_PREDICT_SUBAGENTE
        ja_tentou_aumentar_predict = False
        empty_retry_used = False
        avisou_chamada_quebrada = False

        for _ in range(MAX_RODADAS[self.tipo]):
            execution.check()
            if self._cancelado.is_set():
                return self._resultado_incompleto("cancelled by the user")

            self._podar_historico()

            try:
                with inference_client(timeout=TIMEOUT_SUBAGENTE) as client:
                    corpo = client.chat(**{
                        "model": MODELO,
                        "messages": self.historico,
                        "tools": self._tools_envio,
                        "stream": False,
                        "think": THINK_SUBAGENTE,
                        "options": {
                            "temperature": TEMPERATURA_SUBAGENTE,
                            "num_predict": num_predict,
                            "num_ctx": NUM_CTX_SUBAGENTE,
                        },
                    }).model_dump(exclude_none=True)
                # A contagem real de tokens do prompt vira a régua da poda de
                # historico (mesma observação usada pelo núcleo).
                self._observar_tokens_reais(corpo.get('prompt_eval_count'),
                                            len(json.dumps(self.historico, ensure_ascii=False, default=str))
                                            + len(json.dumps(self._tools_envio, ensure_ascii=False, default=str)))

            except INFERENCE_ERRORS as e:
                detalhe = str(e)

                detalhe_lower = detalhe.lower()
                parece_truncamento = (
                    "invalid tool call arguments" in detalhe_lower
                    or "unexpected end of json" in detalhe_lower
                )
                if parece_truncamento and not ja_tentou_aumentar_predict:
                    num_predict = NUM_PREDICT_TOOL_RETRY
                    ja_tentou_aumentar_predict = True
                    continue

                return self._resultado_incompleto(f"model error: {detalhe[:200]}")

            mensagem = corpo.get("message")
            if not mensagem:
                if empty_retry_used:
                    return self._resultado_incompleto("model returned no answer after one retry")
                empty_retry_used = True
                num_predict = min(max(num_predict * 2, 4096), 16384)
                continue

            recover_tool_calls(mensagem, self._tools_envio)
            tool_calls = mensagem.get("tool_calls")
            if tool_calls:
                # Malformed entries cannot appear in the history: a tool result
                # without a matching call breaks the chat protocol on the next request.
                validas = [c for c in tool_calls if isinstance(c, dict) and isinstance(c.get("function"), dict)
                           and c["function"].get("name")]
                if validas:
                    self._append_tool_request({**mensagem, "tool_calls": validas})
                    self._executar_chamadas([(c["function"]["name"], c["function"].get("arguments", {}))
                                             for c in validas])
                if len(validas) < len(tool_calls):
                    self.historico.append({"role": "user", "content": (
                        "[Runtime note] A tool call in your last output was malformed (no function name) "
                        "and was not run. Call tools with a name and JSON object arguments.")})
                continue

            resposta = (mensagem.get("content") or "")
            if "</think>" in resposta:
                resposta = resposta.split("</think>")[-1]
            resposta = resposta.strip()

            manual = self._extrair_tool_call_manual(resposta)
            if manual:
                nome, args = manual
                # Recorded as a real call so its result has a matching identity.
                self._append_tool_request({"role": "assistant", "content": "", "tool_calls": [
                    {"type": "function", "function": {"name": nome, "arguments": args}}]})
                self._executar_chamadas([(nome, args)])
                continue

            if not avisou_chamada_quebrada and _PADRAO_TOOL_CALL_QUEBRADO.search(resposta):
                avisou_chamada_quebrada = True
                self.historico.append({
                    "role": "user",
                    "content": (
                        "Your last output looked like a broken tool call. If you need "
                        "a tool, call it correctly. Otherwise reply in plain text."
                    ),
                })
                continue

            if not resposta:
                if empty_retry_used:
                    return self._resultado_incompleto("model returned no answer after one retry")
                empty_retry_used = True
                num_predict = min(max(num_predict * 2, 4096), 16384)
                continue

            problema = self._validar_fim(resposta)
            if problema:
                rejeicoes += 1
                if rejeicoes > MAX_REJEICOES:
                    # Pesquisa com fontes reais abertas mas relatório curto:
                    # entrega (e salva, se houver salvar_em) em vez de devolver
                    # INCOMPLETE — senão o core principal acaba redigitando o
                    # texto por conta própria, sem as fontes.
                    if (
                        self.tipo in ("pesquisa", "secao")
                        and len(self._fontes) >= self._min_fontes()
                        and len(resposta) >= MIN_CHARS_FALLBACK
                    ):
                        return self._finalizar_entrega(resposta)
                    return self._resultado_incompleto(problema, parcial=resposta)
                self.historico.append({"role": "assistant", "content": resposta})
                self.historico.append({"role": "user", "content": problema})
                continue

            return self._finalizar_entrega(resposta)

        return self._resultado_incompleto("ran out of rounds")



def _parse_plano(texto, n):
    """Extrai a lista [{"titulo", "busca"}] do JSON devolvido pelo planejador.
    Devolve None se vier menos de 3 itens válidos."""
    m = re.search(r"\[.*\]", texto or "", re.DOTALL)
    if not m:
        return None
    try:
        dados = json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(dados, list):
        return None

    itens = []
    for d in dados:
        if not isinstance(d, dict):
            continue
        titulo = str(d.get("titulo") or "").strip()
        busca = str(d.get("busca") or "").strip()
        if titulo and busca:
            itens.append({"titulo": titulo, "busca": busca})

    return itens[:n] if len(itens) >= 3 else None


class PesquisaProfunda:
    """Pesquisa em seções: 1) o modelo planeja N subtópicos sobre COMO a coisa
    funciona por dentro; 2) cada subtópico roda num sub-agente "secao" próprio
    (contexto limpo, busca e páginas próprias); 3) o CÓDIGO junta as seções e as
    fontes e salva. Nenhuma etapa precisa caber num único contexto, e o texto
    final nunca passa pelo core principal.

    executar() devolve o resultado como string, ou None se o planejamento
    falhou (aí o chamador cai no sub-agente de pesquisa normal)."""

    def __init__(self, on_tool_start=None, on_tool_result=None, confirm=None,
                 salvar_em=None, sobrescrever=False, secoes=None):
        self._on_tool_start = on_tool_start or (lambda n, a: None)
        self._on_tool_result = on_tool_result or (lambda n, r: None)
        self._confirm = confirm or (lambda n, a: False)
        self.salvar_em = salvar_em
        self.sobrescrever = sobrescrever

        try:
            n = int(secoes or SECOES_PADRAO)
        except (TypeError, ValueError):
            n = SECOES_PADRAO
        self.secoes = max(3, min(n, SECOES_MAX))

        self._cancelado = threading.Event()
        self._atual = None
        self._project_folder = None  # Set by the caller (inherit_folders) before executar().
        self._session_folder = None

    def cancelar(self):
        """Safe to call from another thread."""
        self._cancelado.set()
        atual = self._atual
        if atual is not None:
            atual.cancelar()

    # -- planejamento ------------------------------------------------------

    def _planejar(self, instrucao):
        exemplo = (
            '[{"titulo": "Platters, heads and the actuator", "busca": '
            '"hard drive actuator voice coil head positioning"}, '
            '{"titulo": "Data encoding and error correction", "busca": '
            '"hard drive PRML encoding ECC sectors"}]'
        )
        prompt = (
            f"Request: {instrucao}\n\n"
            f"Break this into {self.secoes} sub-topics for a DEEP technical report. "
            "Each sub-topic must explain a specific mechanism or component of HOW "
            "the subject works internally: structure, data paths, algorithms, "
            "sizes, latencies, bandwidths, trade-offs. Do NOT include history, "
            "product generations or lineups, marketing, or generic overviews, "
            "unless the request explicitly asks for them. Sub-topics must not "
            "overlap. Stay INSIDE the subject: think of it as a machine and cover "
            "its internal blocks and how they cooperate (e.g. the compute units and "
            "what they are made of, the memory system, how work is scheduled and "
            "executed, specialized/fixed-function units, how work is dispatched to "
            "the device). Exclude applications, software frameworks and systems "
            "built around it (clusters, multi-device networks, CPU offloading).\n"
            'For each give "titulo" (short section title, in the language of '
            'the request) and "busca" (a web search query of 3-7 English '
            "technical keywords).\n"
            f"Example for 'how a hard drive works': {exemplo}\n"
            "Reply with the JSON array only."
        )

        for _ in range(2):
            try:
                with execution.helper_scope('research-planner'), inference_client(timeout=TIMEOUT_SUBAGENTE) as client:
                    response = client.chat(**{
                        "model": MODELO,
                        "messages": [
                            {"role": "system", "content": "You plan research. Reply with ONLY a JSON array and nothing else."},
                            {"role": "user", "content": prompt},
                        ],
                        "stream": False,
                        "think": THINK_SUBAGENTE,
                        "options": {
                            "temperature": 0.3,
                            "num_predict": NUM_PREDICT_PLANO,
                            "num_ctx": NUM_CTX_SUBAGENTE,
                        },
                    })
                texto = response.message.content or ""
            except INFERENCE_ERRORS:
                continue

            if "</think>" in texto:
                texto = texto.split("</think>")[-1]

            plano = _parse_plano(texto, self.secoes)
            if plano:
                return plano

        return None

    @staticmethod
    def _instrucao_secao(instrucao, item):
        return (
            f"ORIGINAL REQUEST: {instrucao}\n\n"
            "You are researching ONE section of a deep technical report.\n"
            f"Section: {item['titulo']}\n"
            f"Start with web_search for: {item['busca']} (you may run one more query "
            "with different keywords if the first results are poor). Then fetch at "
            "least 2 different pages from the results.\n"
            "Write ONLY this section, 350-600 words, in the language of the ORIGINAL "
            "REQUEST. Explain HOW it works: mechanisms, data flow, sizes, latencies, "
            "bandwidths and trade-offs, with the concrete numbers given in the pages. "
            "Do not write history, product generation lists, or an overview of the "
            "whole subject: other sections cover the rest. Stay inside how the subject "
            "itself works: do not write about its applications, its software ecosystem, "
            "or systems built around it (clusters, CPU offloading, serving frameworks) "
            "unless the section title is explicitly about that."
        )

    # -- execução ----------------------------------------------------------

    @staticmethod
    def _limitar(texto):
        if len(texto) <= MAX_CHARS_RETORNO_PROFUNDO:
            return texto
        return texto[:MAX_CHARS_RETORNO_PROFUNDO].rstrip() + f"\n[...truncated, {len(texto)} chars total]"

    def executar(self, instrucao):
        self._on_tool_start("planejar", {"secoes": self.secoes})
        plano = self._planejar(instrucao)
        if not plano:
            self._on_tool_result("planejar", "plano inválido, usando pesquisa normal")
            return None
        self._on_tool_result("planejar", " | ".join(p["titulo"] for p in plano))

        textos, fontes, falhas = [], [], []

        for i, item in enumerate(plano, 1):
            execution.check()
            if self._cancelado.is_set():
                break

            rotulo = f"seção {i}/{len(plano)}"
            self._on_tool_start(rotulo, {"titulo": item["titulo"]})

            sub = SubAgente(
                tipo="secao",
                on_tool_start=self._on_tool_start,
                on_tool_result=self._on_tool_result,
                confirm=self._confirm,
            )
            sub._action_conversation_id = getattr(self, '_action_conversation_id', None)
            sub._desktop_task_id = getattr(self, '_desktop_task_id', None)
            inherit_folders(sub, self)
            self._atual = sub
            try:
                resultado = sub.executar(self._instrucao_secao(instrucao, item))
            except Exception as e:
                resultado = f"[INCOMPLETE sub-agent result: {type(e).__name__}: {e}]"
            finally:
                self._atual = None

            ok = not resultado.startswith("[INCOMPLETE")
            self._on_tool_result(rotulo, f"{len(resultado)} chars" if ok else "falhou")

            if not ok:
                falhas.append(item["titulo"])
                continue

            titulo = item["titulo"].strip()
            bloco = (
                f"{titulo}\n{'=' * min(len(titulo), 70)}\n\n"
                f"{_limpar_secao(resultado)}\n\n"
                "Sources:\n" + "\n".join(f"- {u}" for u in sub._fontes)
            )
            textos.append(bloco)
            for u in sub._fontes:
                if u not in fontes:
                    fontes.append(u)

        if not textos:
            motivo = "cancelled by the user" if self._cancelado.is_set() else "no section could be completed"
            return f"[INCOMPLETE deep research: {motivo}]"

        relatorio = "\n\n".join(textos)
        if falhas:
            relatorio += "\n\n(Sections that could not be completed: " + "; ".join(falhas) + ")"

        if self._cancelado.is_set():
            return "[INCOMPLETE deep research: cancelled by the user]\n" + self._limitar(relatorio)

        resumo = f"Sections: {len(textos)}/{len(plano)}. Pages opened: {len(fontes)}."
        if self.salvar_em:
            return self._salvar(relatorio, resumo)
        return self._limitar(relatorio)

    def _salvar(self, relatorio, resumo):
        caminho = self.salvar_em
        if not isinstance(caminho, str) or not caminho:
            return "The report has no valid save path; it was NOT saved.\n\nReport text:\n\n" + self._limitar(relatorio)
        if not self.sobrescrever and os.path.exists(caminho):
            base, ext = os.path.splitext(caminho)
            n = 1
            while os.path.exists(f"{base} ({n}){ext}"):
                n += 1
            caminho = f"{base} ({n}){ext}"

        resultado = _save_report(self, caminho, relatorio)

        if resultado.startswith("Arquivo salvo em"):
            return f"Report saved. {resultado} {resumo}\n\nStart of the report:\n{relatorio[:500]}"

        return (
            f"The report was written but could NOT be saved: {resultado}\n\n"
            f"Report text:\n{self._limitar(relatorio)}"
        )
