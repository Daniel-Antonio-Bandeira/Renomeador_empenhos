"""
Calculadora de divisão de pastas físicas - Renomeador de Empenhos
--------------------------------------------------------------
Responde: "dado tudo que já foi escaneado numa pasta, onde eu corto pra
montar pastas físicas de ~200 folhas cada, sem dividir um documento no
meio?"

Regra de decisão quando um documento não cabe inteiro: comparar o total
SEM esse documento (pasta fica menor que o alvo) contra o total COM esse
documento (pasta fica maior que o alvo) - fecha a pasta na opção que
ficar mais perto do alvo. Em empate, fica com MENOS (fecha antes).

SOBRE A ORDEM DOS DOCUMENTOS (IMPORTANTE):
A ordem usada aqui NÃO é a data de criação do arquivo (parece razoável
à primeira vista, mas não é garantia de ordem real - o sistema de
arquivos não promete isso, e na prática já embaralhou documentos).

Também NÃO é sempre o número do empenho - depende do tipo de documento
(ver comentário completo em _PADROES_NUMERO_NO_NOME_ARQUIVO, logo
abaixo):
  - DOC_XXXX (empenho / extra orçamentário): ordena pela MINUTA de
    digitalização (o DOC_XXXX preservado no nome), já que esses
    documentos digitados em lote não seguem ordem crescente de ficha
    nem de empenho.
  - EE/EG/AE/EC: ordena pelo próprio número do empenho, que nesse
    caso É sempre crescente no lote.
Cada tipo é digitalizado em lote SEPARADO (nunca se misturam na mesma
pasta física), por isso não há conflito entre as duas lógicas.
"""

import os
import re

import pdfplumber


def contar_paginas_pdf(caminho_pdf):
    """Retorna o número de páginas de um PDF."""
    with pdfplumber.open(caminho_pdf) as pdf:
        return len(pdf.pages)


# Padrões pra extrair, de cada formato de saída que montar_novo_nome()
# (em nomeacao.py) pode gerar, o número que representa a ORDEM FÍSICA
# REAL do documento - não necessariamente o número do empenho.
#
# IMPORTANTE - são DUAS lógicas de ordenação diferentes, uma por tipo:
#   - DOC_XXXX (empenho / extra_orcamentario): a ordem física real é a
#     da MINUTA de digitalização (o prefixo DOC_XXXX), não a da ficha
#     nem a do empenho - por isso esses dois tipos preservam o DOC_XXXX
#     no nome final (ver montar_novo_nome em nomeacao.py), e é ELE que
#     essas regras capturam aqui, não o número do empenho que vem
#     depois no nome.
#   - EE/EG/AE/EC (empenho_tipo / anulacao_empenho / complementacao_empenho):
#     não têm prefixo DOC porque não precisam - a ordem física real
#     desses já é garantida pelo próprio número do empenho, que é
#     SEMPRE crescente nesse lote. Por isso essas regras capturam o
#     número do empenho mesmo.
#
# NUNCA "simplificar" isso pra usar só o número do empenho como ordem
# universal - já foi tentado e embaralhou os DOC_XXXX (ver histórico).
_PADROES_NUMERO_NO_NOME_ARQUIVO = [
    re.compile(r"^(?:EE|EG|AE|EC|EX)_?(\d+)\.pdf$", re.IGNORECASE),      # EE_93, AE_29... — ordem = nº do empenho (sempre crescente)
    re.compile(r"^DOC_(\d+)_\d+_\d+_\(\d+\)_\d{4}\.pdf$", re.IGNORECASE), # DOC_<minuta>_ficha_empenho_(parcela)_ano — ordem = MINUTA
    re.compile(r"^DOC_(\d+)_\d+_\d{4}\.pdf$", re.IGNORECASE),            # DOC_<minuta>_numero_ano (extra orç.) — ordem = MINUTA
]


def extrair_numero_de_ordenacao(nome_arquivo):
    """
    Tenta extrair o número que representa a ordem física real do arquivo
    (minuta pra DOC_XXXX, número do empenho pra EE/EG/AE/EC - ver
    comentário acima). Retorna um inteiro se conseguir, ou None se o
    nome não bater com nenhum formato conhecido - o que normalmente
    indica um arquivo que ainda não passou pelo renomeador.
    """
    for padrao in _PADROES_NUMERO_NO_NOME_ARQUIVO:
        m = padrao.match(nome_arquivo)
        if m:
            return int(m.group(1))
    return None


def listar_pdfs_em_ordem_real(pasta):
    """
    Lista os PDFs de uma pasta na ordem real dos documentos - pela MINUTA
    (DOC_XXXX) nos tipos que a preservam, ou pelo número do empenho nos
    tipos que não a preservam (ver comentário completo em
    _PADROES_NUMERO_NO_NOME_ARQUIVO) - nunca em ordem alfabética nem por
    data de criação.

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
    Lê os PDFs da pasta na ordem real dos documentos (ver
    listar_pdfs_em_ordem_real), conta as páginas de cada um, e agrupa em
    "pastas físicas" o mais próximo possível de alvo_paginas, sem nunca
    dividir um arquivo entre duas pastas.

    Retorna (grupos, erros, nao_reconhecidos):
    - grupos: lista de (lista_de_(nome_arquivo, paginas), soma_do_grupo)
    - erros: lista de (nome_arquivo, mensagem_erro) para PDFs que não
      puderam ser lidos (ex: corrompido, protegido por senha)
    - nao_reconhecidos: lista de nomes de arquivo cujo nome não tem um
      número reconhecível (provavelmente não renomeados ainda) - ficaram
      de FORA do cálculo, precisam ser posicionados manualmente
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
