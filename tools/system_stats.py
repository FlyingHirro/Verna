"""
Tool: system_stats

Estatísticas gerais do sistema (CPU, RAM, disco) via psutil. Complementa
o gpu_stats.py, que cobre só a GPU.

Requer: pip install psutil
"""

import shutil

try:
    import psutil
except ImportError:
    psutil = None

SCHEMA = {
    "type": "function",
    "function": {
        "name": "system_stats",
        "description": (
            "Mostra estatísticas atuais do sistema: uso de CPU (%), RAM "
            "usada/total e espaço livre em disco. Use quando o usuário "
            "perguntar sobre desempenho geral do PC, memória, ou espaço em disco."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "disco": {
                    "type": "string",
                    "description": (
                        "Letra ou caminho do drive a checar espaço livre "
                        "(ex: 'C:\\\\'). Opcional, padrão é 'C:\\\\'."
                    ),
                }
            },
        },
    },
}


def _gb(valor_bytes):
    return valor_bytes / (1024 ** 3)


def run(args: dict) -> str:
    if psutil is None:
        return "psutil não está instalado. Rode: pip install psutil"

    args = args or {}
    disco = args.get("disco") or "C:\\"

    cpu_pct = psutil.cpu_percent(interval=0.5)
    mem = psutil.virtual_memory()

    partes = [
        f"CPU: {cpu_pct}%",
        f"RAM: {_gb(mem.used):.1f}/{_gb(mem.total):.1f}GB ({mem.percent}%)",
    ]

    try:
        uso_disco = shutil.disk_usage(disco)
        partes.append(
            f"Disco {disco}: {_gb(uso_disco.used):.1f}/{_gb(uso_disco.total):.1f}GB usado "
            f"({_gb(uso_disco.free):.1f}GB livre)"
        )
    except (FileNotFoundError, OSError):
        partes.append(f"Disco {disco}: não encontrado.")

    return " | ".join(partes)


if __name__ == "__main__":
    print(run({}))
