# pyright: reportAttributeAccessIssue=false
# (mixin: attributes come from VernaCore.__init__, which pyright cannot see here)
"""Checks that a final answer really delivered what the user asked for:
requested files exist, reports are not retyped summaries, agents finished.

Mixed into App.verna_core.VernaCore; methods use state set in its __init__.
"""
import os
import re
import json


class DeliveryChecksMixin:
    _RE_CAMINHO_PEDIDO = re.compile(r'[A-Za-z]:\\[^\s"<>|?*]*\.\w{1,5}')
    @staticmethod
    def _delivery_paths(text):
        path_term = re.compile(r'(?<![\w.])(?:[\w-]+:[\\/])?(?:[\w.@-]+[\\/])*[\w@-][\w.@-]*\.[a-zA-Z][a-zA-Z0-9]{0,7}\b')

        text = re.sub(r'https?://\S+', '', text)
        quoted = []
        def add_quoted(match):
            path = match[1].strip()
            if path_term.search(path) and re.search(r'\.[a-zA-Z][a-zA-Z0-9]{0,7}$', path):
                quoted.append(path)
                return ''
            return match[0]
        text = re.sub(r'[`"]([^`"\n]+)[`"]', add_quoted, text)
        # Unquoted bare names must look like files: "Node.js", "Vue.js",
        # "example.com" or "e.g." are not deliverables (they made every such
        # turn "unverified" and blocked autonomous completion). Quoted names
        # and anything with a folder or drive stay explicit.
        bare = [term for term in path_term.findall(text) if DeliveryChecksMixin._looks_like_file(term)]
        return list(dict.fromkeys(quoted + bare))

    _DOMAIN_SUFFIXES = frozenset({'com', 'org', 'net', 'io', 'br', 'gov', 'edu', 'dev', 'ai', 'co', 'me',
                                  'info', 'xyz', 'us', 'uk', 'pt', 'eu', 'tv', 'gg'})
    _LIBRARY_NAMES = frozenset({'node', 'vue', 'next', 'nuxt', 'three', 'd3', 'express', 'react', 'angular',
                                'ember', 'chart', 'p5', 'backbone', 'alpine', 'solid', 'socket', 'deno',
                                'nest', 'meteor', 'knockout', 'anime', 'paper', 'matter', 'tone', 'pixi',
                                'babylon', 'phaser', 'moment', 'day', 'leaflet', 'cannon', 'ammo', 'brain'})

    @staticmethod
    def _looks_like_file(term):
        if re.search(r'[\\/]', term):
            return True
        stem, _, extension = term.rpartition('.')
        extension = extension.lower()
        if term.lower() in {'e.g', 'i.e'} or extension in DeliveryChecksMixin._DOMAIN_SUFFIXES:
            return False
        return not (extension == 'js' and stem.lower() in DeliveryChecksMixin._LIBRARY_NAMES)

    def _delivery_requirements(self):
        request = (self._task_state or {}).get('original_request', getattr(self, '_current_turn_text', ''))
        file_intent = (r'create|save|write|generate|export|download|produce|edit|modify|update|'
                       r'delete|remove|crie|criar|salve|salvar|grave|gravar|escreva|escrever|'
                       r'gere|gerar|produza|produzir|exporte|exportar|baixe|baixar|edite|editar|'
                       r'altere|alterar|atualize|atualizar|apague|apagar|exclua|excluir|remova|remover')
        other_intent = (r'read|open|inspect|preserve|keep|use|explain|describe|test|validate|'
                        r'leia|abra|inspecione|preserve|mantenha|use|explique|descreva|teste|valide')
        action_clause = re.compile(rf'^\s*(?:(?:please|can you|could you|por favor|você pode|pode)\s*,?\s*)?'
                                   rf'(?:{file_intent})\b\s+(.+)', re.I)
        file_term = re.compile(r'\b(?:files?|artifacts?|arquivos?|artefatos?|pdfs?|planilhas?|spreadsheets?)\b', re.IGNORECASE)
        clauses = re.split(rf'[;\n]|(?<=[.!?])\s+|\s+(?:and|then|e|depois|em seguida)\s+(?=(?:{file_intent}|{other_intent})\b)',
                           request, flags=re.I)
        requested = False
        targets = []
        newline_targets = {}
        for clause in clauses:
            match = action_clause.match(clause)
            if not match:
                continue
            delivery = re.split(r'\b(?:using|from|based on|without|usando|a partir de|sem)\b',
                                match[1], maxsplit=1, flags=re.I)[0]
            named = self._delivery_paths(delivery)
            requested |= bool(named or file_term.search(delivery))
            targets.extend(named)
            prose = re.sub(r'[`"][^`"\n]*[`"]', '', delivery)
            newline = re.search(
                r'\b(?:and (?:a |one )?(?:final |trailing )?newline|'
                r'(?:ends?|ending|terminate[ds]?) (?:with|in) (?:a |one )?(?:final |trailing )?(?:newline|line break)|'
                r'(?:a |one |single )?(?:final|trailing) (?:newline|line break)|'
                r'(?:e (?:uma )?quebra de linha|quebra de linha (?:final|no final)))\b', prose, re.I)
            if newline and not re.search(r'\b(?:no|without|literal|sem)\s+(?:(?:a|uma)\s+)?(?:(?:final|trailing)\s+)?(?:newline|line break|quebra)', prose, re.I):
                for target in named:
                    newline_targets[target] = bool(re.search(r'\b(?:one|single|exatamente uma|uma única)\b',
                                                             newline[0], re.I))
        return requested, targets, newline_targets

    def _claims_file_delivery(self, text):
        file_term = re.compile(r'\b(?:files?|artifacts?|arquivos?|artefatos?|pdfs?|planilhas?|spreadsheets?)\b', re.IGNORECASE)
        changed = (
            r'created|saved|generated|exported|downloaded|edited|modified|updated|deleted|removed|'
            r'criad[oa]s?|salv[oa]s?|gravado|gerad[oa]s?|exportad[oa]s?|baixad[oa]s?|'
            r'editad[oa]s?|alterad[oa]s?|atualizad[oa]s?|exclu[ií]d[oa]s?|removid[oa]s?|'
            r'criei|salvei|gerei|gravei|editei|alterei|atualizei|removi|apaguei')
        for clause in re.split(r'\n|(?<=[.!?])\s+', text):
            clause = clause.lstrip(' -*#')
            if not (file_term.search(clause) or self._delivery_paths(clause)):
                continue
            if re.match(rf'^(?:(?:I|we|eu)\s+)?(?:{changed})\b', clause, re.I):
                return True
            if re.search(rf'\b(?:was|were|is now|foi|foram|está)\s+(?:{changed})\b', clause, re.I):
                return True
            if re.search(rf'\b(?:{changed})\s*[.!:]?\s*$', clause, re.I):
                return True
        return False

    def _check_delivery(self, answer, *, autonomous=False):
        """Bind filesystem completion claims to current bytes and the requested target."""
        requested, targets, newline_targets = self._delivery_requirements()
        claimed = self._claims_file_delivery(answer)
        if not targets and claimed:
            targets = self._delivery_paths(answer)
        active = not autonomous and bool(self._active_agents_error())
        if self._verification is None:
            return {'verification': 'unverified' if requested or claimed or active else 'not_applicable', 'evidence': []}, None
        snapshots = {}
        current = self._verification.current(snapshots)
        changed = self._verification.changed(current)
        receipts = self._verification.artifact_receipts
        if not (requested or claimed or changed or active or self._failed_mutations or self._verification.receipt):
            return {'verification': 'not_applicable', 'evidence': []}, None
        evidence = []
        for path in sorted(changed):
            digest = current.get(path)
            receipt = receipts.get(path, {})
            if receipt.get('passed') and receipt.get('sha256') == digest:
                evidence.append({'kind': 'artifact', 'path': path, 'sha256': digest})
        verification_error = self._verification.completion_error(current, snapshots)
        if verification_error is None and self._verification.receipt:
            evidenced_paths = {entry['path'] for entry in evidence}
            evidence.extend({'kind': 'tests', 'path': path, 'sha256': current[path]}
                            for path in sorted(changed & current.keys() - evidenced_paths))
            if not changed and not (requested or claimed):
                evidence.append({'kind': 'tests', 'path': self._verification.receipt['project'], 'sha256': None})
        root = self._verification.root
        relevant = {os.path.normcase(str((root / target).resolve())) for target in targets}
        actual = {os.path.normcase(entry['path']) for entry in evidence}
        unmet_delivery = ((requested or claimed) and (not evidence or not relevant <= actual))
        detail = None
        for target, single in newline_targets.items():
            path = (root / target).resolve()
            if str(path) not in current:
                continue
            with path.open('rb') as stream:
                stream.seek(0, os.SEEK_END)
                stream.seek(max(0, stream.tell() - 4))
                ending = stream.read()
            newline_count = ending.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
            if not newline_count.endswith(b'\n') or (single and newline_count.endswith(b'\n\n')):
                unmet_delivery = True
                detail = f'{target}: the actual file must end with {"exactly one newline" if single else "a newline"}.'
                break
        verified = (bool(evidence) and not unmet_delivery and verification_error is None
                    and not self._failed_mutations and not active)
        outcome = {'verification': 'verified' if verified else 'unverified', 'evidence': evidence[:120]}
        if detail:
            outcome['verification_detail'] = detail
        return outcome, detail or verification_error

    def _active_agents_error(self):
        active = self._agent_team.active_descendants(self._agent_id) if self._agent_team else []
        if active:
            return ('Relevant agents still active: ' + ', '.join(active)
                    + '. Use agent_team wait and inspect results, or explicitly cancel '
                      'them and wait for cancellation acknowledgement before finishing.')
        return None

    def _completion_error(self, answer=''):
        """Evidence and actual outstanding work required for autonomous completion."""
        errors = []
        evidence = (self._task_state or {}).get('verification')
        if evidence and evidence.get('overflow'):
            errors.append('Previous task changed more files than the checkpoint could retain. '
                          'Inspect the original action history and verify the complete affected project before finishing.')
        if self._plan:
            pending = [item['step'] for item in self._plan['plan'] if item['status'] != 'completed']
            if pending:
                errors.append('Plan still has pending work: ' + '; '.join(pending)
                              + '. Continue it, then update_plan with the observed progress.')
        active = self._active_agents_error()
        if active:
            errors.append(active)
        from tools.process_session import active_sessions, pending_outcomes
        sessions = active_sessions()
        if sessions:
            errors.append('Commands still running: ' + ', '.join(sessions)
                          + '. Use process_session to poll their output and finish or terminate them.')
        pending = pending_outcomes()
        if pending:
            errors.append('Command exit results not yet inspected: ' + ', '.join(pending)
                          + '. Use process_session(action="poll") to inspect the actual exit result.')
        if self._failed_mutations:
            errors.append('Unresolved failed/declined mutations: '
                          + json.dumps(list(self._failed_mutations.values()), ensure_ascii=False))
        delivery, verification_error = self._check_delivery(answer, autonomous=True)
        if verification_error:
            errors.append(verification_error)
        self._completion_evidence = delivery
        if delivery['verification'] == 'unverified' and not errors:
            errors.append('The requested or claimed delivery has no matching verified evidence. '
                          'Produce and verify the requested target, or finish with status incomplete.')
        return '\n'.join(errors) or None

    def _caminho_do_pedido(self):
        """Procura, nas mensagens do usuário (da mais recente pra trás), um
        caminho absoluto de arquivo do Windows. Existe pra não depender do
        modelo lembrar de passar salvar_em quando o Hiro já deu o caminho."""
        # Only the current request counts: an old "leia C:\docs\contrato.pdf",
        # a retrieved excerpt or an attachment block must never become the
        # file a new research report is written over. Only text-like targets.
        pedido = getattr(self, '_mensagem_tarefa', None) or {}
        achados = [c for c in self._RE_CAMINHO_PEDIDO.findall(pedido.get("content") or "")
                   if os.path.splitext(c)[1].lower() in self._TEXT_REPORT_EXTENSIONS]
        return achados[-1] if achados else None

    _TEXT_REPORT_EXTENSIONS = frozenset({'.md', '.txt', '.markdown', '.rst', '.html', '.htm', '.csv', '.json'})

    def _parece_relatorio(self, conteudo):
        """True se 'conteudo' é, em essência, o relatório pendente redigitado
        ou resumido pelo modelo (vocabulário em comum alto)."""
        if not self._relatorio_pendente or not isinstance(conteudo, str):
            return False
        palavras = set(re.findall(r"\w{5,}", conteudo.lower()))
        if len(palavras) < 15:
            return False
        # The swap restores a report the model retyped or shortened on its own.
        # When the user asked for a summary/excerpt, the shorter text is the point.
        pedido = (getattr(self, '_mensagem_tarefa', None) or {}).get('content') or ''
        if (len(conteudo) < 0.8 * len(self._relatorio_pendente)
                and re.search(r'\b(?:resum\w*|sum[aá]ri\w*|summar\w*|short|brief|tl;?dr|curt[oa]s?|breve)\b', pedido, re.I)):
            return False
        ref = set(re.findall(r"\w{5,}", self._relatorio_pendente.lower()))
        return len(palavras & ref) / len(palavras) >= 0.6
