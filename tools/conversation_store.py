"""
tools/conversation_store.py (helper interno, não é uma tool exposta ao modelo)

Persistência de múltiplas conversas pra UI (verna_core.py / verna_ui_bridge.py),
mesmo padrão SQLite do notes.py/reminders.py/page_cache.py.

Tabelas principais:
  conversations(id, titulo, criado_em, atualizado_em)
  mensagens(id, conversation_id, role, content, criado_em)
  working_history(conversation_id, message_count, saved_at, data)

``mensagens`` guarda só os turnos 'user' e 'assistant' (o que a UI mostra).
``working_history`` guarda as mensagens de trabalho do modelo (chamadas e
resultados de ferramentas incluídos) depois de cada turno, para que reabrir a
conversa depois de reiniciar continue de onde parou; vale só enquanto o
transcript tiver o mesmo número de mensagens (senão volta ao texto).

Não é descoberto pelo tools/registry.py como tool porque não define
SCHEMA/run nem SCHEMAS/DISPATCH.
"""

import os
import json
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager

from tools.toolkit_support import DATA_DIR

# Conversations live beside the workspace/actions data that reference their
# IDs; the old file in the source folder is adopted once (tools/data_location.py).
LEGACY_DB_PATH = os.path.join(os.path.dirname(__file__), "conversations.db")
DEFAULT_DB_PATH = str(DATA_DIR / "conversations.db")
DB_PATH = DEFAULT_DB_PATH
_READY = set()

