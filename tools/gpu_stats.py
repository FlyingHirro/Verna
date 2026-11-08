"""
Tool: gpu_stats

Lê uso e VRAM da GPU via Performance Counters do Windows (mesma fonte de
dados da aba GPU do Gerenciador de Tarefas) através do PowerShell. Funciona
pra qualquer fabricante de GPU no Windows.

Por que não rocm-smi: essa ferramenta é Linux-only mesmo nas versões atuais
do ROCm HIP SDK pra Windows — não existe binário rocm-smi.exe disponível.

Limitação conhecida: temperatura da GPU não é exposta pelos Performance
Counters padrão do Windows sem software adicional do fabricante (tipo
Radeon Software/Adrenalin ou HWiNFO), então essa tool não reporta
temperatura — só uso (%) e VRAM.
"""

import json
import subprocess

SCHEMA = {
    "type": "function",
    "function": {
        "name": "gpu_stats",
        "description": (
            "Mostra estatísticas atuais da GPU no Windows: uso (%) e "
            "memória de vídeo (VRAM) usada/total. Use quando o usuário "
            "perguntar sobre a GPU, VRAM, ou desempenho durante uma tarefa "
            "pesada (treino, inferência, jogo). Não inclui temperatura."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}

TIMEOUT = 10

_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'

$util = (Get-Counter '\GPU Engine(*)\Utilization Percentage').CounterSamples |
    Where-Object { $_.CookedValue -gt 0 } |
    Sort-Object CookedValue -Descending |
    Select-Object -First 1 -ExpandProperty CookedValue

$vramUsada = (Get-Counter '\GPU Adapter Memory(*)\Dedicated Usage').CounterSamples |
    Measure-Object -Property CookedValue -Sum |
    Select-Object -ExpandProperty Sum

# Win32_VideoController.AdapterRAM é um campo de 32-bit e estoura/trava perto
# de 4GB em GPUs modernas — lemos o registro em vez disso, que guarda o valor
# real em HardwareInformation.qwMemorySize por adaptador de vídeo instalado.
$regPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
$vramTotal = Get-ChildItem $regPath -ErrorAction SilentlyContinue | ForEach-Object {
    $props = Get-ItemProperty -Path $_.PsPath -ErrorAction SilentlyContinue
    if ($props.'HardwareInformation.qwMemorySize') {
        $props.'HardwareInformation.qwMemorySize'
    }
} | Measure-Object -Maximum | Select-Object -ExpandProperty Maximum

if (-not $vramTotal) {
    # fallback pro WMI se o registro não tiver o valor por algum motivo
    $vramTotal = Get-CimInstance Win32_VideoController |
        Where-Object { $_.AdapterRAM -gt 0 } |
        Sort-Object AdapterRAM -Descending |
        Select-Object -First 1 -ExpandProperty AdapterRAM
}

[PSCustomObject]@{
    util_pct    = $util
    vram_usada  = $vramUsada
    vram_total  = $vramTotal
} | ConvertTo-Json
"""


def run(args: dict) -> str:
    try:
        resultado = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _PS_SCRIPT],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
    except FileNotFoundError:
        return "PowerShell não foi encontrado no PATH — isso é inesperado no Windows."
    except subprocess.TimeoutExpired:
        return f"A consulta aos contadores de GPU não respondeu em {TIMEOUT}s."

    saida = (resultado.stdout or "").strip()
    if not saida:
        erro = (resultado.stderr or "").strip()
        return f"Não foi possível ler os contadores de GPU do Windows.{(' Erro: ' + erro) if erro else ''}"

    try:
        dados = json.loads(saida)
    except (json.JSONDecodeError, ValueError):
        return f"Resposta inesperada dos contadores de GPU: {saida[:300]}"

    partes = []

    util = dados.get("util_pct")
    if util is not None:
        partes.append(f"uso≈{float(util):.0f}%")

    vram_usada = dados.get("vram_usada")
    vram_total = dados.get("vram_total")
    if vram_usada is not None and vram_total:
        usada_gb = float(vram_usada) / (1024 ** 3)
        total_gb = float(vram_total) / (1024 ** 3)
        partes.append(f"VRAM={usada_gb:.1f}/{total_gb:.1f}GB")

    if not partes:
        return "Os contadores de GPU não retornaram dados válidos."

    return "GPU: " + " | ".join(partes) + " (temperatura não disponível sem software do fabricante)"


if __name__ == "__main__":
    print(run({}))