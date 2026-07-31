"""
Renomeador de Empenhos - Prefeitura de Monte Santo de Minas
--------------------------------------------------------------
O QUE ESSE PROGRAMA FAZ:
1. Modo manual: você escolhe um PDF avulso pra processar.
2. Modo automático: você escolhe uma pasta pra "vigiar". Todo PDF novo que
   aparecer nela (não importa o nome que o scanner deu - DOC_0001,
   data/hora, aleatório, etc.) é detectado sozinho e entra numa FILA de
   processamento.
3. Em qualquer um dos dois modos, ele lê o texto da primeira página do PDF,
   detecta sozinho qual tipo de documento é, tenta identificar os campos
   daquele tipo, e mostra uma tela de confirmação pra você conferir/corrigir
   antes de salvar (isso não é automático "sem revisão" de propósito, pra
   evitar erro).
4. Ao confirmar, ele renomeia o arquivo para o padrão configurado em
   montar_novo_nome(), que muda conforme o tipo detectado.

TIPOS DE DOCUMENTO RECONHECIDOS (5 no total):
- "empenho"                -> Empenho Parcela normal. Preserva o DOC_XXXX
                               original. Ex: DOC_0072_237_1092_(1)_2025.pdf
- "extra_orcamentario"      -> Nota de Ordem de Pagamento. Também preserva
                               o DOC_XXXX. Ex: DOC_0072_458_2025.pdf
- "empenho_tipo"            -> Empenho Estimativo (EE) ou Global (EG),
                               reconhecido pelo campo "Tipo:". NÃO preserva
                               o DOC_XXXX. Ex: EE_93.pdf, EG_33.pdf
- "anulacao_empenho"        -> Anulação de Empenho (AE), reconhecida pelo
                               TÍTULO do documento ("ANULAÇÃO DE EMPENHO"),
                               não pelo campo "Tipo:". NÃO preserva o
                               DOC_XXXX. Ex: AE_29.pdf
- "complementacao_empenho"  -> Complementação de Empenho (EC), reconhecida
                               pelo TÍTULO do documento ("COMPLEMENTAÇÃO DE
                               EMPENHO"), não pelo campo "Tipo:". NÃO
                               preserva o DOC_XXXX. Ex: EC_21.pdf

POR QUE ANULAÇÃO E COMPLEMENTAÇÃO SÃO SEPARADAS DE EE/EG:
O campo "Tipo:" dentro de uma Anulação ou Complementação diz respeito ao
empenho ORIGINAL que está sendo anulado/complementado (que pode ser
Global, Estimativo ou até Ordinário) - ele não diz se o documento em si é
uma anulação ou complementação. Por isso a classificação AE/EC tem que
vir do TÍTULO do documento (ex: "ANULAÇÃO DE EMPENHO" /
"COMPLEMENTAÇÃO DE EMPENHO"), verificado ANTES de olhar o campo "Tipo:".
Só depois de descartar Anulação e Complementação é que o programa olha
o campo "Tipo:" pra decidir entre Estimativo (EE) e Global (EG).

SOBRE O MODO AUTOMÁTICO (IMPORTANTE):
Os arquivos detectados na pasta são processados UM DE CADA VEZ, numa fila
(queue.Queue), nunca ao mesmo tempo. Isso evita o bug clássico de um
arquivo novo "atropelar" os dados do arquivo anterior antes de ele ser
salvo - se vários PDFs chegarem juntos (ex: scan em lote), eles esperam
na fila e são processados um por um, na ordem de chegada.

COMO O PROGRAMA SABE O QUE É "NOVO": em vez de reconhecer um padrão
específico de nome de arquivo cru (o que quebraria se o scanner mudasse
de nome), o programa reconhece o que ELE MESMO já produziu como saída
(ver PADRAO_ARQUIVO_JA_PROCESSADO) e trata todo o resto como novo.

IMPORTANTE - PARTE QUE PRECISA SER AJUSTADA COM O DOCUMENTO REAL:
Os "padrões de busca" (regex) na seção CONFIGURAÇÃO DE EXTRAÇÃO abaixo
foram ajustados com documentos reais da prefeitura, mas cada novo tipo de
documento ou variação de scan pode precisar de ajuste fino. Em especial,
os padrões de título de ANULAÇÃO e COMPLEMENTAÇÃO (mais abaixo) foram
escritos a partir da descrição do formato - confira com um PDF real assim
que possível e ajuste PADRAO_TITULO_ANULACAO / PADRAO_TITULO_COMPLEMENTACAO
se o texto extraído vier diferente.
"""

import os
import re
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import pdfplumber
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

# pytesseract é OPCIONAL: só é usado como último recurso, quando o texto
# embutido no PDF vem corrompido (comum em scans com OCR malfeito da
# própria impressora). Se não estiver instalado no computador, o programa
# continua funcionando normalmente - só não tem esse fallback extra, e os
# arquivos que precisariam dele caem na tela de revisão manual, como já
# acontecia antes.
try:
    import pytesseract

    # Caminho onde o Tesseract-OCR foi instalado nesta máquina. Se um dia
    # o programa for instalado em outro computador e o Tesseract ficar em
    # outro lugar, é só atualizar essa linha (ou apagá-la, se o Tesseract
    # já estiver no PATH do Windows).
    pytesseract.pytesseract.tesseract_cmd = (
        r"C:\Users\Prefeitura\AppData\Local\Tesseract-OCR\tesseract.exe"
    )

    OCR_DISPONIVEL = True
except ImportError:
    OCR_DISPONIVEL = False


# =========================================================================
# CONFIGURAÇÃO DE EXTRAÇÃO
# Ajuste os padrões abaixo quando tivermos o texto real do PDF.
# Cada campo tem uma LISTA de padrões. Se o mesmo campo aparecer em mais
# de um lugar do documento com padrões diferentes, o programa tenta todos
# e avisa se os valores encontrados não baterem entre si.
# =========================================================================

