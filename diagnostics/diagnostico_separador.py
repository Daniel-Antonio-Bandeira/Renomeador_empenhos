"""
Diagnóstico do separador de lote - Renomeador de Empenhos
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto, pra descobrir por que um PDF de
lote não separou como deveria.

COMO USAR (visão geral, todas as páginas - 6 primeiras linhas de cada):
    python diagnostico_separador.py "caminho\\do\\pdf.pdf"

COMO USAR (uma página específica, texto INTEIRO, sem cortar):
    python diagnostico_separador.py "caminho\\do\\pdf.pdf" principal 4

O terceiro argumento (opcional) é o número da página (1-based) que você
quer ver completa - útil quando a assinatura de início de documento
pode estar mais pra baixo na página, ou corrompida pelo OCR, e as 6
primeiras linhas não são suficientes pra enxergar isso.
"""

import sys

import pdfplumber

from core.config import PADRAO_TITULO_ANULACAO, PADRAO_TITULO_COMPLEMENTACAO
from core.separador_lote import MODOS_VALIDOS, pagina_e_inicio_de_documento

if len(sys.argv) < 2:
    print('Uso: python diagnostico_separador.py "caminho\\do\\pdf.pdf" [modo] [pagina]')
    print(f'modo = "principal" (padrão) ou um de {MODOS_VALIDOS[1:]}')
    print('pagina = número da página (1-based) pra ver o texto INTEIRO dela')
    sys.exit(1)

caminho_pdf = sys.argv[1]
modo = sys.argv[2] if len(sys.argv) > 2 else "principal"
pagina_especifica = int(sys.argv[3]) if len(sys.argv) > 3 else None

if modo not in MODOS_VALIDOS:
    print(f'Modo inválido: {modo!r}. Use um de {MODOS_VALIDOS}.')
    sys.exit(1)

print(f"Analisando: {caminho_pdf}")
print(f"Modo: {modo}")
print("=" * 70)

with pdfplumber.open(caminho_pdf) as pdf:
    for i, pagina in enumerate(pdf.pages):
        numero_pagina = i + 1

        if pagina_especifica is not None and numero_pagina != pagina_especifica:
            continue

        texto = pagina.extract_text() or ""
        eh_inicio = pagina_e_inicio_de_documento(texto, modo=modo, pagina=pagina)

        marca = ">>> INÍCIO DE DOCUMENTO <<<" if eh_inicio else "    (continuação)"
        print(f"\n--- Página {numero_pagina} --- {marca}")

        if not texto.strip():
            print("    [AVISO] O texto extraído dessa página veio VAZIO -")
            print("    provável problema de OCR/scan (a mesma situação que")
            print("    já acontece às vezes na extração normal de dados).")
            continue

        if pagina_especifica is not None:
            # Modo "página inteira" - mostra TUDO, sem cortar, e destaca
            # qualquer linha que contenha "EMPENHO" (mesmo corrompido
            # perto disso) pra facilitar achar um cabeçalho escondido
            for linha in texto.strip().split("\n"):
                marca_linha = "  <-- contém 'EMPENHO'" if "EMPENH" in linha.upper() else ""
                print(f"    | {linha}{marca_linha}")
        else:
            # Modo "visão geral" - só as 6 primeiras linhas
            linhas = texto.strip().split("\n")[:6]
            for linha in linhas:
                print(f"    | {linha}")
            if len(texto.strip().split("\n")) > 6:
                print("    | ...")

print("\n" + "=" * 70)
print("Dica: se uma página que deveria ser início de documento aparece")
print('como "(continuação)" e o texto acima dela NÃO contém literalmente')
print('"EMPENHO PARCELA" ou "NOTA DE ORDEM DE PAGAMENTO" (modo principal),')
print("ou a assinatura específica do modo escolhido (título de")
print("anulação/complementação para AE/EC, campo Tipo: Estimativo/Global")
print("para EE/EG), esse é o motivo - o regex não bateu com o texto")
print("extraído daquela página específica.")