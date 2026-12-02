"""
Diagnóstico de anexação de AE - Renomeador de Empenhos
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto, pra descobrir por que uma AE
não teve ficha/empenho extraídos corretamente.

COMO USAR:
    python diagnostico_ae.py "caminho\\da\\AE_52.pdf"
"""

import sys

from core.extracao import extrair_dados

if len(sys.argv) < 2:
    print('Uso: python diagnostico_ae.py "caminho\\da\\AE.pdf"')
    sys.exit(1)

caminho_ae = sys.argv[1]

print(f"Analisando: {caminho_ae}")
print("=" * 70)

tipo, dados, divergencias, texto = extrair_dados(caminho_ae)

print(f"Tipo detectado: {tipo}")
print(f"Dados extraídos: {dados}")
print(f"Divergências: {divergencias}")
print("=" * 70)

if tipo != "anulacao_empenho":
    print(f"⚠ ATENÇÃO: tipo veio '{tipo}', não 'anulacao_empenho' - o")
    print("  detector de tipo não reconheceu como AE. Confira o texto")
    print("  abaixo pra ver se o título bate com o padrão esperado.")
    print()

if not dados.get("ficha"):
    print("⚠ FICHA não encontrada")
if not dados.get("empenho"):
    print("⚠ EMPENHO não encontrado")

print()
print("--- TEXTO EXTRAÍDO DA PRIMEIRA PÁGINA ---")
if not texto.strip():
    print("[AVISO] Texto veio VAZIO - problema de OCR/scan.")
else:
    for linha in texto.strip().split("\n"):
        marca = "  <-- contém 'Ficha' ou 'Empenho'" if ("ficha" in linha.lower() or "empenho" in linha.lower()) else ""
        print(f"    | {linha}{marca}")