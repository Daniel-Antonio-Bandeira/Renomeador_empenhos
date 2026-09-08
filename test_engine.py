"""
Teste rápido do motor de detecção multi-sinal (detection_engine.py)
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto. Mostra o texto extraído de uma
página específica e o resultado (is_start / confidence / evidence) que
o DEFAULT_ENGINE daria pra ela.

ATENÇÃO: detection_engine.py está DESCONECTADO do fluxo normal do
programa hoje (o import dele em separador_lote.py está comentado) - a
detecção realmente usada em produção é a de separador_lote.py
(pagina_e_inicio_de_documento). Use este script só se estiver
trabalhando especificamente na reativação desse motor alternativo.

COMO USAR:
    python test_engine.py "caminho\\do\\lote.pdf" 3

O segundo argumento é o número da página (1-based) a testar.
"""

import sys

import pdfplumber

from detection_engine import DEFAULT_ENGINE

if len(sys.argv) < 3:
    print('Uso: python test_engine.py "caminho\\do\\lote.pdf" <numero_da_pagina>')
    sys.exit(1)

caminho_pdf = sys.argv[1]
numero_pagina = int(sys.argv[2])

with pdfplumber.open(caminho_pdf) as pdf:
    pagina = pdf.pages[numero_pagina - 1]
    texto = pagina.extract_text() or ""
    print("Amostra de texto:", texto[:200])

    is_start, confidence, evidence = DEFAULT_ENGINE.detect(pagina, texto)
    print(f"is_start: {is_start}")
    print(f"confidence: {confidence}")
    print(f"evidence: {evidence}")