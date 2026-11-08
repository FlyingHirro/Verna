"""
Tool: page_cache (helper interno, não é uma tool exposta ao modelo)

Cache SQLite do texto já extraído pelo fetch_page.py, seguindo o mesmo
padrão de persistência do notes.py.

Motivo: se a Verna já raspou uma URL recentemente, não faz sentido bater
na rede + reprocessar bs4 de novo — serve o texto salvo, com um TTL pra
não ficar retornando conteúdo desatualizado pra sempre.

Uso (dentro do fetch_page.py):

    from tools import page_cache

    cacheado = page_cache.buscar(url)
    if cacheado:
        return cacheado

    texto = ... (scraping normal)
    page_cache.salvar(url, texto)
    return texto
"""

import os
import sqlite3
import time

DB_PATH = os.path.join(os.path.dirname(__file__), "page_cache.db")
TTL_SEGUNDOS = 7 * 24 * 60 * 60  # 7 dias


def _conectar():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cache (
            url TEXT PRIMARY KEY,
            conteudo TEXT NOT NULL,
            salvo_em REAL NOT NULL
        )
        """
    )
    return conn


def buscar(url: str):
    """Retorna o conteúdo cacheado se existir e ainda estiver dentro do TTL,
    senão retorna None (força um fetch novo)."""
    if not url:
        return None

    with _conectar() as conn:
        row = conn.execute(
            "SELECT conteudo, salvo_em FROM cache WHERE url = ?", (url,)
        ).fetchone()

    if row is None:
        return None

    conteudo, salvo_em = row
    if (time.time() - salvo_em) > TTL_SEGUNDOS:
        return None  # expirado

    return conteudo


def salvar(url: str, conteudo: str):
    if not url or not conteudo:
        return

    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO cache (url, conteudo, salvo_em) VALUES (?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET conteudo = excluded.conteudo, salvo_em = excluded.salvo_em
            """,
            (url, conteudo, time.time()),
        )


def limpar_expirados():
    """Remove entradas velhas do banco. Pode ser chamado periodicamente
    (ex: uma vez no início do assistant.py) só pra não deixar o .db crescer
    para sempre com lixo."""
    limite = time.time() - TTL_SEGUNDOS
    with _conectar() as conn:
        conn.execute("DELETE FROM cache WHERE salvo_em < ?", (limite,))