"""
Separador de lote - Renomeador de Empenhos
--------------------------------------------------------------
Recebe um PDF grande, resultado de um scaneamento em lote no ADF
(vários documentos empilhados em sequência, cada um podendo ter 1 ou
mais páginas), e separa em PDFs individuais - um por documento -
prontos para entrar no fluxo normal de extração/renomeação já
existente (extracao.py + nomeacao.py).

COMO DETECTA ONDE UM DOCUMENTO TERMINA E OUTRO COMEÇA:
Reaproveita os mesmos padrões de reconhecimento de TIPO de documento já
usados em extracao.py (detectar_tipo_documento) - cada tipo tem uma
"assinatura" que só aparece na PRIMEIRA página de cada documento.

DOIS MODOS, PORQUE OS LOTES FÍSICOS SÃO SEPARADOS POR NATUREZA (ver
também o comentário em pastas_fisicas.py sobre isso):

- MODO "principal" (empenhos e extra orçamentários, os DOC_XXXX): só
  "EMPENHO PARCELA" e "NOTA DE ORDEM DE PAGAMENTO" contam como início
  de documento novo. Uma página com assinatura de AE/EG/EC/EE que
  apareça nesse tipo de lote é tratada como ANEXO do empenho principal
  (documentação de anulação/complementação/etc grampeada junto), não
  como um documento novo - não importa se o anexo vem antes, no meio
  ou depois das páginas do empenho principal dentro daquele documento.

- MODO "anexo" (lotes escaneados só com AE/EG/EC/EE avulsos, sem
  nenhum empenho principal junto): título de "ANULAÇÃO DE EMPENHO",
  "COMPLEMENTAÇÃO DE EMPENHO", ou o campo "Tipo: Estimativo/Global"
  contam como início de documento novo - esse é o caso em que esses
  tipos SÃO os próprios documentos a separar.

Qual modo usar não dá pra descobrir só pelo conteúdo (a ambiguidade é
exatamente essa) - por isso o modo é um parâmetro explícito, escolhido
pelo usuário (na tela do separador manual, ou ao ligar o monitoramento
automático) de acordo com que tipo de lote está sendo escaneado naquele
momento.

VERSÃO SEM FALLBACK DE OCR: se o texto embutido de uma página não tiver
nenhuma assinatura reconhecível (ex: cabeçalho corrompido ou ausente no
scan), essa página é tratada como continuação, sem tentar OCR. Motivo:
a versão com OCR (usando renderização de imagem via pdfplumber/Pillow)
foi associada a um fechamento abrupto do programa no Windows, sem
nenhum erro do Python visível - suspeita de crash de baixo nível numa
biblioteca nativa. Essa versão mais simples fica sem essa camada até
isolarmos a causa com segurança.

DETECÇÃO MULTI-SINAL:
O motor de detecção combina múltiplos sinais (regex, posição, layout)
com votação ponderada para maior robustez contra OCR corrompido.
"""

import os
import re
import pdfplumber
import unicodedata
from difflib import SequenceMatcher

from pypdf import PdfReader, PdfWriter
import logging
log = logging.getLogger(__name__)

from .config import PADRAO_TITULO_ANULACAO, PADRAO_TITULO_COMPLEMENTACAO
from .contador_minuta import obter_proxima_minuta, registrar_minutas_usadas
from utils.arquivo import remover_com_retry, renomear_com_retry
from core.orientacao import corrigir_orientacao_no_lugar
#from detection_engine import pagina_e_inicio_de_documento

_ALVO_CABECALHO_EMPENHO_PARCELA = "EMPENHOPARCELA"


