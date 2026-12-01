"""
Nomeação de arquivos - Renomeador de Empenhos
--------------------------------------------------------------
Monta o nome final do arquivo a partir do tipo de documento detectado e
dos valores extraídos/confirmados.
"""

import os
import re

from .config import CODIGO_FIXO_POR_TIPO_DOCUMENTO, CODIGO_POR_TIPO_TEXTO, PADRAO_PREFIXO
from .extracao import normalizar_tipo_texto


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
