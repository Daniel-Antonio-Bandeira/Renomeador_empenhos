"""
diagnostico_tempo.py
--------------------
Mede quanto tempo cada etapa da separação leva num lote real.

Uso (da raiz do projeto):
    python diagnostico_tempo.py "C:\\caminho\\do\\lote.pdf"

Rode ANTES e DEPOIS de trocar o core/orientacao.py e compare.
Para testar sem a orientação: coloque ORIENTACAO_ATIVA=0 no .env
(só funciona com o orientacao.py novo).
"""

import sys
import time

import pdfplumber

from core.separador_lote import agrupar_paginas_por_documento
from core.orientacao import detectar_angulos_lote

if len(sys.argv) != 2:
    print('Uso: python diagnostico_tempo.py "caminho\\do\\lote.pdf"')
    sys.exit(1)

caminho = sys.argv[1]

with pdfplumber.open(caminho) as pdf:
    total = len(pdf.pages)
print(f"Páginas no lote: {total}")

t = time.time()
grupos = agrupar_paginas_por_documento(caminho)
dt = time.time() - t
print(f"1) Agrupamento (texto + regex + posição + fuzzy): {dt:.1f}s "
      f"({dt / total:.2f}s/página) -> {len(grupos)} documentos")

t = time.time()
angulos, rel = detectar_angulos_lote(caminho)
dt = time.time() - t
print(f"2) Orientação (OSD do Tesseract): {dt:.1f}s ({dt / total:.2f}s/página)")
print(f"   giradas: {rel['giradas'] or 'nenhuma'}")
print(f"   indeterminadas: {len(rel['indeterminadas'])} páginas")
if rel.get("desativada"):
    print("   (orientação DESATIVADA por ORIENTACAO_ATIVA=0)")
if rel.get("erro"):
    print("   ATENÇÃO: a detecção terminou com erro")