PADROES_EMPENHO = {
    "ficha": [
        r"da\s*Ficha[\s\S]*?(\d{6,7})/\d{4}",
    ],
    "empenho": [
        r"do\s*Empenho[\s\S]*?(\d{6,7})/\d{4}",
        r"EMPENHO\s*PARCELA\s*[:,]\s*(\d+)\s*-\s*\d+",
    ],
    "parcela": [
        r"EMPENHO\s*PARCELA\s*[:,]\s*\d+\s*-\s*(\d+)",
    ],
    "ano": [
        r"Exerc[íi]cio\s*de\s*(\d{4})",
        r"EMPENHO\s*PARCELA\s*[:,]\s*\d+\s*-\s*\d+\s*/\s*(\d{4})",
        r"da\s*Ficha[\s\S]*?\d{6,7}/(\d{4})",
        r"do\s*Empenho[\s\S]*?\d{6,7}/(\d{4})",
    ],
}

# Documentos "Extra Orçamentário" (Nota de Ordem de Pagamento) têm uma
# estrutura bem mais simples: só o número da nota e o ano importam.
PADROES_EXTRA_ORCAMENTARIO = {
    "numero": [
        r"NOTA\s*DE\s*ORDEM\s*DE\s*PAGAMENTO\s*N[ºo°]*\s*(\d{4,7})/\d{4}",
    ],
    "ano": [
        r"NOTA\s*DE\s*ORDEM\s*DE\s*PAGAMENTO\s*N[ºo°]*\s*\d{4,7}/(\d{4})",
        r"Exerc[íi]cio\s*:?\s*(\d{4})",
    ],
}

ROTULOS_EMPENHO = {
    "ficha": "Ficha",
    "empenho": "Empenho",
    "parcela": "Parcela",
    "ano": "Ano",
}

ROTULOS_EXTRA_ORCAMENTARIO = {
    "numero": "Número da Nota",
    "ano": "Ano",
}

# Padrão comum do número do empenho, usado por EE/EG/AE/EC - todos usam o
# mesmo layout limpo "NOTA DE EMPENHO" / "EMPENHO Nº ...".
_PADRAO_NUMERO_EMPENHO = r"EMPENHO\s*N['´o°]*\s*([\doO]{4,7})/\d{4}"

# Empenho Estimativo (EE) ou Global (EG) - identificados pelo campo
# "Tipo:". Só chega aqui depois que o programa já checou (e descartou)
# que NÃO é uma Anulação nem Complementação (ver detectar_tipo_documento).
PADROES_EMPENHO_TIPO = {
    "numero": [_PADRAO_NUMERO_EMPENHO],
    "tipo_texto": [
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(Estimativo|Global)",
    ],
}

ROTULOS_EMPENHO_TIPO = {
    "numero": "Número do Empenho",
    "tipo_texto": "Tipo (Estimativo/Global)",
}

# Anulação de Empenho (AE) - o código AE vem do TÍTULO do documento, não
# do campo "Tipo:" (que aqui descreve o empenho original sendo anulado,
# e pode ser Global, Estimativo ou Ordinário). O campo "tipo_original" é
# só informativo, pra você conferir na tela de confirmação - não entra
# no nome do arquivo.
PADROES_ANULACAO_EMPENHO = {
    "numero": [_PADRAO_NUMERO_EMPENHO],
    "tipo_original": [
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(Estimativo|Global|Ordin[aá]rio)",
    ],
}

ROTULOS_ANULACAO_EMPENHO = {
    "numero": "Número do Empenho anulado",
    "tipo_original": "Tipo do empenho original (informativo)",
}

# Complementação de Empenho (EC) - mesma lógica da Anulação: o código EC
# vem do TÍTULO do documento, não do campo "Tipo:".
PADROES_COMPLEMENTACAO_EMPENHO = {
    "numero": [_PADRAO_NUMERO_EMPENHO],
    "tipo_original": [
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(Estimativo|Global|Ordin[aá]rio)",
    ],
}

ROTULOS_COMPLEMENTACAO_EMPENHO = {
    "numero": "Número do Empenho complementado",
    "tipo_original": "Tipo do empenho original (informativo)",
}

# Mapeia o texto do campo "Tipo" pro código de 2 letras usado no nome
# final do arquivo - usado SOMENTE pelo tipo "empenho_tipo" (EE/EG).
CODIGO_POR_TIPO_TEXTO = {
    "estimativo": "EE",
    "global": "EG",
}

# Código fixo de 2 letras para os tipos cujo código NÃO depende do campo
# "Tipo:", e sim do título do documento (ver detectar_tipo_documento).
CODIGO_FIXO_POR_TIPO_DOCUMENTO = {
    "anulacao_empenho": "AE",
    "complementacao_empenho": "EC",
}


def normalizar_tipo_texto(valor):
    """Remove acentos e deixa minúsculo, pra bater com CODIGO_POR_TIPO_TEXTO."""
    import unicodedata

    sem_acento = unicodedata.normalize("NFKD", valor).encode("ascii", "ignore").decode()
    return sem_acento.lower().strip()

# Registro central dos tipos de documento suportados. Pra ensinar o
# programa a reconhecer um novo tipo de documento, basta adicionar uma
# entrada aqui com os padrões de busca e os rótulos da tela.
TIPOS_DOCUMENTO = {
    "empenho": {
        "padroes": PADROES_EMPENHO,
        "rotulos": ROTULOS_EMPENHO,
    },
    "extra_orcamentario": {
        "padroes": PADROES_EXTRA_ORCAMENTARIO,
        "rotulos": ROTULOS_EXTRA_ORCAMENTARIO,
    },
    "empenho_tipo": {
        "padroes": PADROES_EMPENHO_TIPO,
        "rotulos": ROTULOS_EMPENHO_TIPO,
    },
    "anulacao_empenho": {
        "padroes": PADROES_ANULACAO_EMPENHO,
        "rotulos": ROTULOS_ANULACAO_EMPENHO,
    },
    "complementacao_empenho": {
        "padroes": PADROES_COMPLEMENTACAO_EMPENHO,
        "rotulos": ROTULOS_COMPLEMENTACAO_EMPENHO,
    },
}