def _normalizar_para_fuzzy(texto):
    """Remove acentos, mantém só letras, deixa maiúsculo - usado no
    fallback fuzzy de cabeçalho corrompido (ver
    _pagina_tem_cabecalho_empenho_fuzzy)."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return "".join(c for c in sem_acento if c.isalpha()).upper()


# Frases que, se aparecerem no início da página, indicam que ela é de
# OUTRO tipo de documento (AE, Extra Orçamentário) - mesmo que contenham
# a palavra "Empenho" isolada, o que gera falso positivo no fuzzy match
# contra "EMPENHOPARCELA" (ex: "Autorização de Empenho" compartilha "DE
# EMPENHO" quase por completo com o alvo, mesmo a página não sendo um
# cabeçalho de DOC). Guardadas em texto bruto e normalizadas com a MESMA
# função usada no texto da página (_normalizar_para_fuzzy), pra garantir
# que a comparação de substring seja sempre feita na "linguagem" certa
# (maiúsculo, sem acento, sem espaço/pontuação).
# PRECISA vir DEPOIS de _normalizar_para_fuzzy estar definida acima -
# essa linha já chama a função no carregamento do módulo.
_MARCADORES_OUTRO_TIPO_BRUTOS = (
    "AUTORIZACAO DE EMPENHO",       # título da AE
    "AUTORIZACAO DE FORNECIMENTO",  # título alternativo da AE ("Autorização de Fornecimento/Execução")
    "NOTA DE ORDEM DE PAGAMENTO",   # título do Extra Orçamentário
    "NOTA DE EMPENHO",              # página 2 nativa do próprio DOC (anexo, nunca início de documento
                                     # novo) - "NOTA DE EMPENHO" sozinho tem letras parecidas demais com
                                     # o alvo do fuzzy ("EMPENHOPARCELA") e causava corte falso aqui
)
_MARCADORES_OUTRO_TIPO_FUZZY = tuple(
    _normalizar_para_fuzzy(m) for m in _MARCADORES_OUTRO_TIPO_BRUTOS
)


def _pagina_tem_cabecalho_empenho_fuzzy(texto, limiar=0.72):
    """
    Último fallback pro modo 'principal': quando o cabeçalho "EMPENHO
    PARCELA" sai tão corrompido que nenhum regex literal bate mais -
    letra trocada (P->f), acento indevido (A->Â), letras extras
    intercaladas (EMPENHO -> EMmPEaNH)O), dígrafo errado (M->NI), ou
    até a ORDEM das letras embaralhada por falha de extração de texto
    (quando o pdfplumber lê os caracteres em posições fora de ordem,
    um por linha) - compara por SIMILARIDADE em vez de regex exato.

    Estratégia: pega só o INÍCIO do texto da página (onde o cabeçalho
    sempre aparece), remove tudo que não é letra (acento, número,
    pontuação, espaço/quebra de linha) e testa a semelhança dessa
    "sopa de letras" contra "EMPENHOPARCELA" em janelas de tamanho
    variável (usando difflib.SequenceMatcher) - a janela precisa ser
    bem mais larga que o alvo (+12 caracteres de folga) porque, no
    caso de ordem embaralhada, as letras corretas ficam espalhadas por
    um trecho bem maior que as 14 letras do alvo.

    Limiar 0.72 validado contra 5 casos reais de corrupção (razão
    0.800-1.000, incluindo o caso de ordem embaralhada) e 10 páginas
    de continuação reais (razão 0.417-0.583) - folga confortável dos
    dois lados.

    GUARDA DE EXCLUSÃO (adicionada após falso positivo real): antes de
    testar a similaridade, verifica se a página contém literalmente o
    título de OUTRO tipo de documento (AE, Extra Orçamentário). Se
    contiver, a página NÃO é tratada como cabeçalho "EMPENHO PARCELA",
    mesmo que o SequenceMatcher batesse por coincidência de letras
    soltas (caso real: página de "Autorização de Empenho" embutida num
    lote de DOC foi cortada como se fosse início de um DOC novo, porque
    "DE EMPENHO" já cobre boa parte do alvo por acaso).
    """
    # Janela maior (400 chars) só pra checagem de marcador - independente
    # da janela de 150 usada no cálculo de similaridade logo abaixo.
    limpo_amplo = _normalizar_para_fuzzy(texto[:400])
    for marcador in _MARCADORES_OUTRO_TIPO_FUZZY:
        if marcador in limpo_amplo:
            return False

    limpo = limpo_amplo[:150]
    alvo_len = len(_ALVO_CABECALHO_EMPENHO_PARCELA)
    if len(limpo) < alvo_len - 4:
        return False

    melhor_razao = 0.0
    for tamanho in range(max(4, alvo_len - 4), alvo_len + 12):
        for i in range(0, max(1, len(limpo) - tamanho + 1)):
            trecho = limpo[i:i + tamanho]
            razao = SequenceMatcher(None, trecho, _ALVO_CABECALHO_EMPENHO_PARCELA).ratio()
            if razao > melhor_razao:
                melhor_razao = razao
            if melhor_razao >= limiar:
                return True

    return False


def _pagina_tem_cabecalho_empenho_por_posicao(pagina):
    """
    Detecta 'EMPENHO PARCELA' pela POSIÇÃO das palavras na página.
    O pdfplumber acerta a posição mesmo quando o texto está corrompido pelo OCR.
    
    Procura por uma palavra contendo "PARCEL" (cobre PARCELA, PARCEL, PARCEL T A, etc)
    e verifica se há "EMPENHO" (ou variações OCR como EMPENno, EMPENho, EMPENHo) 
    nas palavras próximas (mesma linha ou anteriores).
    """
    try:
        palavras = pagina.extract_words()
    except Exception:
        return False

    # Procura palavra que contenha "PARCEL" (cobre PARCELA, PARCEL, PARCEL T A, etc)
    idx_parcela = next(
        (i for i, p in enumerate(palavras) if "PARCEL" in p["text"].upper()),
        None
    )
    if idx_parcela is None:
        return False

    # Verifica se há "EMPENHO" (ou variações OCR) nas palavras próximas (mesma linha ou 5 anteriores)
    # Usa posição vertical (top) para detectar mesma linha
    parcela_top = palavras[idx_parcela]["top"]
    parcela_bottom = palavras[idx_parcela]["bottom"]
    
    # Padrão mais flexível para "EMPENHO" com erros de OCR comuns
    # Cobre: EMPENHO, EMPENno, EMPENHo, EMPENho, EMPEN, EMPENO, etc.
    # Match "EMPEN" seguido de 0-2 caracteres que podem ser H/h/O/o/n
    padrao_empenho_ocr = re.compile(r"EMPEN[HHOon]{0,2}$", re.IGNORECASE)
    
    for i in range(max(0, idx_parcela - 5), idx_parcela):
        palavra = palavras[i]
        texto_palavra = palavra["text"].upper()
        
        # Verifica se a palavra casa com o padrão flexível de EMPENHO
        if padrao_empenho_ocr.search(texto_palavra):
            # Verifica se está na mesma região vertical (mesma linha ou header)
            if (palavra["top"] <= parcela_bottom and 
                palavra["bottom"] >= parcela_top):
                return True
            # Mesmo se não for exatamente mesma linha, se estiver muito próximo verticalmente
            if abs(palavra["top"] - parcela_top) < 30:
                return True

    return False


# ---------------------------------------------------------------------------
# MODOS "AE" e "EC": início de documento = a NOTA (a página 1 do documento)
#
# Um documento de anulação/complementação tem várias páginas, e DUAS delas
# trazem o título no texto:
#   - "NOTA DE ANULAÇÃO DE EMPENHO Nº ..."        -> página 1 (INÍCIO)
#   - "AUTORIZAÇÃO DE ANULAÇÃO DE EMPENHO"        -> página 2 (ANEXO)
# O regex antigo (PADRAO_TITULO_ANULACAO) batia nas duas, então cortava na
# página 2; e, quando o OCR sujava a página 1 (ex: "ANULA(,'ÃO"), não batia
# nela - resultado: a página 1 ficava sozinha e o resto virava outro arquivo.
#
# Regra nova: só a NOTA abre documento. A comparação é feita sobre o texto
# normalizado (sem acento/pontuação/espaço), o que tolera até 3 caracteres
# de lixo no meio da palavra ANULAÇÃO/COMPLEMENTAÇÃO. A página de
# "AUTORIZAÇÃO DE ANULAÇÃO/COMPLEMENTAÇÃO" é excluída explicitamente.
# ---------------------------------------------------------------------------
_EXCLUI_AUTORIZACAO_ANULACAO = _normalizar_para_fuzzy("AUTORIZACAO DE ANULACAO")
_EXCLUI_AUTORIZACAO_COMPLEMENTACAO = _normalizar_para_fuzzy("AUTORIZACAO DE COMPLEMENTACAO")
_NOTA_ANULACAO_TOLERANTE = re.compile(r"NOTADEANULA[A-Z]{0,3}ODEEMPENHO")
_NOTA_COMPLEMENTACAO_TOLERANTE = re.compile(r"NOTADECOMPLEMENTA[A-Z]{0,3}ODEEMPENHO")


def _pagina_e_inicio_nota_anulacao(texto):
    limpo = _normalizar_para_fuzzy(texto[:400])
    if _EXCLUI_AUTORIZACAO_ANULACAO in limpo:
        return False
    if _NOTA_ANULACAO_TOLERANTE.search(limpo):
        return True
    # Fallback: título "puro" sem a palavra NOTA (layout antigo, se existir)
    return bool(re.search(PADRAO_TITULO_ANULACAO, texto[:400], re.IGNORECASE))


def _pagina_e_inicio_nota_complementacao(texto):
    limpo = _normalizar_para_fuzzy(texto[:400])
    if _EXCLUI_AUTORIZACAO_COMPLEMENTACAO in limpo:
        return False
    if _NOTA_COMPLEMENTACAO_TOLERANTE.search(limpo):
        return True
    return bool(re.search(PADRAO_TITULO_COMPLEMENTACAO, texto[:400], re.IGNORECASE))


MODOS_VALIDOS = ("principal", "AE", "EC", "EE", "EG")


def pagina_e_inicio_de_documento(texto, modo="principal", pagina=None):
    """
    Diz se o TEXTO (já extraído) de uma página bate com a "assinatura"
    de início de documento, de acordo com o modo escolhido.

    O modo agora é EXCLUSIVO: cada modo testa só a assinatura do seu
    próprio tipo. Qualquer página que não bata com a assinatura do modo
    escolhido é tratada como continuação do documento atual - é assim
    que um EE/EG/EC anexado dentro de uma AE (ou vice-versa) fica junto
    do documento principal daquele lote, em vez de virar um corte novo.
    """
    if modo not in MODOS_VALIDOS:
        raise ValueError(f"modo inválido: {modo!r} (use um de {MODOS_VALIDOS})")

    if modo == "principal":
        if re.search(r"EMPEN[HHOo]{0,2}\s*PARCELA", texto, re.IGNORECASE):
            return True
        if re.search(r"PEN[A-ZÇÃÕÁÉÍÓÚÀÊÔ0-9]{0,4}\s*PARCELA", texto, re.IGNORECASE):
            return True
        if re.search(r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO", texto, re.IGNORECASE):
            return True
        if re.search(r"NOTA\s*D[EÊÉF]\.?\s*[OÓ]RDEM\s*D[EÊÉF]\.?\s*PAGAMENTO", texto, re.IGNORECASE):
            return True
        # NOVO: segunda "DE" (antes de PAGAMENTO) virando consoante solta
        # (Dh, Db, DÊ...) e "PAGAMENTO" virando "PAC AMENTO" (G->C + espaço
        # extra intercalado). Caso real: "NOTA DE ORDEM Dh PAGAMENTO",
        # "NOTA DE ORDEM DÊ PAC AMENTO".
        if re.search(
            r"NOTA\s*D[EÊÉF]\.?\s*ORDEM\s*D[EÊÉFHhBb]\.?\s*PA[GC]\s*AMENTO",
            texto, re.IGNORECASE,
        ):
            return True
        # NOVO: "M" virando "IVI" (mesmo padrão de dígrafo já visto em
        # EMPENHO->ENIPENHO), podendo atingir o M de ORDEM e/ou o M de
        # PAGAMENTO. Caso real: "NOTA DE ORDEIVI DE PAGAMENTO",
        # "NOTA DE ORDEM DE PAG AIVIENTO".
        if re.search(
            r"NOTA\s*D[EÊÉF]\.?\s*ORD[EÊÉ]?(?:M|IVI)\s*D[EÊÉF]\.?\s*PA[GC]?\s*A(?:M|IVI)ENTO",
            texto, re.IGNORECASE,
        ):
            return True
        if pagina is not None and _pagina_tem_cabecalho_empenho_por_posicao(pagina):
            return True
        if _pagina_tem_cabecalho_empenho_fuzzy(texto):
            return True
        return False
    
    if modo == "AE":
        return _pagina_e_inicio_nota_anulacao(texto)

    if modo == "EC":
        return _pagina_e_inicio_nota_complementacao(texto)

    if modo == "EE":
        return bool(re.search(
            r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*Estimativo",
            texto,
            re.IGNORECASE,
        ))

    if modo == "EG":
        return bool(re.search(
            r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*Global",
            texto,
            re.IGNORECASE,
        ))
def agrupar_paginas_por_documento(caminho_pdf_lote, modo="principal"):
    """
    Lê o PDF de lote página por página e agrupa em documentos, usando
    pagina_e_inicio_de_documento (com o modo escolhido) pra decidir onde
    corta.

    Retorna uma lista de listas de índices de página (0-based), uma
    lista por documento. Ex: [[0], [1, 2], [3]] significa: documento 1
    = só a página 0; documento 2 = páginas 1 e 2 juntas; documento 3 =
    só a página 3.

    A primeira página do lote SEMPRE inicia um documento novo, mesmo
    que (por algum motivo raro) não bata com nenhuma assinatura
    conhecida - não faz sentido ela ser "continuação" de nada, já que
    é a primeira página do arquivo inteiro.
    """
    grupos = []
    grupo_atual = []

    with pdfplumber.open(caminho_pdf_lote) as pdf:
        for i, pagina in enumerate(pdf.pages):
            texto = pagina.extract_text() or ""
            # Passa o objeto pagina para fallback por posição (OCR corrompido)
            eh_inicio = pagina_e_inicio_de_documento(texto, modo=modo, pagina=pagina)

            if i == 0:
                grupo_atual = [0]
                continue

            if eh_inicio:
                grupos.append(grupo_atual)
                grupo_atual = [i]
            else:
                grupo_atual.append(i)

    if grupo_atual:
        grupos.append(grupo_atual)

    return grupos


def separar_pdf_em_documentos(caminho_pdf_lote, pasta_saida, modo="principal", remover_original=False):
    """
    Separa um PDF de lote em PDFs individuais, um por documento
    detectado (ver agrupar_paginas_por_documento), e salva na pasta de
    saída informada.

    O parâmetro "modo" ("principal" ou "anexo") diz qual regra de corte
    usar - ver a docstring do módulo pra entender a diferença.

    A NUMERAÇÃO (a "minuta", DOC_XXXX) de cada documento gerado é
    decidida pelo PRÓPRIO PROGRAMA - não depende do nome que o scanner
    deu ao PDF de lote original. O número inicial vem de
    obter_proxima_minuta() (contador_minuta.py), que continua de onde
    parou da última vez nessa pasta, comparando o contador salvo com o
    maior DOC_XXXX ainda visível na pasta (cobre também documentos
    avulsos escaneados por fora do separador).

    Os nomes de saída (DOC_XXXX.pdf) são de propósito pra NÃO baterem
    com PADRAO_ARQUIVO_JA_PROCESSADO (config.py). Assim, se essa pasta
    de saída for a mesma pasta monitorada pelo modo automático
    (monitoramento.py), cada PDF gerado aqui é reconhecido como "ainda
    não processado".

    O parâmetro "remover_original" controla um detalhe de segurança:
    se o chamador for apagar o PDF de lote original logo em seguida
    (como faz monitoramento.py no modo automático), passe
    remover_original=True: o programa escreve tudo em arquivos
    temporários primeiro, SÓ DEPOIS apaga o lote original - assim nunca
    existe risco de tentar sobrescrever um arquivo que ainda está sendo
    lido.

    Retorna a lista de caminhos dos PDFs individuais gerados, na ordem
    em que os documentos apareceram no lote original.
    """
    grupos = agrupar_paginas_por_documento(caminho_pdf_lote, modo=modo)
    os.makedirs(pasta_saida, exist_ok=True)

    temporarios = []
    with open(caminho_pdf_lote, "rb") as arquivo_lote:
        reader = PdfReader(arquivo_lote)
        for numero, indices_paginas in enumerate(grupos, start=1):
            writer = PdfWriter()
            for indice in indices_paginas:
                writer.add_page(reader.pages[indice])

            caminho_tmp = os.path.join(
                pasta_saida, f".tmp_separando_{os.getpid()}_{numero:04d}.pdf"
            )
            with open(caminho_tmp, "wb") as saida_tmp:
                writer.write(saida_tmp)
            temporarios.append(caminho_tmp)

            rel = corrigir_orientacao_no_lugar(caminho_tmp)
            if rel["giradas"]:
                log.info(f"Orientação corrigida em {os.path.basename(caminho_tmp)}: {rel['giradas']}")
            if rel["sem_certeza"]:
                log.warning(f"Página(s) em paisagem sem certeza em {os.path.basename(caminho_tmp)}: {rel['sem_certeza']}")

    if remover_original:
        try:
            # ANTES: os.remove(caminho_pdf_lote)
            if not remover_com_retry(caminho_pdf_lote):
                log.warning(f"Não foi possível remover lote original (travado): {caminho_pdf_lote}")
        except OSError:
            pass

    primeiro_numero, digitos = obter_proxima_minuta(pasta_saida)

    caminhos_gerados = []
    for indice, caminho_tmp in enumerate(temporarios):
        numero = primeiro_numero + indice
        nome_saida = f"DOC_{numero:0{digitos}d}.pdf"
        caminho_saida = os.path.join(pasta_saida, nome_saida)

        while os.path.exists(caminho_saida):
            numero += 1
            nome_saida = f"DOC_{numero:0{digitos}d}.pdf"
            caminho_saida = os.path.join(pasta_saida, nome_saida)

        # ANTES: os.replace(caminho_tmp, caminho_saida)
        if not renomear_com_retry(caminho_tmp, caminho_saida):
            raise OSError(f"Falha ao mover temporário para final (travado): {caminho_tmp} -> {caminho_saida}")
        caminhos_gerados.append(caminho_saida)

    ultimo_numero_usado = int(os.path.splitext(os.path.basename(caminhos_gerados[-1]))[0].split("_")[1])
    registrar_minutas_usadas(
        pasta_saida,
        primeiro_numero,
        quantidade=(ultimo_numero_usado - primeiro_numero + 1),
        digitos=digitos,
    )

    return caminhos_gerados