TITULO_PADRAO = "Nova conversa"
TAMANHO_TITULO_AUTO = 48
TAMANHO_PREVIEW = 80
_STOPWORDS = {"a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "em", "na", "no", "nas", "nos", "um", "uma", "que", "com", "para", "por", "me", "eu", "voce", "voces", "ela", "ele", "isso", "isto", "aquele", "aquela", "sobre", "como", "qual", "quais", "quando", "onde", "mais", "outro", "outra", "outros", "outras", "chat", "chats", "conversa", "conversas", "falamos", "falei", "lembra", "lembrar", "the", "and", "for", "you", "what", "that", "from", "this", "about"}
# Conversational filler: "great. Thanks, Verna" matched three of these and pulled an unrelated
# chat's excerpt into the prompt, where it stayed for the rest of the conversation.
_STOPWORDS |= {"verna", "great", "thanks", "thank", "like", "just", "now", "can", "could", "would", "will",
               "want", "need", "make", "done", "did", "yes", "okay", "please", "pls", "keep", "going", "work",
               "working", "also", "then", "there", "here", "have", "has", "but", "not", "all", "are", "was",
               "your", "our", "they", "them", "how", "why", "who", "which", "some", "any", "get", "got", "know",
               "think", "really", "very", "much", "good", "nice", "cool", "sure", "well", "still", "even",
               "more", "let", "lets", "one", "too", "into", "out", "with", "been", "were", "its", "it's", "dont",
               "didn", "doesn", "isn", "what's", "that's", "should", "sim", "obrigado", "valeu", "beleza"}


def _termos(texto):
    normalizado = unicodedata.normalize("NFKD", texto.casefold())
    normalizado = "".join(c for c in normalizado if not unicodedata.combining(c))
    return {t for t in re.findall(r"[a-z0-9_]+", normalizado)
            if len(t) >= 3 and t not in _STOPWORDS}


def _trecho_relevante(content, termos, limite=1200):
    if len(content) <= limite:
        return content
    normalizado = unicodedata.normalize("NFKD", content.casefold())
    normalizado = "".join(c for c in normalizado if not unicodedata.combining(c))
    posicoes = [normalizado.find(t) for t in termos if normalizado.find(t) >= 0]
    inicio = max(0, min(posicoes) - 200) if posicoes else 0
    fim = min(len(content), inicio + limite)
    return ("..." if inicio else "") + content[inicio:fim] + ("..." if fim < len(content) else "")


def _prepare(conn):
    """Schema, indexes, search and WAL once per database file per process."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            criado_em REAL NOT NULL,
            atualizado_em REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mensagens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            criado_em REAL NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute('''CREATE TABLE IF NOT EXISTS message_attachments (
        message_id INTEGER NOT NULL,path TEXT NOT NULL,name TEXT NOT NULL,
        PRIMARY KEY(message_id,path),FOREIGN KEY(message_id) REFERENCES mensagens(id) ON DELETE CASCADE)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS conversation_branches (
        child_id INTEGER PRIMARY KEY,source_conversation_id INTEGER NOT NULL,source_message_id INTEGER NOT NULL,
        source_title TEXT NOT NULL,FOREIGN KEY(child_id) REFERENCES conversations(id) ON DELETE CASCADE)''')
    # The model's working messages (tool calls and results included) for resuming a
    # conversation after a restart; valid only while the transcript has message_count messages.
    conn.execute('''CREATE TABLE IF NOT EXISTS working_history (
        conversation_id INTEGER PRIMARY KEY, message_count INTEGER NOT NULL, saved_at REAL NOT NULL,
        data TEXT NOT NULL, FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)''')
    conn.execute('CREATE INDEX IF NOT EXISTS messages_conversation_id ON mensagens(conversation_id,id)')
    conn.execute('CREATE INDEX IF NOT EXISTS conversations_updated ON conversations(atualizado_em DESC,id DESC)')
    _ensure_search(conn)
    conn.commit()
    conn.execute("PRAGMA journal_mode=WAL")


@contextmanager
def _conectar():
    if DB_PATH == DEFAULT_DB_PATH and not os.path.exists(DB_PATH):
        from tools.data_location import adopt_legacy_database
        adopt_legacy_database(LEGACY_DB_PATH, DB_PATH)
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        # Six DDL statements and a sqlite_master probe ran on every call; the
        # cheap table check below still notices a file replaced while running.
        if DB_PATH not in _READY or conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_search'").fetchone() is None:
            _prepare(conn)
            _READY.add(DB_PATH)
        conn.execute("PRAGMA synchronous=NORMAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def criar_conversa(titulo=None):
    agora = time.time()
    titulo = (titulo or TITULO_PADRAO).strip() or TITULO_PADRAO

    with _conectar() as conn:
        cursor = conn.execute(
            "INSERT INTO conversations (titulo, criado_em, atualizado_em) VALUES (?, ?, ?)",
            (titulo, agora, agora),
        )
        return cursor.lastrowid


def conversa_existe(conversation_id):
    with _conectar() as conn:
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
    return row is not None


def listar_conversas(limite=None, antes=None):
    """Mais recentemente atualizada primeiro, com um preview curto da
    última mensagem de cada conversa."""
    with _conectar() as conn:
        pagination = ''
        params = []
        if antes is not None:
            pagination = ' WHERE (c.atualizado_em,c.id) < (?,?)'
            params.extend(antes)
        pagination += ' ORDER BY c.atualizado_em DESC,c.id DESC'
        if limite is not None:
            pagination += ' LIMIT ?'
            params.append(max(1, min(200, int(limite))))
        conversas = conn.execute(
            """SELECT c.id, c.titulo, c.atualizado_em,
                      (SELECT m.content FROM mensagens m
                       WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1)
               FROM conversations c""" + pagination, params
        ).fetchall()

        resultado = []
        for conv_id, titulo, atualizado_em, ultima_content in conversas:
            preview = ""
            if ultima_content:
                preview = ultima_content.strip().replace("\n", " ")
                if len(preview) > TAMANHO_PREVIEW:
                    preview = preview[:TAMANHO_PREVIEW].rstrip() + "..."

            resultado.append({
                "id": conv_id,
                "titulo": titulo,
                "atualizado_em": atualizado_em,
                "preview": preview,
            })

    return resultado


def obter_mensagens(conversation_id, limite=None, antes=None):
    with _conectar() as conn:
        where = 'conversation_id=?' + (' AND id<?' if antes is not None else '')
        params = [conversation_id] + ([int(antes)] if antes is not None else [])
        sql = 'SELECT id, role, content FROM mensagens WHERE ' + where
        if limite is not None:
            sql += ' ORDER BY id DESC LIMIT ?'
            params.append(max(1, min(200, int(limite))))
        else:
            sql += ' ORDER BY id'
        rows = conn.execute(sql, params).fetchall()
        if limite is not None:
            rows.reverse()

        ids = [r[0] for r in rows]
        files = conn.execute('SELECT message_id,path,name FROM message_attachments WHERE message_id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall() if ids else []
    result=[{"id": msg_id, "role": role, "content": content} for msg_id, role, content in rows]
    by_id={m['id']:m for m in result}
    for msg_id,path,name in files: by_id[msg_id].setdefault('attachments',[]).append({'path':path,'name':name})
    return result


def localizar_mensagem(message_id):
    with _conectar() as conn:
        row = conn.execute('SELECT conversation_id FROM mensagens WHERE id=?', (int(message_id),)).fetchone()
        if not row:
            return None
        index = conn.execute('SELECT COUNT(*) FROM mensagens WHERE conversation_id=? AND id<?', (row[0], int(message_id))).fetchone()[0]
    return {'conversation_id': row[0], 'message_id': int(message_id), 'message_index': index}


def pagina_mensagens(conversation_id, offset=None, limite=120):
    limite = max(1, min(200, int(limite)))
    with _conectar() as conn:
        total = conn.execute('SELECT COUNT(*) FROM mensagens WHERE conversation_id=?', (conversation_id,)).fetchone()[0]
        offset = max(0, total - limite) if offset is None else max(0, min(total, int(offset)))
        rows = conn.execute('SELECT id,role,content FROM mensagens WHERE conversation_id=? ORDER BY id LIMIT ? OFFSET ?',
                            (conversation_id, limite, offset)).fetchall()
        ids = [r[0] for r in rows]
        files = conn.execute('SELECT message_id,path,name FROM message_attachments WHERE message_id IN (' + ','.join('?' for _ in ids) + ')', ids).fetchall() if ids else []
    items = [{'id': mid, 'role': role, 'content': content} for mid, role, content in rows]
    by_id = {m['id']: m for m in items}
    for mid, path, name in files:
        by_id[mid].setdefault('attachments', []).append({'path': path, 'name': name})
    return {'items': items, 'offset': offset, 'total': total, 'has_more': offset > 0}


def ramificar(message_id):
    """Copy a saved prefix atomically; reuse file references and never run tools."""
    now=time.time()
    with _conectar() as conn:
        conn.execute('BEGIN IMMEDIATE')
        source=conn.execute('SELECT m.conversation_id,c.titulo,m.criado_em,m.role FROM mensagens m JOIN conversations c ON c.id=m.conversation_id WHERE m.id=?',(int(message_id),)).fetchone()
        if not source: raise ValueError('Mensagem de origem não encontrada')
        child=conn.execute('INSERT INTO conversations(titulo,criado_em,atualizado_em) VALUES(?,?,?)',('Ramificação · '+source[1][:150],now,now)).lastrowid
        rows=conn.execute('SELECT id,role,content,criado_em FROM mensagens WHERE conversation_id=? AND id<=? ORDER BY id',(source[0],int(message_id))).fetchall()
        for old_id,role,content,created in rows:
            new_id=conn.execute('INSERT INTO mensagens(conversation_id,role,content,criado_em) VALUES(?,?,?,?)',(child,role,content,created)).lastrowid
            conn.execute('INSERT INTO message_attachments SELECT ?,path,name FROM message_attachments WHERE message_id=?',(new_id,old_id))
        conn.execute('INSERT INTO conversation_branches VALUES(?,?,?,?)',(child,source[0],int(message_id),source[1]))
    return {'conversation_id':child,'source_conversation_id':source[0],'source_message_id':int(message_id),'source_time':source[2],'source_role':source[3]}


def relacoes(conversation_id):
    with _conectar() as conn:
        rows=conn.execute('''SELECT b.child_id,b.source_conversation_id,b.source_message_id,
            COALESCE(p.titulo,b.source_title),c.titulo,p.id
            FROM conversation_branches b JOIN conversations c ON c.id=b.child_id
            LEFT JOIN conversations p ON p.id=b.source_conversation_id
            WHERE b.child_id=? OR b.source_conversation_id=? ORDER BY b.child_id LIMIT 100''',(conversation_id,conversation_id)).fetchall()
    values=[{'conversation_id':child,'source_conversation_id':parent,'source_message_id':message,'source_title':source_title,'title':title,'source_available':available is not None}
            for child,parent,message,source_title,title,available in rows]
    return {'origin':next((r for r in values if r['conversation_id']==conversation_id),None),'children':[r for r in values if r['source_conversation_id']==conversation_id]}


def _ensure_search(conn):
    """One-time FTS migration; triggers keep edits, titles and deletions in sync."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='message_search'").fetchone():
        return
    conn.execute('BEGIN IMMEDIATE')
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='message_search'").fetchone():
        conn.rollback()  # Another connection migrated first; never leave this transaction open.
        return
    conn.execute('''CREATE VIRTUAL TABLE message_search USING fts5(content,title,
        tokenize="unicode61 remove_diacritics 2 tokenchars '_'")''')
    conn.execute('''INSERT INTO message_search(rowid,content,title)
        SELECT m.id,m.content,c.titulo FROM mensagens m JOIN conversations c ON c.id=m.conversation_id''')
    conn.execute('''CREATE TRIGGER message_search_insert AFTER INSERT ON mensagens BEGIN
        INSERT INTO message_search(rowid,content,title) VALUES(new.id,new.content,(SELECT titulo FROM conversations WHERE id=new.conversation_id)); END''')
    conn.execute('''CREATE TRIGGER message_search_delete AFTER DELETE ON mensagens BEGIN
        DELETE FROM message_search WHERE rowid=old.id; END''')
    conn.execute('''CREATE TRIGGER message_search_update AFTER UPDATE OF content ON mensagens BEGIN
        UPDATE message_search SET content=new.content WHERE rowid=new.id; END''')
    conn.execute('''CREATE TRIGGER message_search_title AFTER UPDATE OF titulo ON conversations BEGIN
        UPDATE message_search SET title=new.titulo WHERE rowid IN (SELECT id FROM mensagens WHERE conversation_id=new.id); END''')


