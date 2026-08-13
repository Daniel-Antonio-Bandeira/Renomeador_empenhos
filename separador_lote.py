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
"""

import os
import re

import pdfplumber
from pypdf import PdfReader, PdfWriter

from config import PADRAO_TITULO_ANULACAO, PADRAO_TITULO_COMPLEMENTACAO
from contador_minuta import obter_proxima_minuta, registrar_minutas_usadas

# Importa extracao.py só pra reaproveitar a configuração do Tesseract
# (pytesseract.tesseract_cmd, via TESSERACT_CMD) que esse módulo já faz
# na hora de ser importado - evita duplicar essa configuração aqui.
# OCR_DISPONIVEL é True se o pytesseract estiver instalado no
# computador (é opcional, ver extracao.py).
from extracao import OCR_DISPONIVEL

if OCR_DISPONIVEL:
    import pytesseract

MODOS_VALIDOS = ("principal", "anexo")


def pagina_e_inicio_de_documento(texto, modo="principal"):
    """
    Diz se o TEXTO (já extraído) de uma página bate com a "assinatura"
    de início de documento, de acordo com o modo escolhido (ver
    docstring do módulo pra entender a diferença entre "principal" e
    "anexo"). Não faz OCR nem nada - só olha o texto que já foi passado.
    """
    if modo not in MODOS_VALIDOS:
        raise ValueError(f"modo inválido: {modo!r} (use 'principal' ou 'anexo')")

    if modo == "principal":
        if re.search(r"EMPENHO\s*PARCELA", texto, re.IGNORECASE):
            return True
        if re.search(r"NOTA\s*DE\s*ORDEM\s*DE\s*PAGAMENTO", texto, re.IGNORECASE):
            return True
        return False

    # modo == "anexo"
    if re.search(PADRAO_TITULO_ANULACAO, texto, re.IGNORECASE):
        return True
    if re.search(PADRAO_TITULO_COMPLEMENTACAO, texto, re.IGNORECASE):
        return True
    if re.search(
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(?:Estimativo|Global)",
        texto,
        re.IGNORECASE,
    ):
        return True
    return False


def _ocr_cabecalho_pagina(pagina, fracao_altura=0.20):
    """
    Fallback usado quando o texto embutido da página não tem NENHUMA
    assinatura de início de documento - às vezes o PDF perde
    completamente o texto de uma caixa/tabela específica (visto na
    prática: a caixa "EMPENHO PARCELA: NNN -N /AAAA" no canto superior
    direito, presente e legível na página, mas ausente do texto que o
    pdfplumber consegue extrair - diferente de "corrompido pelo OCR da
    impressora", aqui o texto simplesmente não veio).

    Recorta os 20% superiores da página (onde esse cabeçalho sempre
    aparece, tanto em documentos "principal" quanto "anexo") e roda OCR
    ali, tratando a região como um bloco de texto uniforme (--psm 6) -
    esse modo se mostrou muito mais confiável que o automático (--psm 3)
    pra esse tipo de cabeçalho em caixa/tabela.

    Retorna o texto reconhecido pelo OCR, ou None se o OCR não estiver
    disponível ou der erro.
    """
    if not OCR_DISPONIVEL:
        return None
    try:
        caixa = (0, 0, pagina.width, pagina.height * fracao_altura)
        recorte = pagina.crop(caixa)
        imagem = recorte.to_image(resolution=200).original
        return pytesseract.image_to_string(imagem, config="--psm 6")
    except Exception:
        return None


def _pagina_e_inicio_com_fallback_ocr(pagina, modo):
    """
    Mesma checagem de pagina_e_inicio_de_documento, mas com um passo a
    mais: se o texto embutido da página não reconhecer nada, tenta de
    novo via OCR do cabeçalho (ver _ocr_cabecalho_pagina) antes de
    desistir. Só entra em ação nesse caso - se o texto embutido já
    resolveu, nem tenta OCR (mais rápido, já que a maioria das páginas
    de um lote são continuação/anexo mesmo, sem cabeçalho nenhum pra
    achar).
    """
    texto = pagina.extract_text() or ""
    if pagina_e_inicio_de_documento(texto, modo=modo):
        return True

    texto_ocr = _ocr_cabecalho_pagina(pagina)
    if texto_ocr is None:
        return False
    return pagina_e_inicio_de_documento(texto_ocr, modo=modo)


def agrupar_paginas_por_documento(caminho_pdf_lote, modo="principal"):
    """
    Lê o PDF de lote página por página e agrupa em documentos, usando
    _pagina_e_inicio_com_fallback_ocr (texto embutido primeiro, OCR do
    cabeçalho como fallback) pra decidir onde corta.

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
            eh_inicio = _pagina_e_inicio_com_fallback_ocr(pagina, modo)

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
    usar - ver a docstring do módulo pra entender a diferença. Escolha
    errada de modo é o jeito mais comum de sair tudo errado aqui, então
    sempre confira com o usuário qual tipo de lote está sendo separado
    antes de chamar essa função.

    A NUMERAÇÃO (a "minuta", DOC_XXXX) de cada documento gerado é
    decidida pelo PRÓPRIO PROGRAMA - não depende mais do nome que o
    scanner deu ao PDF de lote original. O número inicial vem de
    obter_proxima_minuta() (contador_minuta.py), que continua de onde
    parou da última vez nessa pasta, mesmo que os documentos anteriores
    já tenham sido renomeados e perdido o DOC_XXXX visível (caso dos
    tipos EE/EG/AE/EC). Isso permite comparar direto com a minuta
    física: se ela registra "página 2: 5 documentos, começando no
    DOC_0005", o programa vai gerar DOC_0005...DOC_0009 sozinho, e você
    só confere se bateu.

    Os nomes de saída (DOC_XXXX.pdf) são de propósito pra NÃO baterem
    com PADRAO_ARQUIVO_JA_PROCESSADO (config.py). Assim, se essa pasta
    de saída for a mesma pasta monitorada pelo modo automático
    (monitoramento.py), cada PDF gerado aqui é reconhecido como "ainda
    não processado" e entra normalmente na fila de renomeação, sem
    precisar de nenhuma mudança na lógica de monitoramento.

    O parâmetro "remover_original" controla um detalhe de segurança:
    se o chamador for apagar o PDF de lote original logo em seguida
    (como faz monitoramento.py no modo automático), passe
    remover_original=True: o programa escreve tudo em arquivos
    temporários primeiro, SÓ DEPOIS apaga o lote original - assim nunca
    existe risco de tentar sobrescrever um arquivo que ainda está sendo
    lido. Se False (padrão - usado pelo botão manual da interface, que
    mantém o lote original), o lote simplesmente continua existindo do
    lado dos documentos separados.

    Se por acaso o número de minuta escolhido já existir na pasta como
    outro arquivo (ex: minuta usada por um documento avulso antigo), o
    programa pula pro próximo número livre - nunca sobrescreve nada.

    Retorna a lista de caminhos dos PDFs individuais gerados, na ordem
    em que os documentos apareceram no lote original.
    """
    grupos = agrupar_paginas_por_documento(caminho_pdf_lote, modo=modo)
    os.makedirs(pasta_saida, exist_ok=True)

    # Escreve tudo em arquivos temporários enquanto o PDF original ainda
    # está aberto pra leitura - assim nunca corremos o risco de
    # sobrescrever o arquivo que estamos lendo.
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

    # A partir daqui o arquivo de lote original já foi todo lido e
    # fechado (saímos do "with" de cima) - seguro removê-lo agora, se
    # for o caso.
    if remover_original:
        try:
            os.remove(caminho_pdf_lote)
        except OSError:
            pass

    primeiro_numero, digitos = obter_proxima_minuta(pasta_saida)

    caminhos_gerados = []
    for indice, caminho_tmp in enumerate(temporarios):
        numero = primeiro_numero + indice
        nome_saida = f"DOC_{numero:0{digitos}d}.pdf"
        caminho_saida = os.path.join(pasta_saida, nome_saida)

        # Só deveria colidir num caso raro (minuta já usada por um
        # documento avulso antigo que não passou por esse contador) -
        # nesse caso, pula pro próximo número livre em vez de
        # sobrescrever, e o contador registra o número REAL usado, não
        # o originalmente planejado.
        while os.path.exists(caminho_saida):
            numero += 1
            nome_saida = f"DOC_{numero:0{digitos}d}.pdf"
            caminho_saida = os.path.join(pasta_saida, nome_saida)

        os.replace(caminho_tmp, caminho_saida)
        caminhos_gerados.append(caminho_saida)

    ultimo_numero_usado = int(os.path.splitext(os.path.basename(caminhos_gerados[-1]))[0].split("_")[1])
    registrar_minutas_usadas(
        pasta_saida,
        primeiro_numero,
        quantidade=(ultimo_numero_usado - primeiro_numero + 1),
        digitos=digitos,
    )

    return caminhos_gerados