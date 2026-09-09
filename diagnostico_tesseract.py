"""
Diagnóstico do Tesseract OCR - Renomeador de Empenhos
--------------------------------------------------------------
Roda LOCALMENTE, na pasta do projeto, pra descobrir se o Tesseract está
instalado e funcionando de verdade - não só se o pacote "pytesseract"
(a biblioteca Python) foi importado com sucesso, que é uma coisa
diferente do PROGRAMA tesseract.exe estar acessível e funcionando.

COMO USAR:
    python diagnostico_tesseract.py

Não precisa de nenhum argumento - o script testa tudo sozinho, inclusive
gerando uma imagem de teste com texto conhecido pra confirmar que o OCR
está lendo corretamente (não só "rodando sem erro").
"""

import os
import sys

# Este script roda sozinho (não importa config.py), então precisa
# carregar o .env por conta própria - senão TESSERACT_CMD nunca chega
# no os.environ, mesmo com o arquivo .env existindo e certinho.
# python-dotenv é opcional (mesmo critério do config.py): se não
# estiver instalado, ou não existir .env, segue sem ele - quem quiser
# usar TESSERACT_CMD nesse caso ainda pode defini-la manualmente no
# terminal antes de rodar o script.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

print("=" * 70)
print("DIAGNÓSTICO DO TESSERACT OCR")
print("=" * 70)

# -------------------------------------------------------------------
# PASSO 1: a biblioteca Python "pytesseract" está instalada?
# -------------------------------------------------------------------
print("\n[1/4] Checando se o pacote Python 'pytesseract' está instalado...")
try:
    import pytesseract
    print("      OK - pytesseract importado com sucesso.")
except ImportError as e:
    print(f"      FALHOU - pytesseract não está instalado ({e})")
    print("\n      Solução: pip install pytesseract")
    print("      (isso só instala a biblioteca Python - ainda falta o")
    print("      PROGRAMA tesseract.exe, que é instalado separadamente,")
    print("      ver passo 2 abaixo)")
    sys.exit(1)

# -------------------------------------------------------------------
# PASSO 2: o caminho configurado pro tesseract.exe existe / é encontrável?
# -------------------------------------------------------------------
print("\n[2/4] Checando o caminho configurado do tesseract.exe...")

import shutil

caminho_env = os.environ.get("TESSERACT_CMD")

if caminho_env:
    caminho_usado = caminho_env
    print(f"      Variável de ambiente TESSERACT_CMD está definida: {caminho_env}")
    pytesseract.pytesseract.tesseract_cmd = caminho_usado
    encontrado = os.path.isfile(caminho_usado)
else:
    # Sem TESSERACT_CMD definida, o pytesseract (e este diagnóstico) só
    # tem como achar o Tesseract se ele estiver no PATH do sistema - não
    # há mais um caminho fixo de fallback aqui (um caminho assim só vale
    # pra UMA máquina específica e não deveria ficar hardcoded/versionado
    # no código, já que revela usuário e estrutura de pastas de quem
    # instalou originalmente).
    caminho_usado = shutil.which("tesseract")
    if caminho_usado:
        print(f"      TESSERACT_CMD não definida - encontrado no PATH: {caminho_usado}")
        pytesseract.pytesseract.tesseract_cmd = caminho_usado
        encontrado = True
    else:
        print("      TESSERACT_CMD não definida e 'tesseract' não foi encontrado no PATH.")
        encontrado = False

if encontrado:
    print(f"      OK - o executável foi encontrado.")
else:
    print(f"      FALHOU - não encontrei o tesseract.exe.")
    print("\n      Possíveis causas:")
    print("      - O Tesseract não foi instalado nesse computador ainda")
    print("      - Foi instalado, mas não está no PATH do sistema")
    print("      - Foi desinstalado depois")
    print("\n      Solução: baixe/instale o Tesseract-OCR (ex: instalador")
    print("      da UB-Mannheim: https://github.com/UB-Mannheim/tesseract/wiki)")
    print("      e defina a variável de ambiente TESSERACT_CMD com o caminho")
    print("      completo do tesseract.exe dessa máquina (ou um arquivo .env,")
    print("      veja .env.example), ou adicione a pasta dele ao PATH.")
    sys.exit(1)

