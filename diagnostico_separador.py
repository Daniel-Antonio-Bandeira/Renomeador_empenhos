"""
Diagnóstico do separador de lote - Renomeador de Empenhos
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto, pra descobrir por que um PDF de
lote não separou como deveria.

COMO USAR:
    python diagnostico_separador.py "caminho\\do\\pdf_problematico.pdf"

Isso mostra, PÁGINA POR PÁGINA:
- se o programa reconheceu ali um "início de documento" ou não (e por quê)
- o texto bruto que o pdfplumber conseguiu extrair daquela página

Se uma página que deveria ser início de documento aparecer como "NÃO
reconhecida", o texto impresso abaixo dela mostra o motivo: ou o texto
saiu vazio/corrompido (problema de OCR do scanner), ou o cabeçalho está
escrito de um jeito que o regex não esperava.
"""

import sys

import pdfplumber

from config import PADRAO_TITULO_ANULACAO, PADRAO_TITULO_COMPLEMENTACAO
from separador_lote import pagina_e_inicio_de_documento

if len(sys.argv) < 2:
    print('Uso: python diagnostico_separador.py "caminho\\do\\pdf.pdf" [modo]')
    print('modo = "principal" (padrão) ou "anexo"')
    sys.exit(1)

caminho_pdf = sys.argv[1]
modo = sys.argv[2] if len(sys.argv) > 2 else "principal"

print(f"Analisando: {caminho_pdf}")
print(f"Modo: {modo}")
print("=" * 70)

with pdfplumber.open(caminho_pdf) as pdf:
    for i, pagina in enumerate(pdf.pages):
        texto = pagina.extract_text() or ""
        eh_inicio = pagina_e_inicio_de_documento(texto, modo=modo)

        marca = ">>> INÍCIO DE DOCUMENTO <<<" if eh_inicio else "    (continuação)"
        print(f"\n--- Página {i + 1} --- {marca}")

        if not texto.strip():
            print("    [AVISO] O texto extraído dessa página veio VAZIO -")
            print("    provável problema de OCR/scan (a mesma situação que")
            print("    já acontece às vezes na extração normal de dados).")
        else:
            # Mostra só as primeiras linhas, pra não poluir - normalmente
            # o cabeçalho (o que interessa aqui) está no topo da página
            linhas = texto.strip().split("\n")[:6]
            for linha in linhas:
                print(f"    | {linha}")
            if len(texto.strip().split("\n")) > 6:
                print("    | ...")

print("\n" + "=" * 70)
print("Dica: se uma página que deveria ser início de documento aparece")
print('como "(continuação)" e o texto acima dela NÃO contém literalmente')
print('"EMPENHO PARCELA" ou "NOTA DE ORDEM DE PAGAMENTO" (modo principal),')
print("ou o título de anulação/complementação/campo Tipo (modo anexo),")
print("esse é o motivo - o regex não bateu com o texto extraído daquela")
print("página específica.")
