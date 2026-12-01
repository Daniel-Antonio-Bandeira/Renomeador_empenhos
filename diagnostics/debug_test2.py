"""
Debug do padrão de reconhecimento de "EMPENHO" corrompido por OCR
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto. Duas partes:

1. Testa o padrão flexível de "EMPENHO" (usado em
   _pagina_tem_cabecalho_empenho_por_posicao, em separador_lote.py)
   contra uma lista de variações corrompidas conhecidas - não depende
   de nenhum PDF.

2. Se um caminho de PDF for passado como argumento, abre a página
   informada e mostra, palavra por palavra, o que foi encontrado perto
   de "PARCEL" - útil pra investigar por que uma página específica não
   foi reconhecida como início de "Empenho Parcela".

COMO USAR (só a parte 1, sem PDF):
    python debug_test2.py

COMO USAR (parte 1 + parte 2, com PDF):
    python debug_test2.py "caminho\\do\\lote.pdf" 3

O segundo argumento é o número da página (1-based) a inspecionar.
"""

import re
import sys

# -------------------------------------------------------------------
# PARTE 1: teste do padrão contra variações conhecidas de corrupção OCR
# -------------------------------------------------------------------
test_strings = ["EMPENHO", "EMPENno", "EMPENHo", "EMPENho", "EMPEN", "EMPENO", "EMPENno"]
padrao = re.compile(r"EMPEN[HHOon]{0,2}$", re.IGNORECASE)

for s in test_strings:
    match = padrao.search(s.upper())
    print(f"'{s}' -> {'MATCH' if match else 'NO MATCH'} (match: {match.group() if match else 'None'})")

# -------------------------------------------------------------------
# PARTE 2: inspeção de um PDF real (opcional - só roda se um caminho
# for passado como argumento)
# -------------------------------------------------------------------
if len(sys.argv) < 2:
    sys.exit(0)

caminho_pdf = sys.argv[1]
numero_pagina = int(sys.argv[2]) if len(sys.argv) > 2 else 1

import pdfplumber

print(f"\n--- Inspecionando página {numero_pagina} de {caminho_pdf} ---")
with pdfplumber.open(caminho_pdf) as pdf:
    pagina = pdf.pages[numero_pagina - 1]
    palavras = pagina.extract_words()

    idx_parcela = next(
        (i for i, p in enumerate(palavras) if "PARCEL" in p["text"].upper()),
        None,
    )
    print(f"idx_parcela: {idx_parcela}")
    if idx_parcela is not None:
        print(f"  palavra: {palavras[idx_parcela]}")

        parcela_top = palavras[idx_parcela]["top"]
        parcela_bottom = palavras[idx_parcela]["bottom"]

        for i in range(max(0, idx_parcela - 5), idx_parcela):
            p = palavras[i]
            texto = p["text"].upper()
            match = padrao.search(texto)
            if match:
                print(f'  MATCH idx {i}: text="{p["text"]}" top={p["top"]:.1f} match={match.group()}')
            else:
                print(f'  NO MATCH idx {i}: text="{p["text"]}"')