# Padrões de TÍTULO usados para reconhecer Anulação e Complementação.
# IMPORTANTE: ajustar aqui se o texto extraído do PDF real vier diferente
# (ex: "NOTA DE ANULAÇÃO DE EMPENHO" em vez de só "ANULAÇÃO DE EMPENHO").
PADRAO_TITULO_ANULACAO = r"ANULA[CÇ][AÃ]O\s*DE\s*EMPENHO"
PADRAO_TITULO_COMPLEMENTACAO = r"COMPLEMENTA[CÇ][AÃ]O\s*DE\s*EMPENHO"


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
    if re.search(r"NOTA\s*DE\s*ORDEM\s*DE\s*PAGAMENTO", texto, re.IGNORECASE):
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

# Campos cujo valor deve ter os zeros à esquerda removidos
# (ex: "0000237" -> "237"), porque é assim que aparece no nome do arquivo.
CAMPOS_SEM_ZERO_ESQUERDA = {"ficha", "empenho", "numero"}

# Prefixo que a impressora gera (ex: DOC_0072) - usado para manter o
# início do nome do arquivo igual ao original.
PADRAO_PREFIXO = r"^(DOC_\d+)"

# Nomes finais que o PRÓPRIO programa gera (depois de processar). Em vez
# de tentar adivinhar todo formato que um scanner pode usar pra nomear um
# arquivo novo (DOC_0001, data/hora, etc.), o programa faz o caminho
# inverso: reconhece o que ELE MESMO já produziu, e trata tudo o mais
# como "ainda não processado". Isso funciona não importa como o scanner
# nomeia o arquivo original.
#
# ATENÇÃO - por que cada padrão é ESPECÍFICO (não é só "DOC_\d+_..."):
# Quando vários empenhos por tipo (EE/EG/AE/EC) são escaneados de uma vez
# só, a impressora reaproveita o prefixo do primeiro arquivo e empilha um
# carimbo de data/hora nos demais, tipo:
#   DOC_0050.pdf
#   DOC_0050_24-07-2026084310955.pdf
#   DOC_0050_24-07-2026084318400.pdf
# Um padrão largo como "DOC_\d+_.+\.pdf" bateria com esses nomes crus do
# scanner (que têm hífen no meio, de data) e o programa ia achar, por
# engano, que eles já tinham sido renomeados - por isso cada padrão abaixo
# exige a estrutura EXATA que o programa gera (só dígitos/parênteses,
# nunca hífen), o que não bate com o nome cru do scanner.
PADRAO_ARQUIVO_JA_PROCESSADO = re.compile(
    r"^(?:"
    r"DOC_\d+_\d+_\d+_\(\d+\)_\d{4}"   # empenho: DOC_0072_237_1092_(1)_2025
    r"|DOC_\d+_\d+_\d{4}"              # extra orçamentário: DOC_0072_458_2025
    r"|(?:EE|EG|AE|EC|EX)_?\d+"        # empenho por tipo: EE_93, EG_33, AE_29, EC_21
    r")\.pdf$",
    re.IGNORECASE,
)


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
            str(int(v.replace("o", "0").replace("O", "0"))) for v in valores_encontrados
        ]
    else:
        valores_normalizados = valores_encontrados

    houve_divergencia = len(set(valores_normalizados)) > 1
    return valores_normalizados[0], houve_divergencia


# Tipos de documento cujo campo "numero" vem do padrão "EMPENHO Nº .../...."
# (título da NOTA DE EMPENHO/ANULAÇÃO/COMPLEMENTAÇÃO) - são os que se
# beneficiam do fallback de OCR abaixo, porque são justamente os PDFs
# escaneados em lote (mais sujeitos a essa camada de OCR malfeita da
# impressora).
_TIPOS_COM_FALLBACK_OCR_NUMERO = {"empenho_tipo", "anulacao_empenho", "complementacao_empenho"}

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
        config = r"--psm 8 -c tessedit_char_whitelist=0123456789/"
        texto_lido = pytesseract.image_to_string(imagem, config=config).strip()
    except Exception:
        return None

    if _PADRAO_RESULTADO_OCR_VALIDO.match(texto_lido):
        return texto_lido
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
        # _TIPOS_COM_FALLBACK_OCR_NUMERO acima). Isso cobre exatamente o
        # caso dos PDFs escaneados em lote com OCR malfeito da impressora.
        if tipo in _TIPOS_COM_FALLBACK_OCR_NUMERO and not resultado.get("numero"):
            numero_ano_ocr = _tentar_ocr_numero_do_titulo(pagina)
            if numero_ano_ocr:
                numero_str, _ano_str = numero_ano_ocr.split("/")
                resultado["numero"] = str(int(numero_str))

    return tipo, resultado, divergencias, texto


def obter_prefixo(nome_arquivo):
    m = re.match(PADRAO_PREFIXO, nome_arquivo)
    if m:
        return m.group(1)
    # Se não encontrar o padrão DOC_XXXX, usa o nome original sem extensão
    return os.path.splitext(nome_arquivo)[0]


def sanitizar_para_nome_arquivo(valor):
    """Troca caracteres que não podem aparecer em nome de arquivo no Windows."""
    return valor.replace("/", "-").replace("\\", "-")


def montar_novo_nome(tipo, prefixo, valores):
    if tipo == "extra_orcamentario":
        return f"{prefixo}_{valores.get('numero', '')}_{valores.get('ano', '')}.pdf"

    if tipo == "empenho_tipo":
        # EE ou EG - código vem do campo "Tipo:" (Estimativo/Global)
        tipo_texto = valores.get("tipo_texto", "")
        codigo = CODIGO_POR_TIPO_TEXTO.get(normalizar_tipo_texto(tipo_texto), "EX")
        return f"{codigo}_{valores.get('numero', '')}.pdf"

    if tipo in CODIGO_FIXO_POR_TIPO_DOCUMENTO:
        # AE ou EC - código vem do TÍTULO do documento, não do campo
        # "Tipo:" (que aqui é só informativo sobre o empenho original).
        codigo = CODIGO_FIXO_POR_TIPO_DOCUMENTO[tipo]
        return f"{codigo}_{valores.get('numero', '')}.pdf"

    # padrão "empenho" (também usado como fallback pra tipo desconhecido)
    return (
        f"{prefixo}_{valores.get('ficha', '')}_{valores.get('empenho', '')}"
        f"_({valores.get('parcela', '')})_{valores.get('ano', '')}.pdf"
    )