# -------------------------------------------------------------------
# PASSO 3: o tesseract.exe roda de verdade (não só "existe o arquivo")?
# -------------------------------------------------------------------
print("\n[3/4] Rodando 'tesseract --version' pra confirmar que o programa executa...")
try:
    versao = pytesseract.get_tesseract_version()
    print(f"      OK - Tesseract respondeu, versão: {versao}")
except Exception as e:
    print(f"      FALHOU - o arquivo existe, mas não conseguiu rodar: {e}")
    print("\n      Isso pode acontecer se o arquivo estiver corrompido,")
    print("      sem permissão de execução, ou for de uma arquitetura")
    print("      incompatível (ex: instalador de 32 bits num Windows que")
    print("      bloqueia isso por política de segurança).")
    sys.exit(1)

# -------------------------------------------------------------------
# PASSO 4: teste de leitura de verdade - gera uma imagem com texto
# conhecido e confirma que o OCR lê CORRETAMENTE, não só "sem erro".
# -------------------------------------------------------------------
print("\n[4/4] Teste de leitura: gerando uma imagem com texto conhecido...")
try:
    from PIL import Image, ImageDraw, ImageFont

    texto_esperado = "0000230/2025"
    imagem = Image.new("RGB", (400, 100), color="white")
    desenho = ImageDraw.Draw(imagem)
    try:
        fonte = ImageFont.truetype("arial.ttf", 36)
    except Exception:
        fonte = ImageFont.load_default()
    desenho.text((20, 25), texto_esperado, fill="black", font=fonte)

    config_ocr = r"--psm 8 -c tessedit_char_whitelist=0123456789/"
    texto_lido = pytesseract.image_to_string(imagem, config=config_ocr).strip()

    print(f"      Texto esperado: {texto_esperado}")
    print(f"      Texto lido:     {texto_lido}")

    if texto_lido == texto_esperado:
        print("      OK - o OCR leu corretamente!")
    else:
        print("      ATENÇÃO - o OCR rodou sem erro, mas leu ALGO DIFERENTE")
        print("      do esperado. Isso pode ser normal pra uma imagem gerada")
        print("      artificialmente (fonte/renderização diferente de um scan")
        print("      real) - o importante é que o passo 3 (versão) funcionou,")
        print("      ou seja, o Tesseract ESTÁ funcionando. Pra validar contra")
        print("      um caso real, use o diagnostico_ae.py ou rode a extração")
        print("      normal num PDF que hoje cai na revisão manual.")
except ImportError:
    print("      Pulado - biblioteca Pillow (PIL) não está instalada, então")
    print("      não deu pra gerar a imagem de teste. Isso NÃO significa que")
    print("      o Tesseract está com problema - os passos 1-3 já confirmaram")
    print("      que ele está instalado e funcionando. Se quiser esse teste")
    print("      extra também, rode: pip install Pillow")
except Exception as e:
    print(f"      FALHOU - erro ao tentar o teste de leitura: {e}")

print("\n" + "=" * 70)
print("RESUMO")
print("=" * 70)
print("Se os passos 1, 2 e 3 deram OK, o Tesseract está instalado e")
print("funcionando corretamente - o programa principal (extracao.py) vai")
print("conseguir usar o fallback de OCR normalmente (OCR_DISPONIVEL = True).")
print()
print("Se algum desses 3 falhou, o programa principal continua rodando")
print("(o fallback de OCR é opcional), mas NENHUM PDF vai se beneficiar")
print("do fallback de OCR - tudo que precisar dele vai cair direto na")
print("revisão manual, sem aviso explícito na tela (é assim que foi")
print("desenhado: falha silenciosa, pra nunca travar o fluxo principal).")