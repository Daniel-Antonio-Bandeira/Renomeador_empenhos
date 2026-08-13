"""
Contador de minuta - Renomeador de Empenhos
--------------------------------------------------------------
Mantém a sequência de "minuta" (o número DOC_XXXX) usada pelo separador
de lote (separador_lote.py), continuando de onde parou da última vez -
mesmo depois que os documentos finais forem renomeados.

POR QUE NÃO DÁ PRA SÓ "OLHAR O ÚLTIMO ARQUIVO DA PASTA":
Depois que um documento é renomeado pro nome final (nomeacao.py), só os
tipos "empenho" e "extra_orcamentario" preservam o DOC_XXXX no nome -
os tipos EE/EG/AE/EC (Empenho Estimativo/Global, Anulação,
Complementação) NÃO preservam (viram EE_93.pdf, AE_29.pdf, etc, sem
nenhum "DOC_" no nome). Ou seja, com o tempo, a pasta pode não ter mais
NENHUM arquivo com DOC_XXXX visível, mesmo tendo minutas usadas -
"olhar o último arquivo" voltaria a contar errado (do zero, ou de um
número desatualizado) e colidiria com minutas já usadas antes.

Por isso, esse contador guarda o último número usado num arquivo de
controle próprio (".minuta_contador.json", não é um documento, só um
marcador interno) na pasta monitorada - ele sobrevive independente de
quantos documentos já foram renomeados e perderam o DOC_XXXX visível.

PRIMEIRA VEZ NUMA PASTA (sem contador salvo ainda): tenta inicializar
buscando o maior DOC_XXXX ainda visível na pasta (arquivos que ainda
não foram renomeados) - e se não achar nenhum, começa do 1. Depois
dessa primeira vez, sempre usa o valor salvo, nunca mais volta a
escanear a pasta.
"""

import json
import os
import re

NOME_ARQUIVO_CONTADOR = ".minuta_contador.json"

_PADRAO_DOC_VISIVEL = re.compile(r"^DOC_(\d+)", re.IGNORECASE)


def _caminho_contador(pasta):
    return os.path.join(pasta, NOME_ARQUIVO_CONTADOR)


def _maior_doc_visivel_na_pasta(pasta):
    """
    Varre a pasta procurando o maior número DOC_XXXX ainda visível no
    início de algum nome de arquivo - usado só na primeira vez, pra
    "adivinhar" um ponto de partida razoável antes de existir o
    contador salvo. Retorna None se não achar nenhum.
    """
    maior = None
    for nome in os.listdir(pasta):
        m = _PADRAO_DOC_VISIVEL.match(nome)
        if m:
            numero = int(m.group(1))
            if maior is None or numero > maior:
                maior = numero
    return maior


def obter_proxima_minuta(pasta, digitos_padrao=4):
    """
    Retorna (proximo_numero, digitos) - o próximo número de minuta a
    usar nessa pasta, e a quantidade de dígitos (zero à esquerda) a
    manter, baseada no que já foi usado antes (ex: se sempre foi
    DOC_0099, mantém 4 dígitos; se um dia passar de DOC_9999, os
    dígitos aumentam sozinhos pra caber o número, sem truncar nada).
    """
    caminho = _caminho_contador(pasta)
    if os.path.exists(caminho):
        with open(caminho, "r", encoding="utf-8") as f:
            dados = json.load(f)
        return dados["ultimo"] + 1, dados.get("digitos", digitos_padrao)

    maior_encontrado = _maior_doc_visivel_na_pasta(pasta)
    if maior_encontrado is None:
        return 1, digitos_padrao
    return maior_encontrado + 1, digitos_padrao


def registrar_minutas_usadas(pasta, primeiro_numero, quantidade, digitos):
    """
    Registra que as minutas de primeiro_numero até
    (primeiro_numero + quantidade - 1) acabaram de ser usadas - salva o
    último número no contador, pra próxima separação continuar dali,
    mesmo que esses documentos já tenham sido renomeados até lá.
    """
    ultimo = primeiro_numero + quantidade - 1
    caminho = _caminho_contador(pasta)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump({"ultimo": ultimo, "digitos": digitos}, f)
