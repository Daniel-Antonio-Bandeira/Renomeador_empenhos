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

MAS TAMBÉM PRECISA COBRIR O CASO CONTRÁRIO: documentos avulsos (que não
passam pelo separador de lote - ex: um empenho de 15+ páginas que não
cabe no ADF, escaneado e processado sozinho) NUNCA tocam nesse
contador, mas SE forem do tipo "empenho"/"extra_orcamentario", eles
preservam o DOC_XXXX no nome final pra sempre. Por isso, toda vez que
decide o próximo número, o programa compara DUAS fontes - o que está
salvo no contador E o maior DOC_XXXX ainda visível na pasta nesse
momento - e usa a MAIOR das duas. Isso garante que um avulso escaneado
"por fora" nunca seja esquecido, mesmo que o contador ainda não saiba
dele.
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
    início de algum nome de arquivo - roda TODA vez que uma próxima
    minuta é decidida (não só na primeira vez), justamente pra pegar
    documentos avulsos que não passaram pelo separador de lote, mas que
    preservam o DOC_XXXX no nome (tipos "empenho" e
    "extra_orcamentario"). Retorna None se não achar nenhum.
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

    Compara DUAS fontes e usa a MAIOR:
    1. O que está salvo no contador (".minuta_contador.json"), se
       existir.
    2. O maior DOC_XXXX ainda visível na pasta agora - pega o caso de
       um documento avulso escaneado por fora do separador de lote
       (ver docstring do módulo).
    """
    digitos = digitos_padrao
    proximo_pelo_contador = None

    caminho = _caminho_contador(pasta)
    if os.path.exists(caminho):
        with open(caminho, "r", encoding="utf-8") as f:
            dados = json.load(f)
        proximo_pelo_contador = dados["ultimo"] + 1
        digitos = dados.get("digitos", digitos_padrao)

    maior_visivel = _maior_doc_visivel_na_pasta(pasta)
    proximo_pela_pasta = (maior_visivel + 1) if maior_visivel is not None else None

    candidatos = [n for n in (proximo_pelo_contador, proximo_pela_pasta) if n is not None]
    if not candidatos:
        return 1, digitos

    return max(candidatos), digitos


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