def contar_mensagens(conversation_id):
    with _conectar() as conn:
        return conn.execute('SELECT COUNT(*) FROM mensagens WHERE conversation_id=?', (conversation_id,)).fetchone()[0]


def buscar_mensagens(query, excluir_conversa=None, limite=5, projeto_da_conversa=None, filtro_projeto='all', offset=0):
    """Indexed exact-term ranking, bounded SQL results and stable relevance/id order."""
    termos = set(sorted(_termos(query), key=lambda t: (-len(t), t))[:32])
    if not termos:
        return []
    limite = max(1, min(int(limite), 201))
    offset = max(0, int(offset))
    links, target_project = {}, None
    if projeto_da_conversa is not None or filtro_projeto != 'all':
        from tools.workspace_store import project_members
        links, target_project = project_members(projeto_da_conversa)
    def allowed(conv_id):
        return ((projeto_da_conversa is None or links.get(conv_id) == target_project)
                and (filtro_projeto == 'all' or (links.get(conv_id) or '') == filtro_projeto))
    with _conectar() as conn:
        conn.create_function('scope_allowed', 1, allowed)
        selects = ' UNION ALL '.join('SELECT rowid AS id FROM message_search WHERE message_search MATCH ?' for _ in termos)
        params = ['"' + term.replace('"', '""') + '"' for term in sorted(termos)]
        params.extend([excluir_conversa, excluir_conversa, limite, offset])
        rows = conn.execute('''WITH hits AS (''' + selects + '''), ranked AS (
            SELECT h.id,COUNT(*) AS score FROM hits h JOIN mensagens m ON m.id=h.id
            WHERE (? IS NULL OR m.conversation_id != ?) AND scope_allowed(m.conversation_id)
            GROUP BY h.id ORDER BY score DESC,h.id DESC LIMIT ? OFFSET ?)
            SELECT m.id,m.conversation_id,c.titulo,m.role,m.content,m.criado_em
            FROM ranked r JOIN mensagens m ON m.id=r.id JOIN conversations c ON c.id=m.conversation_id
            ORDER BY r.score DESC,r.id DESC''', params).fetchall()
    encontrados = []
    for msg_id, conv_id, titulo, role, content, criado_em in rows:
        if projeto_da_conversa is not None and links.get(conv_id) != target_project:
            continue
        if filtro_projeto != 'all' and (links.get(conv_id) or '') != filtro_projeto:
            continue
        comuns = termos & (_termos(titulo) | _termos(content))
        if not comuns:
            continue
        # Prefer messages matching more query terms; newer turns break ties.
        encontrados.append({
            "conversation_id": conv_id, "message_id": msg_id, "titulo": titulo, "role": role,
            "content": _trecho_relevante(content, comuns), "criado_em": criado_em,
            "termos_correspondentes": sorted(comuns),
        })
    return encontrados


