"""
Anexação de AE - Renomeador de Empenhos
--------------------------------------------------------------
Processa em lote as Anulações de Empenho (AE) de uma pasta,
localizando o DOC_XXXX correspondente (por ficha+empenho) numa
segunda pasta, e mesclando a AE ao final desse DOC - sempre
gerando o resultado numa TERCEIRA pasta (saída), nunca sobrescrevendo
nem a AE nem o DOC originais.
"""

import os
import re
from pypdf import PdfWriter

from .extracao import extrair_dados
from utils.arquivo import renomear_com_retry


def _montar_padrao_busca(ficha, empenho):
    return re.compile(
        rf"^DOC_\d+_{re.escape(ficha)}_{re.escape(empenho)}_\(\d+\)_\d{{4}}\.pdf$",
        re.IGNORECASE,
    )


def _buscar_documento_correspondente(pasta_docs, ficha, empenho):
    padrao = _montar_padrao_busca(ficha, empenho)
    return [
        os.path.join(pasta_docs, nome)
        for nome in os.listdir(pasta_docs)
        if padrao.match(nome)
    ]

def _marcar_ae_como_feita(caminho_ae, sufixo="_FEITO"):
    """
    Renomeia a AE original (na pasta de AEs) pra sinalizar que já foi
    anexada com sucesso, sem apagar nada. Ex: AE_52.pdf -> AE_52_FEITO.pdf.
    Se por algum motivo já existir um arquivo com esse nome, adiciona um
    contador (_FEITO_v2, etc) em vez de sobrescrever.
    """
    base, ext = os.path.splitext(caminho_ae)
    novo_caminho = f"{base}{sufixo}{ext}"

    contador = 2
    while os.path.exists(novo_caminho):
        novo_caminho = f"{base}{sufixo}_v{contador}{ext}"
        contador += 1

    if not renomear_com_retry(caminho_ae, novo_caminho):
        # Não interrompe o fluxo por causa disso - o merge já foi feito
        # com sucesso, só a marcação que falhou (arquivo travado, etc).
        return caminho_ae

    return novo_caminho


def _mesclar_ae_ao_final(caminho_documento, caminho_ae, pasta_saida):
    writer = PdfWriter()
    writer.append(caminho_documento)
    writer.append(caminho_ae)

    nome_saida = os.path.basename(caminho_documento)
    caminho_saida = os.path.join(pasta_saida, nome_saida)

    # Evita colisão se já existir um arquivo com esse nome na pasta de saída
    base, ext = os.path.splitext(nome_saida)
    contador = 1
    while os.path.exists(caminho_saida):
        caminho_saida = os.path.join(pasta_saida, f"{base}_v{contador}{ext}")
        contador += 1

    with open(caminho_saida, "wb") as f:
        writer.write(f)
    return caminho_saida


def processar_uma_ae(caminho_ae, pasta_docs, pasta_saida):
    """
    Processa uma única AE. Retorna um dict com o resultado - nunca
    levanta exceção por erro esperado (ficha/empenho ausente, sem
    match, match duplicado); exceções de leitura de PDF corrompido
    ainda sobem normalmente, pra não mascarar um erro real.

    Quando o merge dá certo, a AE ORIGINAL é renomeada (não apagada)
    com o sufixo "_FEITO", pra marcar visualmente que já foi anexada
    e evitar reprocessamento numa rodada futura.
    """
    os.makedirs(pasta_saida, exist_ok=True)

    nome_ae = os.path.basename(caminho_ae)
    tipo, dados, divergencias, texto = extrair_dados(caminho_ae)

    if tipo != "anulacao_empenho":
        return {"arquivo": nome_ae, "status": "erro", "motivo": f"tipo detectado não é AE (veio '{tipo}')"}

    ficha, empenho = dados.get("ficha"), dados.get("empenho")
    if empenho:
        empenho = re.sub(r"\D", "", empenho)  # Remove espaços e não-dígitos do empenho (ex: "9 1 7" -> "917")
    if not ficha or not empenho:
        return {"arquivo": nome_ae, "status": "revisao_manual", "motivo": "ficha/empenho não encontrados no texto da AE"}

    encontrados = _buscar_documento_correspondente(pasta_docs, ficha, empenho)

    if len(encontrados) == 0:
        return {"arquivo": nome_ae, "status": "revisao_manual", "motivo": f"nenhum DOC encontrado (ficha {ficha}, empenho {empenho})"}
    if len(encontrados) > 1:
        return {"arquivo": nome_ae, "status": "revisao_manual", "motivo": "mais de um DOC candidato", "candidatos": encontrados}

    caminho_gerado = _mesclar_ae_ao_final(encontrados[0], caminho_ae, pasta_saida)

    # Marca a AE original como já processada, renomeando com sufixo
    # "_FEITO" - não apaga nada, só sinaliza visualmente.
    caminho_ae_marcado = _marcar_ae_como_feita(caminho_ae)

    return {
        "arquivo": nome_ae,
        "status": "ok",
        "arquivo_gerado": caminho_gerado,
        "ae_marcada_como": os.path.basename(caminho_ae_marcado),
        "ficha": ficha,
        "empenho": empenho,
    }

def processar_lote_ae(pasta_ae, pasta_docs, pasta_saida):
    """
    Processa todas as AEs (AE_*.pdf) de pasta_ae contra pasta_docs,
    salvando os resultados em pasta_saida. Retorna a lista de
    resultados (um dict por AE, ver processar_uma_ae), na ordem em
    que os arquivos foram encontrados na pasta.
    """
    os.makedirs(pasta_saida, exist_ok=True)

    arquivos_ae = sorted(
        nome for nome in os.listdir(pasta_ae)
        if re.match(r"^AE_?\d+\.pdf$", nome, re.IGNORECASE)
    )

    resultados = []
    for nome in arquivos_ae:
        caminho_ae = os.path.join(pasta_ae, nome)
        try:
            resultado = processar_uma_ae(caminho_ae, pasta_docs, pasta_saida)
        except Exception as e:
            resultado = {"arquivo": nome, "status": "erro", "motivo": str(e)}
        resultados.append(resultado)

    return resultados