def arquivo_esta_estavel(caminho, checagens=3, intervalo=0.5):
    """
    Espera o tamanho do arquivo parar de mudar antes de processar.
    Evita ler um PDF que o scanner ainda está gravando.
    """
    tamanho_anterior = -1
    estavel_desde = 0
    while estavel_desde < checagens:
        try:
            tamanho_atual = os.path.getsize(caminho)
        except OSError:
            return False
        if tamanho_atual == tamanho_anterior and tamanho_atual > 0:
            estavel_desde += 1
        else:
            estavel_desde = 0
        tamanho_anterior = tamanho_atual
        time.sleep(intervalo)
    return True


# =========================================================================
# CALCULADORA DE DIVISÃO DE PASTAS FÍSICAS (por número de folhas)
# -------------------------------------------------------------------------
# Função separada do fluxo de renomear. Serve pra responder: "dado tudo
# que já foi escaneado numa pasta, onde eu corto pra montar pastas físicas
# de ~200 folhas cada, sem dividir um documento no meio?"
#
# Regra de decisão quando um documento não cabe inteiro: comparar o total
# SEM esse documento (pasta fica menor que o alvo) contra o total COM esse
# documento (pasta fica maior que o alvo) - fecha a pasta na opção que
# ficar mais perto do alvo. Em empate, fica com MENOS (fecha antes).
#
# SOBRE A ORDEM DOS DOCUMENTOS (IMPORTANTE):
# A ordem usada aqui é o NÚMERO DO EMPENHO (ou da nota) que já fica
# gravado no nome do arquivo depois de renomeado - não a data de criação
# do arquivo. Data de criação parece razoável à primeira vista, mas não é
# garantia de ordem real (o sistema de arquivos não promete isso), e na
# prática já embaralhou documentos (ex: nº 430 aparecendo antes do 425).
# O número do empenho, por outro lado, é exatamente a referência que
# define a ordem física real dos documentos - e já está disponível em
# TODO arquivo renomeado pelo programa, então é uma fonte bem mais
# confiável.
# =========================================================================

def contar_paginas_pdf(caminho_pdf):
    """Retorna o número de páginas de um PDF."""
    with pdfplumber.open(caminho_pdf) as pdf:
        return len(pdf.pages)


# Padrões pra extrair o número do empenho/nota já embutido no nome do
# arquivo, um padrão pra cada formato de saída que montar_novo_nome()
# pode gerar. A ordem da lista importa pouco aqui, cada um é específico
# o bastante pra não confundir com os outros.
_PADROES_NUMERO_NO_NOME_ARQUIVO = [
    re.compile(r"^(?:EE|EG|AE|EC|EX)_?(\d+)\.pdf$", re.IGNORECASE),           # EE_93, AE_29...
    re.compile(r"^DOC_\d+_\d+_(\d+)_\(\d+\)_\d{4}\.pdf$", re.IGNORECASE),      # DOC_..._<empenho>_(parcela)_ano
    re.compile(r"^DOC_\d+_(\d+)_\d{4}\.pdf$", re.IGNORECASE),                  # DOC_..._<numero>_ano (extra orç.)
]


def extrair_numero_de_ordenacao(nome_arquivo):
    """
    Tenta extrair o número do empenho/nota já embutido no nome do arquivo
    (funciona em qualquer arquivo que o programa já renomeou). Retorna um
    inteiro se conseguir, ou None se o nome não bater com nenhum formato
    conhecido - o que normalmente indica um arquivo que ainda não passou
    pelo renomeador.
    """
    for padrao in _PADROES_NUMERO_NO_NOME_ARQUIVO:
        m = padrao.match(nome_arquivo)
        if m:
            return int(m.group(1))
    return None


def listar_pdfs_em_ordem_real(pasta):
    """
    Lista os PDFs de uma pasta na ordem real dos documentos (pelo número
    do empenho/nota embutido no nome do arquivo), não em ordem alfabética
    nem por data de criação.

    Retorna (arquivos_reconhecidos, arquivos_nao_reconhecidos):
    - arquivos_reconhecidos: lista de caminhos, já ordenada pelo número
    - arquivos_nao_reconhecidos: lista de caminhos cujo nome não bateu com
      nenhum padrão conhecido (provavelmente ainda não foram renomeados) -
      esses ficam de fora da ordenação automática, pra não arriscar
      colocá-los no lugar errado.
    """
    todos = [
        os.path.join(pasta, nome)
        for nome in os.listdir(pasta)
        if nome.lower().endswith(".pdf")
    ]

    reconhecidos = []
    nao_reconhecidos = []
    for caminho in todos:
        numero = extrair_numero_de_ordenacao(os.path.basename(caminho))
        if numero is None:
            nao_reconhecidos.append(caminho)
        else:
            reconhecidos.append((numero, caminho))

    reconhecidos.sort(key=lambda item: item[0])
    caminhos_ordenados = [caminho for _, caminho in reconhecidos]

    return caminhos_ordenados, nao_reconhecidos


