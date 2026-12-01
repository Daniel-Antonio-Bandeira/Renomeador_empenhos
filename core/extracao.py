"""
Extração de dados - Renomeador de Empenhos
--------------------------------------------------------------
Detecta o tipo de documento e extrai os campos relevantes do texto do
PDF, incluindo os fallbacks usados quando o texto embutido vem
corrompido (OCR malfeito da impressora).
"""

import re

import pdfplumber

from .config import (
    CAMPOS_SEM_ZERO_ESQUERDA,
    PADRAO_TITULO_ANULACAO,
    PADRAO_TITULO_COMPLEMENTACAO,
    TIPOS_COM_FALLBACK_OCR_NUMERO,
    TIPOS_DOCUMENTO,
)

# pytesseract é OPCIONAL: só é usado como último recurso, quando o texto
# embutido no PDF vem corrompido (comum em scans com OCR malfeito da
# própria impressora). Se não estiver instalado no computador, o programa
# continua funcionando normalmente - só não tem esse fallback extra, e os
# arquivos que precisariam dele caem na tela de revisão manual, como já
# acontecia antes.
try:
    import os as _os

    import pytesseract

    # Caminho onde o Tesseract-OCR está instalado. Configurável via
    # variável de ambiente TESSERACT_CMD, porque esse caminho muda de
    # máquina pra máquina (e não deve ficar hardcoded/versionado, já que
    # revela usuário e estrutura de pastas do computador de instalação).
    #
    # Como configurar (Windows, PowerShell):
    #   $env:TESSERACT_CMD = "C:\Caminho\Para\tesseract.exe"
    # Ou crie um arquivo .env / defina a variável de ambiente do sistema
    # permanentemente nas configurações do Windows.
    #
    # Se a variável não estiver definida, cai no padrão "tesseract" (funciona
    # se o Tesseract já estiver no PATH do sistema).
    caminho_configurado = _os.environ.get("TESSERACT_CMD")
    if caminho_configurado:
        pytesseract.pytesseract.tesseract_cmd = caminho_configurado
    # Se TESSERACT_CMD não estiver definida, não mexe em tesseract_cmd -
    # o pytesseract já tenta achar "tesseract" sozinho no PATH do sistema.
    # (Antes havia aqui um caminho fixo de uma instalação específica -
    # removido porque expunha usuário/estrutura de pastas da máquina de
    # instalação; cada máquina deve configurar TESSERACT_CMD via .env se
    # o Tesseract não estiver no PATH.)

    OCR_DISPONIVEL = True
except ImportError:
    OCR_DISPONIVEL = False


def normalizar_tipo_texto(valor):
    """Remove acentos e deixa minúsculo, pra bater com CODIGO_POR_TIPO_TEXTO."""
    import unicodedata

    sem_acento = unicodedata.normalize("NFKD", valor).encode("ascii", "ignore").decode()
    return sem_acento.lower().strip()