def pagina_busca(query, limite=20, offset=0, **kwargs):
    limite = max(1, min(200, int(limite)))
    offset = max(0, int(offset))
    values = buscar_mensagens(query, limite=limite + 1, offset=offset, **kwargs)
    return {'items': values[:limite], 'next_offset': offset + limite if len(values) > limite else None,
            'has_more': len(values) > limite}


def obter_trecho_conversa(conversation_id, limite=12, *, before_id=None,
                         message_id=None, content_offset=0, max_chars=4000):
    """Read saved turns with ID and content pagination, scoped in SQL.

    Existing callers retain the original response keys and 4000-character
    previews. Exact-message reads can recover every character without loading
    an entire long message into the tool's response.
    """
    limite = max(1, min(int(limite), 40))
    for name, value in (('before_id', before_id), ('message_id', message_id)):
        if value is not None and (type(value) is not int or value < 1):
            raise ValueError(f'{name} must be a positive integer')
    if before_id is not None and message_id is not None:
        raise ValueError('Supply before_id or message_id, not both')
    if type(content_offset) is not int or content_offset < 0:
        raise ValueError('content_offset must be a nonnegative integer')
    if content_offset and message_id is None:
        raise ValueError('content_offset requires message_id for an exact message')
    if type(max_chars) is not int or not 1 <= max_chars <= 12000:
        raise ValueError('max_chars must be between 1 and 12000')
    page_chars = max_chars if message_id is not None else min(max_chars, 4000)
    with _conectar() as conn:
        row = conn.execute(
            "SELECT id, titulo, atualizado_em FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        if row is None:
            return None
        where, values = 'conversation_id = ?', [conversation_id]
        if message_id is not None:
            where += ' AND id = ?'
            values.append(message_id)
        elif before_id is not None:
            where += ' AND id < ?'
            values.append(before_id)
        # SQLite slices Unicode text in characters, matching the exposed offsets.
        messages = conn.execute(
            'SELECT id,role,substr(content,?,?),length(content),criado_em FROM mensagens WHERE '
            + where + ' ORDER BY id DESC LIMIT ?',
            [content_offset + 1, page_chars, *values, 1 if message_id is not None else limite + 1],
        ).fetchall()
    more = message_id is None and len(messages) > limite
    messages = messages[:limite]
    if message_id is not None and messages and content_offset > messages[0][3]:
        raise ValueError('content_offset is past the end of this message')
    output = []
    for identity, role, content, total, created in reversed(messages):
        end = content_offset + len(content)
        output.append({'id': identity, 'message_id': identity, 'role': role,
                       'content': content, 'criado_em': created,
                       'content_offset': content_offset, 'total_chars': total,
                       'next_content_offset': end if end < total else None,
                       'content_truncated': end < total})
    return {'id': row[0], 'titulo': row[1], 'atualizado_em': row[2], 'mensagens': output,
            'found': bool(output) if message_id is not None else True,
            'has_more': more, 'next_before_id': output[0]['id'] if more else None}


def _definir_titulo_automatico(conn, conversation_id, primeiro_texto_usuario):
    titulo = primeiro_texto_usuario.strip().replace("\n", " ")
    if len(titulo) > TAMANHO_TITULO_AUTO:
        titulo = titulo[:TAMANHO_TITULO_AUTO].rstrip() + "..."
    if titulo:
        conn.execute(
            "UPDATE conversations SET titulo = ? WHERE id = ?",
            (titulo, conversation_id),
        )


def adicionar_mensagem(conversation_id, role, content, attachments=None):
    if role not in ("user", "assistant"):
        return
    if not content or not content.strip():
        return

    agora = time.time()

    with _conectar() as conn:
        cursor = conn.execute(
            "INSERT INTO mensagens (conversation_id, role, content, criado_em) VALUES (?, ?, ?, ?)",
            (conversation_id, role, content, agora),
        )
        conn.execute(
            "UPDATE conversations SET atualizado_em = ? WHERE id = ?",
            (agora, conversation_id),
        )

        if role == "user":
            for path in list(dict.fromkeys(attachments or []))[:30]:
                if isinstance(path,str):
                    name=re.sub(r'^[a-f0-9]{32,64}-','',os.path.basename(path),flags=re.I)
                    conn.execute('INSERT OR IGNORE INTO message_attachments VALUES(?,?,?)',(cursor.lastrowid,path,name))
            row = conn.execute(
                "SELECT titulo FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            qtd_usuario = conn.execute(
                "SELECT COUNT(*) FROM mensagens WHERE conversation_id = ? AND role = 'user'",
                (conversation_id,),
            ).fetchone()[0]

            if row and row[0] == TITULO_PADRAO and qtd_usuario == 1:
                _definir_titulo_automatico(conn, conversation_id, content)
        return cursor.lastrowid


def renomear_conversa(conversation_id, titulo):
    titulo = (titulo or "").strip()
    if not titulo:
        return False

    with _conectar() as conn:
        cursor = conn.execute(
            "UPDATE conversations SET titulo = ? WHERE id = ?", (titulo, conversation_id)
        )
        return cursor.rowcount > 0


def save_working_history(conversation_id, messages, message_count):
    """Keep the working messages of a conversation as they were after its latest turn."""
    data = json.dumps(messages, ensure_ascii=False, default=str)
    with _conectar() as conn:
        conn.execute('INSERT OR REPLACE INTO working_history(conversation_id, message_count, saved_at, data) '
                     'VALUES (?, ?, ?, ?)', (conversation_id, int(message_count), time.time(), data))


def load_working_history(conversation_id):
    """(messages, message_count) saved for this conversation, or None."""
    with _conectar() as conn:
        row = conn.execute('SELECT data, message_count FROM working_history WHERE conversation_id = ?',
                           (conversation_id,)).fetchone()
    if row is None:
        return None
    try:
        messages = json.loads(row[0])
    except ValueError:
        return None
    return (messages, row[1]) if isinstance(messages, list) else None


def excluir_conversa(conversation_id):
    with _conectar() as conn:
        cursor = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        return cursor.rowcount > 0