def calcular_divisao_pastas_fisicas(pasta, alvo_paginas):
    """
    Lê os PDFs da pasta na ordem real dos documentos (pelo número do
    empenho/nota embutido no nome, ver listar_pdfs_em_ordem_real), conta
    as páginas de cada um, e agrupa em "pastas físicas" o mais próximo
    possível de alvo_paginas, sem nunca dividir um arquivo entre duas
    pastas.

    Retorna (grupos, erros, nao_reconhecidos):
    - grupos: lista de (lista_de_(nome_arquivo, paginas), soma_do_grupo)
    - erros: lista de (nome_arquivo, mensagem_erro) para PDFs que não
      puderam ser lidos (ex: corrompido, protegido por senha)
    - nao_reconhecidos: lista de nomes de arquivo cujo nome não tem um
      número de empenho reconhecível (provavelmente não renomeados ainda)
      - ficaram de FORA do cálculo, precisam ser posicionados manualmente
    """
    caminhos, nao_reconhecidos = listar_pdfs_em_ordem_real(pasta)
    nomes_nao_reconhecidos = [os.path.basename(c) for c in nao_reconhecidos]

    dados = []
    erros = []
    for caminho in caminhos:
        nome = os.path.basename(caminho)
        try:
            paginas = contar_paginas_pdf(caminho)
        except Exception as e:
            erros.append((nome, str(e)))
            continue
        dados.append((nome, paginas))

    grupos = []
    grupo_atual = []
    soma_atual = 0

    for nome, paginas in dados:
        if grupo_atual and soma_atual + paginas > alvo_paginas:
            diff_sem = abs(alvo_paginas - soma_atual)
            diff_com = abs(alvo_paginas - (soma_atual + paginas))
            if diff_sem <= diff_com:
                # fecha a pasta ANTES desse arquivo (ficar com menos é
                # igual ou mais perto do alvo do que ficar com mais)
                grupos.append((grupo_atual, soma_atual))
                grupo_atual = [(nome, paginas)]
                soma_atual = paginas
                continue
            # senão, inclui esse arquivo mesmo passando do alvo, porque
            # ficar com mais é mais perto do alvo do que ficar com menos
        grupo_atual.append((nome, paginas))
        soma_atual += paginas

    if grupo_atual:
        grupos.append((grupo_atual, soma_atual))

    return grupos, erros, nomes_nao_reconhecidos


# =========================================================================
# MONITORAMENTO DE PASTA (MODO AUTOMÁTICO)
# =========================================================================

class VigiaDePasta(FileSystemEventHandler):
    """
    Fica de olho na pasta escolhida. Quando aparece um PDF novo que ainda
    NÃO bate com um nome já processado pelo programa (não importa o nome
    que o scanner deu - DOC_0001, data/hora, aleatório, etc.), ele espera
    o arquivo terminar de ser escrito e coloca o caminho na fila.
    Cada arquivo é tratado de forma independente - nada de variável
    global compartilhada entre eventos.
    """

    def __init__(self, fila_saida):
        super().__init__()
        self.fila_saida = fila_saida

    def on_created(self, event):
        if event.is_directory:
            return
        nome_arquivo = os.path.basename(event.src_path)
        if not nome_arquivo.lower().endswith(".pdf"):
            return
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome_arquivo):
            return  # já é um nome que o programa mesmo gerou, ignora

        # Roda a espera de estabilidade numa thread separada, pra não
        # travar o watchdog, e só bota na fila quando o arquivo estiver
        # pronto de verdade.
        def esperar_e_enfileirar(caminho):
            if arquivo_esta_estavel(caminho):
                self.fila_saida.put(caminho)

        threading.Thread(
            target=esperar_e_enfileirar, args=(event.src_path,), daemon=True
        ).start()


# =========================================================================
# INTERFACE GRÁFICA
# =========================================================================