def detectar_tipo_documento(texto):
    """
    Descobre qual tipo de documento é, olhando pro conteúdo.

    ORDEM IMPORTA: Anulação e Complementação são checadas ANTES do campo
    "Tipo:", porque uma Anulação/Complementação também pode conter o
    texto "Tipo: Global" ou "Tipo: Estimativo" (referindo-se ao empenho
    original) - se checássemos o "Tipo:" primeiro, uma Anulação de um
    empenho Global seria classificada errado como EG.
    """
    if re.search(r"EMPENHO\s*PARCELA", texto, re.IGNORECASE):
        return "empenho"
    if re.search(r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO", texto, re.IGNORECASE):
        return "extra_orcamentario"
    if re.search(r"NOTA\s*D[EÊÉF]\.?\s*[OÓ]RDEM\s*D[EÊÉF]\.?\s*PAGAMENTO", texto, re.IGNORECASE):
        return "extra_orcamentario"
    # NOVO: segunda "DE" (antes de PAGAMENTO) virando consoante solta
    # (Dh, Db, DÊ...) e "PAGAMENTO" virando "PAC AMENTO" (G->C + espaço
    # extra intercalado). Caso real: "NOTA DE ORDEM Dh PAGAMENTO",
    # "NOTA DE ORDEM DÊ PAC AMENTO".
    if re.search(
        r"NOTA\s*D[EÊÉF]\.?\s*ORDEM\s*D[EÊÉFHhBb]\.?\s*PA[GC]\s*AMENTO",
        texto, re.IGNORECASE,
    ):
        return "extra_orcamentario"
    # NOVO: "M" virando "IVI" (mesmo padrão de dígrafo já visto em
    # EMPENHO->ENIPENHO), podendo atingir o M de ORDEM e/ou o M de
    # PAGAMENTO. Caso real: "NOTA DE ORDEIVI DE PAGAMENTO",
    # "NOTA DE ORDEM DE PAG AIVIENTO".
    if re.search(
        r"NOTA\s*D[EÊÉF]\.?\s*ORD[EÊÉ]?(?:M|IVI)\s*D[EÊÉF]\.?\s*PA[GC]?\s*A(?:M|IVI)ENTO",
        texto, re.IGNORECASE,
    ):
        return "extra_orcamentario"
    if re.search(PADRAO_TITULO_ANULACAO, texto, re.IGNORECASE):
        return "anulacao_empenho"
    if re.search(PADRAO_TITULO_COMPLEMENTACAO, texto, re.IGNORECASE):
        return "complementacao_empenho"
    # Só chega aqui se NÃO for Anulação nem Complementação. O campo
    # "Tipo:" é mais confiável que o título do documento pra distinguir
    # Estimativo de Global, que às vezes sai corrompido pelo OCR.
    if re.search(
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(?:Estimativo|Global)",
        texto,
        re.IGNORECASE,
    ):
        return "empenho_tipo"
    return "empenho"


def extrair_texto_primeira_pagina(caminho_pdf):
    with pdfplumber.open(caminho_pdf) as pdf:
        primeira_pagina = pdf.pages[0]
        return primeira_pagina.extract_text() or ""


def buscar_campo(texto, lista_padroes, remover_zero_esquerda=False):
    """
    Tenta todos os padrões de um campo no texto.
    Retorna (valor_encontrado, houve_divergencia).
    """
    valores_encontrados = []
    for padrao in lista_padroes:
        m = re.search(padrao, texto, re.IGNORECASE)
        if m:
            valores_encontrados.append(m.group(1))

    if not valores_encontrados:
        return None, False

    if remover_zero_esquerda:
        valores_normalizados = [
            str(int(v.replace(" ", "").replace("o", "0").replace("O", "0")))
            for v in valores_encontrados
        ]
    else:
        valores_normalizados = valores_encontrados

    houve_divergencia = len(set(valores_normalizados)) > 1
    return valores_normalizados[0], houve_divergencia


# Reconhece a "palavra" (já corrompida) que representa "NÚMERO/ANO" no
# título, tipo "OOO0230/202f" (colada) ou dividida em duas por um espaço
# espúrio, tipo "000263" + "1/2025".
_PADRAO_PALAVRA_NUMERO_COLADA = re.compile(r"^[\dOo]{4,8}/[\dOoa-zA-Z:]{2,5}$")
_PADRAO_PALAVRA_NUMERO_PARTE1 = re.compile(r"^[\dOo]{3,7}$")
_PADRAO_PALAVRA_NUMERO_PARTE2 = re.compile(r"^[\dOo]{1,3}/[\dOoa-zA-Z:]{2,5}$")
_PADRAO_RESULTADO_OCR_VALIDO = re.compile(r"^\d{4,7}/\d{4}$")


def _tentar_ocr_numero_do_titulo(pagina):
    """
    Fallback usado quando o texto embutido no PDF vem corrompido demais
    pra bater com o regex normal (comum em scans com camada de OCR
    malfeita, feita pela própria impressora). Em vez de confiar nesse
    texto, localiza a POSIÇÃO da palavra que representa "número/ano" no
    título (o pdfplumber acerta a posição mesmo quando o conteúdo do
    texto está errado), recorta só aquele pedacinho da página em alta
    resolução, e roda OCR de novo, ali, restrito a dígitos/barra - muito
    mais confiável do que ler a página inteira de uma vez.

    Retorna a string "numero/ano" (ex: "0000230/2025") ou None se não
    conseguir reconhecer com confiança.
    """
    if not OCR_DISPONIVEL:
        return None

    try:
        palavras = pagina.extract_words()
    except Exception:
        return None

    candidata = None
    for i, palavra in enumerate(palavras):
        texto_palavra = palavra["text"]
        if _PADRAO_PALAVRA_NUMERO_COLADA.match(texto_palavra):
            candidata = palavra
            break
        if _PADRAO_PALAVRA_NUMERO_PARTE1.match(texto_palavra) and i + 1 < len(palavras):
            proxima = palavras[i + 1]
            if _PADRAO_PALAVRA_NUMERO_PARTE2.match(proxima["text"]):
                candidata = {
                    "x0": palavra["x0"],
                    "top": min(palavra["top"], proxima["top"]),
                    "x1": proxima["x1"],
                    "bottom": max(palavra["bottom"], proxima["bottom"]),
                }
                break

    if candidata is None:
        return None

    margem = 3
    caixa = (
        candidata["x0"] - margem,
        candidata["top"] - margem,
        candidata["x1"] + margem,
        candidata["bottom"] + margem,
    )

    try:
        recorte = pagina.crop(caixa)
        imagem = recorte.to_image(resolution=600).original
        config_ocr = r"--psm 8 -c tessedit_char_whitelist=0123456789/"
        texto_lido = pytesseract.image_to_string(imagem, config=config_ocr).strip()
    except Exception:
        return None

    if _PADRAO_RESULTADO_OCR_VALIDO.match(texto_lido):
        return texto_lido
    return None


# Padrão pra achar a "parcela" no cabeçalho de um Empenho Parcela normal
# (usa a POSIÇÃO das palavras, não o texto corrido). É comum a parcela
# ("-1", "-2"...) vir corrompida ou até sumir do texto extraído, mas ela
# quase sempre continua ali como uma "palavra" na posição certa - só
# precisa ser lida com tolerância a erro (letra no lugar de número, etc).
_PADRAO_LETRA_PARECE_DIGITO = str.maketrans({"l": "1", "I": "1", "i": "1", "O": "0", "o": "0"})


def _tentar_extrair_parcela_por_posicao(pagina):
    """
    Localiza o número da parcela no cabeçalho "EMPENHO PARCELA: <numero>
    -<parcela> /<ano>" usando a posição das palavras na página. Cobre dois
    jeitos comuns de vir corrompido:
    1. Número do empenho e parcela grudados numa palavra só, tipo
       "569m1m/" (dois grupos de dígitos dentro da mesma "palavra" -
       o segundo grupo é a parcela)
    2. Palavras separadas normalmente, mas com letra no lugar de número
       (ex: "-l" em vez de "-1") - troca letras parecidas com números e
       tenta de novo

    Retorna a parcela como string (ex: "1") ou None se não conseguir
    achar nada com confiança - nesse caso o arquivo cai na revisão manual
    normalmente, como já acontecia antes.
    """
    try:
        palavras = pagina.extract_words()
    except Exception:
        return None

    idx_parcela = next(
        (i for i, p in enumerate(palavras) if p["text"].upper().startswith("PARCELA")),
        None,
    )
    if idx_parcela is None or idx_parcela + 1 >= len(palavras):
        return None

    num_empenho_word = palavras[idx_parcela + 1]
    parcela_word_ref = palavras[idx_parcela]

    # Caso 1: dois grupos de dígitos grudados na mesma palavra
    grupos = re.findall(r"\d+", num_empenho_word["text"])
    if len(grupos) >= 2:
        return grupos[1]

    # Caso 2: palavra separada, na região logo depois do número do
    # empenho (com folga vertical, pois às vezes fica um pouco deslocada)
    candidatos = [
        p for p in palavras
        if num_empenho_word["x1"] - 3 <= p["x0"] <= num_empenho_word["x1"] + 90
        and parcela_word_ref["top"] - 5 <= p["top"] <= parcela_word_ref["top"] + 25
        and not p["text"].endswith("2026")
        and p["text"] != "/"
    ]
    for candidata in candidatos:
        texto_limpo = candidata["text"].translate(_PADRAO_LETRA_PARECE_DIGITO)
        m = re.search(r"-?(\d{1,2})", texto_limpo)
        if m:
            return m.group(1)

    return None


def extrair_dados(caminho_pdf):
    with pdfplumber.open(caminho_pdf) as pdf:
        pagina = pdf.pages[0]
        texto = pagina.extract_text() or ""
        tipo = detectar_tipo_documento(texto)
        padroes = TIPOS_DOCUMENTO[tipo]["padroes"]

        resultado = {}
        divergencias = []

        for campo, lista_padroes in padroes.items():
            remover_zero = campo in CAMPOS_SEM_ZERO_ESQUERDA
            valor, divergiu = buscar_campo(texto, lista_padroes, remover_zero_esquerda=remover_zero)
            resultado[campo] = valor or ""
            if divergiu:
                divergencias.append(campo)

        # Fallback de OCR: só entra em ação se o campo "numero" não foi
        # encontrado pelo regex normal E o tipo de documento é um dos que
        # usa o padrão "EMPENHO Nº .../...." no título (ver comentário de
        # TIPOS_COM_FALLBACK_OCR_NUMERO em config.py). Isso cobre
        # exatamente o caso dos PDFs escaneados em lote com OCR malfeito
        # da impressora.
        #
        # O OCR lê "numero/ano" de uma vez só (ex: "0004039/2026") - além
        # do número, também aproveita o ANO lido ali, se esse campo existir
        # pra esse tipo de documento (só "extra_orcamentario" tem campo
        # "ano" entre os tipos com esse fallback) e também tiver vindo
        # vazio do regex normal. Antes disso não acontecia: o ano lido
        # pelo OCR era descartado, e o documento continuava caindo na
        # revisão manual só por falta do ano - mesmo o OCR tendo lido
        # tudo certo.
        if tipo in TIPOS_COM_FALLBACK_OCR_NUMERO and not resultado.get("numero"):
            numero_ano_ocr = _tentar_ocr_numero_do_titulo(pagina)
            if numero_ano_ocr:
                numero_str, ano_str = numero_ano_ocr.split("/")
                resultado["numero"] = str(int(numero_str))
                if "ano" in resultado and not resultado["ano"]:
                    resultado["ano"] = ano_str

        # Fallback de posição pra "parcela": só entra em ação pro tipo
        # "empenho" normal (Empenho Parcela), quando o regex normal não
        # achou a parcela - muito comum nesses documentos, já que o
        # "-N" da parcela é a parte que mais sofre com o OCR malfeito da
        # impressora (ver comentário de _tentar_extrair_parcela_por_posicao).
        if tipo == "empenho" and not resultado.get("parcela"):
            parcela_posicao = _tentar_extrair_parcela_por_posicao(pagina)
            if parcela_posicao:
                resultado["parcela"] = parcela_posicao

    return tipo, resultado, divergencias, texto