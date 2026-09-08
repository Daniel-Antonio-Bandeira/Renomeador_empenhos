"""
Teste rápido do separador de lote (separador_lote.py)
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto, e mostra - página por página de um
PDF de lote - se cada página foi reconhecida como INÍCIO de documento
novo ou continuação (modo "principal").

COMO USAR:
    python test_check.py "caminho\\do\\lote.pdf"

Pra outros modos (AE/EC/EE/EG) ou pra ver o texto completo de uma
página específica, use diagnostico_separador.py em vez deste - ele
cobre os mesmos casos de forma mais completa.
"""

import sys

import pdfplumber

from separador_lote import pagina_e_inicio_de_documento

if len(sys.argv) < 2:
    print('Uso: python test_check.py "caminho\\do\\lote.pdf"')
    sys.exit(1)

caminho_pdf = sys.argv[1]

with pdfplumber.open(caminho_pdf) as pdf:
    for i, pagina in enumerate(pdf.pages):
        texto = pagina.extract_text() or ""
        eh_inicio = pagina_e_inicio_de_documento(texto, modo="principal", pagina=pagina)
        print(f"Página {i + 1}: {'INÍCIO' if eh_inicio else 'continuação'}")