class App:
    INTERVALO_VERIFICACAO_FILA_MS = 800

    def __init__(self, root):
        self.root = root
        self.root.title("Renomeador de Empenhos")
        self.root.geometry("500x460")
        self.caminho_pdf = None

        self.campos = {}  # nome_campo -> tk.StringVar

        self.fila_arquivos = queue.Queue()
        self.observer = None
        self.pasta_monitorada = None
        self.processando_da_fila = False
        self.modo_auto = False
        self.pendentes = []  # lista de (caminho, motivo) que precisam revisão manual

        self._montar_tela_inicial()

    def _limpar_tela(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    # ---------------------------------------------------------------
    # TELA INICIAL
    # ---------------------------------------------------------------
    def _montar_tela_inicial(self):
        self._limpar_tela()

        tk.Label(
            self.root,
            text="Renomeador de Empenhos",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(25, 5))

        tk.Label(
            self.root,
            text="Escolha como processar os PDFs escaneados:",
            font=("Segoe UI", 10),
        ).pack(pady=(0, 20))

        tk.Button(
            self.root,
            text="Selecionar um PDF avulso",
            font=("Segoe UI", 11),
            width=30,
            command=self.selecionar_pdf,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Monitorar uma pasta (com confirmação)",
            font=("Segoe UI", 11),
            width=34,
            command=self.selecionar_pasta_para_monitorar,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Monitorar uma pasta (100% automático)",
            font=("Segoe UI", 11),
            width=34,
            command=self.selecionar_pasta_para_monitorar_auto,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Calcular divisão de pastas físicas (nº de folhas)",
            font=("Segoe UI", 11),
            width=34,
            command=self.abrir_calculadora_pastas,
        ).pack(pady=8)

    # ---------------------------------------------------------------
    # MODO MANUAL
    # ---------------------------------------------------------------
    def selecionar_pdf(self):
        caminho = filedialog.askopenfilename(
            title="Selecione o PDF do empenho",
            filetypes=[("Arquivos PDF", "*.pdf")],
        )
        if not caminho:
            return
        self._processar_arquivo(caminho, voltar_para="inicial")

    # ---------------------------------------------------------------
    # MODO AUTOMÁTICO (MONITORAR PASTA)
    # ---------------------------------------------------------------
    def selecionar_pasta_para_monitorar(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta para monitorar")
        if not pasta:
            return

        self.modo_auto = False
        self.pasta_monitorada = pasta
        self._iniciar_monitoramento(pasta)
        self._montar_tela_monitorando()

    def _iniciar_monitoramento(self, pasta):
        if self.observer is not None:
            self.observer.stop()
            self.observer.join()

        handler = VigiaDePasta(self.fila_arquivos)
        self.observer = Observer()
        self.observer.schedule(handler, pasta, recursive=False)
        self.observer.start()

        self.root.after(self.INTERVALO_VERIFICACAO_FILA_MS, self._verificar_fila)

    def _parar_monitoramento(self):
        if self.observer is not None:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        self.pasta_monitorada = None
        self.modo_auto = False
        self.pendentes = []
        self._montar_tela_inicial()

    def _montar_tela_monitorando(self):
        self._limpar_tela()
        self.root.geometry("500x460")

        tk.Label(
            self.root,
            text="Monitorando pasta (com confirmação):",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(25, 2))

        tk.Label(
            self.root,
            text=self.pasta_monitorada,
            font=("Segoe UI", 9),
            wraplength=460,
            fg="darkblue",
        ).pack(pady=(0, 15))

        self.status_var = tk.StringVar(
            value="Aguardando novos arquivos..."
        )
        tk.Label(
            self.root, textvariable=self.status_var, font=("Segoe UI", 10)
        ).pack(pady=10)

        tk.Label(
            self.root,
            text=(
                "Assim que um novo PDF aparecer nessa pasta, a tela de "
                "confirmação abre sozinha."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=460,
            justify="left",
        ).pack(pady=10, padx=20)

        tk.Button(
            self.root,
            text="Parar monitoramento",
            font=("Segoe UI", 11),
            command=self._parar_monitoramento,
        ).pack(pady=20)

    # ---------------------------------------------------------------
    # MODO 100% AUTOMÁTICO (SEM CONFIRMAR)
    # ---------------------------------------------------------------
    def selecionar_pasta_para_monitorar_auto(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta para monitorar")
        if not pasta:
            return

        self.modo_auto = True
        self.pasta_monitorada = pasta
        self.pendentes = []
        self._iniciar_monitoramento(pasta)
        self._montar_tela_monitorando_auto()

    def _montar_tela_monitorando_auto(self):
        self._limpar_tela()
        self.root.geometry("560x600")

        tk.Label(
            self.root,
            text="Monitorando pasta (100% automático):",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(20, 2))

        tk.Label(
            self.root,
            text=self.pasta_monitorada,
            font=("Segoe UI", 9),
            wraplength=520,
            fg="darkblue",
        ).pack(pady=(0, 10))

        tk.Label(
            self.root,
            text=(
                "Quando os dados forem encontrados sem divergência, o "
                "arquivo é renomeado sozinho, sem precisar confirmar. Se "
                "algo vier incompleto, o arquivo cai na lista de "
                "\"Precisa revisar\" abaixo, sem risco de salvar errado."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=520,
            justify="left",
        ).pack(pady=(0, 10), padx=20)

        tk.Label(self.root, text="Histórico:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=20
        )
        log_frame = tk.Frame(self.root)
        log_frame.pack(padx=20, pady=(2, 10), fill="both", expand=False)
        self.log_text = tk.Text(log_frame, height=8, font=("Consolas", 9), state="disabled")
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=scrollbar.set)

        tk.Label(
            self.root, text="Precisa revisar manualmente:", font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", padx=20, pady=(5, 2))
        self.pendentes_frame = tk.Frame(self.root)
        self.pendentes_frame.pack(padx=20, pady=(0, 10), fill="both", expand=True)

        tk.Button(
            self.root,
            text="Parar monitoramento",
            font=("Segoe UI", 11),
            command=self._parar_monitoramento,
        ).pack(pady=15)

        self._atualizar_lista_pendentes()

    def _log_auto(self, texto):
        if not hasattr(self, "log_text"):
            return
        self.log_text.config(state="normal")
        self.log_text.insert("end", texto + "\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _adicionar_pendente(self, caminho, motivo):
        self.pendentes.append((caminho, motivo))
        self._atualizar_lista_pendentes()

    def _atualizar_lista_pendentes(self):
        if not hasattr(self, "pendentes_frame"):
            return
        for widget in self.pendentes_frame.winfo_children():
            widget.destroy()

        if not self.pendentes:
            tk.Label(
                self.pendentes_frame,
                text="Nenhum arquivo pendente no momento.",
                font=("Segoe UI", 9),
                fg="gray40",
            ).pack(anchor="w", pady=4)
            return

        for caminho, motivo in list(self.pendentes):
            linha = tk.Frame(self.pendentes_frame)
            linha.pack(fill="x", pady=3)
            texto = f"{os.path.basename(caminho)} — {motivo}"
            tk.Label(
                linha, text=texto, font=("Segoe UI", 9), wraplength=380, justify="left"
            ).pack(side="left", fill="x", expand=True)
            tk.Button(
                linha,
                text="Revisar",
                font=("Segoe UI", 9),
                command=lambda c=caminho: self._revisar_pendente(c),
            ).pack(side="right", padx=5)

    def _revisar_pendente(self, caminho):
        self.pendentes = [(c, m) for c, m in self.pendentes if c != caminho]
        self._atualizar_lista_pendentes()
        self.processando_da_fila = True
        self._processar_arquivo(caminho, voltar_para="monitorando_auto")

    def _processar_arquivo_auto(self, caminho):
        nome_arquivo = os.path.basename(caminho)
        try:
            tipo, dados, divergencias, texto = extrair_dados(caminho)
        except Exception as e:
            self._log_auto(f"❌ Erro ao ler {nome_arquivo}: {e}")
            self._adicionar_pendente(caminho, "erro ao ler o PDF")
            return

        # "tipo_original" (AE/EC) é só informativo - não exigimos que
        # esteja preenchido pra liberar o processamento automático.
        campos_obrigatorios = {
            chave: valor
            for chave, valor in dados.items()
            if chave != "tipo_original"
        }
        campos_faltando = [chave for chave, valor in campos_obrigatorios.items() if not valor]
        if campos_faltando or divergencias:
            partes = []
            if campos_faltando:
                partes.append("não encontrado: " + ", ".join(campos_faltando))
            if divergencias:
                partes.append("divergência em: " + ", ".join(divergencias))
            motivo = "; ".join(partes)
            self._log_auto(f"⚠ {nome_arquivo} precisa de revisão ({motivo})")
            self._adicionar_pendente(caminho, motivo)
            return

        prefixo = obter_prefixo(nome_arquivo)
        novo_nome = montar_novo_nome(tipo, prefixo, dados)
        pasta = os.path.dirname(caminho)
        novo_caminho = os.path.join(pasta, novo_nome)

        if os.path.exists(novo_caminho):
            base, ext = os.path.splitext(novo_nome)
            contador = 2
            while os.path.exists(os.path.join(pasta, f"{base}_v{contador}{ext}")):
                contador += 1
            novo_nome = f"{base}_v{contador}{ext}"
            novo_caminho = os.path.join(pasta, novo_nome)

        try:
            os.rename(caminho, novo_caminho)
        except Exception as e:
            self._log_auto(f"❌ Erro ao renomear {nome_arquivo}: {e}")
            self._adicionar_pendente(caminho, "erro ao renomear")
            return

        self._log_auto(f"✅ {nome_arquivo} → {novo_nome}")

    def _verificar_fila(self):
        if self.pasta_monitorada is None:
            return

        if self.modo_auto:
            if not self.processando_da_fila:
                while True:
                    try:
                        caminho = self.fila_arquivos.get_nowait()
                    except queue.Empty:
                        break
                    self._processar_arquivo_auto(caminho)
        else:
            # Só processa um arquivo por vez. Se já tiver uma confirmação
            # aberta, não faz nada agora - o próximo ciclo tenta de novo.
            if not self.processando_da_fila:
                try:
                    caminho = self.fila_arquivos.get_nowait()
                except queue.Empty:
                    caminho = None

                if caminho is not None:
                    self.processando_da_fila = True
                    if hasattr(self, "status_var"):
                        self.status_var.set(
                            f"Novo arquivo detectado: {os.path.basename(caminho)}"
                        )
                    self._processar_arquivo(caminho, voltar_para="monitorando")

        # Continua verificando a fila enquanto a pasta estiver sendo
        # monitorada (mesmo com a tela de confirmação aberta, o after
        # continua rodando em paralelo).
        if self.pasta_monitorada is not None:
            self.root.after(self.INTERVALO_VERIFICACAO_FILA_MS, self._verificar_fila)

    # ---------------------------------------------------------------
    # PROCESSAMENTO COMUM (usado pelos dois modos)
    # ---------------------------------------------------------------
    def _processar_arquivo(self, caminho, voltar_para):
        self.caminho_pdf = caminho
        self.voltar_para = voltar_para  # "inicial" ou "monitorando"

        try:
            tipo, dados, divergencias, texto = extrair_dados(caminho)
        except Exception as e:
            messagebox.showerror("Erro ao ler PDF", f"Não consegui ler o PDF:\n{e}")
            self.processando_da_fila = False
            return

        self.tipo_documento = tipo
        self.dados_extraidos = dados
        self.divergencias = divergencias
        self._montar_tela_confirmacao()

    def _montar_tela_confirmacao(self):
        self._limpar_tela()

        nome_arquivo = os.path.basename(self.caminho_pdf)
        prefixo = obter_prefixo(nome_arquivo)
        self.prefixo = prefixo

        tk.Label(
            self.root,
            text=f"Arquivo: {nome_arquivo}",
            font=("Segoe UI", 10, "bold"),
        ).pack(pady=(15, 5))

        nomes_tipo = {
            "empenho": "Empenho",
            "extra_orcamentario": "Extra Orçamentário",
            "empenho_tipo": "Empenho Estimativo (EE) ou Global (EG)",
            "anulacao_empenho": "Anulação de Empenho (AE)",
            "complementacao_empenho": "Complementação de Empenho (EC)",
        }
        tk.Label(
            self.root,
            text=f"Tipo detectado: {nomes_tipo.get(self.tipo_documento, self.tipo_documento)}",
            font=("Segoe UI", 9),
            fg="gray30",
        ).pack(pady=(0, 5))

        if self.divergencias:
            aviso = (
                "⚠ Atenção: encontrei valores diferentes para: "
                + ", ".join(self.divergencias)
                + ". Confira com cuidado abaixo."
            )
            tk.Label(
                self.root,
                text=aviso,
                fg="darkred",
                wraplength=460,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(pady=5, padx=20)

        campos_frame = tk.Frame(self.root)
        campos_frame.pack(pady=10, padx=20, fill="x")

        rotulos = TIPOS_DOCUMENTO[self.tipo_documento]["rotulos"]

        self.campos = {}
        for i, (chave, rotulo) in enumerate(rotulos.items()):
            tk.Label(campos_frame, text=f"{rotulo}:", font=("Segoe UI", 10)).grid(
                row=i, column=0, sticky="w", pady=6
            )
            var = tk.StringVar(value=self.dados_extraidos.get(chave, ""))
            self.campos[chave] = var
            entry = tk.Entry(campos_frame, textvariable=var, font=("Segoe UI", 10), width=22)
            entry.grid(row=i, column=1, pady=6, padx=10)
            var.trace_add("write", lambda *args: self._atualizar_preview())

        tk.Label(self.root, text="Nome final do arquivo:", font=("Segoe UI", 10, "bold")).pack(
            pady=(15, 2)
        )
        self.preview_var = tk.StringVar()
        tk.Label(
            self.root,
            textvariable=self.preview_var,
            font=("Segoe UI", 10),
            fg="darkblue",
            wraplength=460,
        ).pack(pady=2, padx=20)

        botoes_frame = tk.Frame(self.root)
        botoes_frame.pack(pady=20)

        tk.Button(
            botoes_frame,
            text="Confirmar e renomear",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self.confirmar_renomear,
        ).grid(row=0, column=0, padx=10)

        tk.Button(
            botoes_frame,
            text="Cancelar",
            font=("Segoe UI", 11),
            command=self._cancelar_confirmacao,
        ).grid(row=0, column=1, padx=10)

        self._atualizar_preview()

    def _cancelar_confirmacao(self):
        self.processando_da_fila = False
        if self.voltar_para == "monitorando" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando()
        elif self.voltar_para == "monitorando_auto" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando_auto()
        else:
            self._montar_tela_inicial()

    def _atualizar_preview(self):
        valores = {chave: var.get().strip() for chave, var in self.campos.items()}
        novo_nome = montar_novo_nome(self.tipo_documento, self.prefixo, valores)
        self.preview_var.set(novo_nome)

    def confirmar_renomear(self):
        valores = {chave: var.get().strip() for chave, var in self.campos.items()}

        # "tipo_original" (AE/EC) é só informativo - não bloqueia a
        # confirmação se vier vazio, já que não entra no nome do arquivo.
        campos_obrigatorios = {
            chave: valor for chave, valor in valores.items() if chave != "tipo_original"
        }
        if not all(campos_obrigatorios.values()):
            messagebox.showwarning(
                "Campos incompletos",
                "Preencha todos os campos obrigatórios antes de confirmar.",
            )
            return

        novo_nome = montar_novo_nome(self.tipo_documento, self.prefixo, valores)
        pasta = os.path.dirname(self.caminho_pdf)
        novo_caminho = os.path.join(pasta, novo_nome)

        if os.path.exists(novo_caminho):
            resposta = messagebox.askyesno(
                "Arquivo já existe",
                f"Já existe um arquivo chamado:\n{novo_nome}\n\nDeseja sobrescrever?",
            )
            if not resposta:
                return

        try:
            os.rename(self.caminho_pdf, novo_caminho)
        except Exception as e:
            messagebox.showerror("Erro ao renomear", f"Não consegui renomear:\n{e}")
            return

        messagebox.showinfo("Pronto!", f"Arquivo renomeado para:\n{novo_nome}")

        self.processando_da_fila = False
        if self.voltar_para == "monitorando" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando()
        elif self.voltar_para == "monitorando_auto" and self.pasta_monitorada is not None:
            self._log_auto(f"✅ {os.path.basename(self.caminho_pdf)} → {novo_nome} (revisado manualmente)")
            self._montar_tela_monitorando_auto()
        else:
            self._montar_tela_inicial()

    # ---------------------------------------------------------------
    # CALCULADORA DE DIVISÃO DE PASTAS FÍSICAS
    # ---------------------------------------------------------------
    def abrir_calculadora_pastas(self):
        self.pasta_calculadora = None
        self._montar_tela_calculadora_pastas()

    def _montar_tela_calculadora_pastas(self):
        self._limpar_tela()
        self.root.geometry("560x600")

        tk.Label(
            self.root,
            text="Divisão de pastas físicas",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(20, 5))

        tk.Label(
            self.root,
            text=(
                "Escolha a pasta com os PDFs já escaneados e o número de "
                "folhas alvo por pasta física. O programa conta as "
                "páginas de cada PDF e sugere onde cortar, sem nunca "
                "dividir um documento no meio."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=500,
            justify="left",
        ).pack(pady=(0, 15), padx=20)

        pasta_frame = tk.Frame(self.root)
        pasta_frame.pack(pady=5, padx=20, fill="x")

        self.pasta_calculadora_var = tk.StringVar(value="Nenhuma pasta selecionada")
        tk.Label(
            pasta_frame,
            textvariable=self.pasta_calculadora_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=380,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_frame,
            text="Escolher pasta...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_calculadora,
        ).pack(side="right", padx=5)

        alvo_frame = tk.Frame(self.root)
        alvo_frame.pack(pady=15)

        tk.Label(alvo_frame, text="Alvo de folhas por pasta:", font=("Segoe UI", 10)).pack(
            side="left", padx=5
        )
        self.alvo_paginas_var = tk.StringVar(value="200")
        tk.Entry(
            alvo_frame, textvariable=self.alvo_paginas_var, font=("Segoe UI", 10), width=8
        ).pack(side="left", padx=5)

        tk.Button(
            self.root,
            text="Calcular divisão",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self._calcular_e_mostrar_divisao,
        ).pack(pady=10)

        resultado_frame = tk.Frame(self.root)
        resultado_frame.pack(padx=20, pady=(5, 10), fill="both", expand=True)

        self.resultado_text = tk.Text(
            resultado_frame, font=("Consolas", 9), state="disabled", wrap="word"
        )
        self.resultado_text.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(resultado_frame, command=self.resultado_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.resultado_text.config(yscrollcommand=scrollbar.set)

        tk.Button(
            self.root,
            text="Voltar",
            font=("Segoe UI", 11),
            command=self._montar_tela_inicial,
        ).pack(pady=10)

    def _selecionar_pasta_calculadora(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta com os PDFs escaneados")
        if not pasta:
            return
        self.pasta_calculadora = pasta
        self.pasta_calculadora_var.set(pasta)

    def _escrever_resultado(self, texto):
        self.resultado_text.config(state="normal")
        self.resultado_text.delete("1.0", "end")
        self.resultado_text.insert("1.0", texto)
        self.resultado_text.config(state="disabled")

    def _calcular_e_mostrar_divisao(self):
        if not self.pasta_calculadora:
            messagebox.showwarning("Escolha uma pasta", "Selecione a pasta com os PDFs primeiro.")
            return

        try:
            alvo = int(self.alvo_paginas_var.get().strip())
            if alvo <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "Alvo inválido", "Digite um número inteiro maior que zero para o alvo de folhas."
            )
            return

        try:
            grupos, erros, nao_reconhecidos = calcular_divisao_pastas_fisicas(
                self.pasta_calculadora, alvo
            )
        except Exception as e:
            messagebox.showerror("Erro", f"Não consegui ler a pasta:\n{e}")
            return

        if not grupos and not erros and not nao_reconhecidos:
            self._escrever_resultado("Nenhum PDF encontrado nessa pasta.")
            return

        linhas = []
        total_geral = 0
        for i, (arquivos, soma) in enumerate(grupos, start=1):
            diferenca = soma - alvo
            sinal = "+" if diferenca >= 0 else ""
            linhas.append(f"===== PASTA {i}  —  {soma} folhas ({sinal}{diferenca} do alvo) =====")
            for nome, paginas in arquivos:
                linhas.append(f"    {nome}   ({paginas} folhas)")
            linhas.append("")
            total_geral += soma

        linhas.append(f"Total geral: {total_geral} folhas em {len(grupos)} pasta(s).")

        if erros:
            linhas.append("")
            linhas.append("⚠ Arquivos que NÃO entraram no cálculo (erro ao ler):")
            for nome, msg in erros:
                linhas.append(f"    {nome} — {msg}")

        if nao_reconhecidos:
            linhas.append("")
            linhas.append(
                "⚠ Arquivos SEM número de empenho reconhecível no nome "
                "(provavelmente ainda não renomeados) - ficaram de FORA "
                "da ordenação automática, posicione-os manualmente:"
            )
            for nome in nao_reconhecidos:
                linhas.append(f"    {nome}")

        self._escrever_resultado("\n".join(linhas))


if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()