"""
Configuração de extração - Renomeador de Empenhos
-------------------------------------------------------------
Fonte central de padrões regex, rótulos de tela e constantes usadas
pelos outros módulos (extracao.py, nomeacao.py, pastas_fisicas.py).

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
Só depois de descartar Anulação e Complementação é que o programa olha
o campo "Tipo:" pra decidir entre Estimativo (EE) e Global (EG).

IMPORTANTE - PARTE QUE PRECISA SER AJUSTADA COM O DOCUMENTO REAL:
Os "padrões de busca" (regex) abaixo foram ajustados com documentos reais
da prefeitura, mas cada novo tipo de documento ou variação de scan pode
precisar de ajuste fino. Em especial, os padrões de título de ANULAÇÃO e
COMPLEMENTAÇÃO foram escritos a partir da descrição do formato - confira
com um PDF real assim que possível e ajuste PADRAO_TITULO_ANULACAO /
PADRAO_TITULO_COMPLEMENTACAO se o texto extraído vier diferente.
"""

import os
import re
from datetime import datetime

# Carrega variáveis de um arquivo .env na pasta do projeto, se existir (ver
# .env.example) - assim TESSERACT_CMD, DATA_INICIO_SISTEMA e
# DATA_FIM_SISTEMA (mais abaixo) podem ser configurados editando um
# arquivo .env, sem precisar mexer em variável de ambiente do sistema.
# python-dotenv é OPCIONAL: se não estiver instalado, ou se não existir
# nenhum arquivo .env, o programa continua funcionando normalmente com os
# valores padrão hardcoded abaixo - só não lê o .env.
try:
    from dotenv import load_dotenv 

    load_dotenv()
except ImportError:
    pass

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
        r"EMPENHO\s*PARCELA\s*[:,]\s*(\d+)\s*-\s*\d+",   # validado - agora tem prioridade quando bate
        r"do\s*Empenho[\s\S]{0,80}?(\d{6,7})/\d{4}",     # fallback - só "ganha" quando o de cima não bate
    ],
    "parcela": [
        r"EMPENHO\s*PARCELA\s*[:,]\s*\d+\s*-\s*(\d+)",
    ],
    # IMPORTANTE: NÃO usar "Exercício de" como padrão de ano aqui.
    # Em documentos "resto a pagar" (empenho feito num ano, pago só no
    # ano seguinte), o campo "Exercício de" reflete o ano do
    # PAGAMENTO, não o ano real do empenho/ficha/parcela - usar esse
    # campo faria o programa nomear o arquivo com o ano errado nesses
    # casos. Os padrões abaixo pegam o ano direto do número do
    # empenho/ficha/parcela, que é sempre confiável independente de
    # ser "resto a pagar" ou não.
    "ano": [
        r"EMPENHO\s*PARCELA\s*[:,]\s*\d+\s*-\s*\d+\s*/\s*(\d{4})",
        r"da\s*Ficha[\s\S]*?\d{6,7}/(\d{4})",
        r"do\s*Empenho[\s\S]*?\d{6,7}/(\d{4})",
    ],
}

# Documentos "Extra Orçamentário" (Nota de Ordem de Pagamento) têm uma
# estrutura bem mais simples: só o número da nota e o ano importam.
#
# IMPORTANTE: pelo mesmo motivo do tipo "empenho" acima, NÃO usar
# "Exercício" como padrão de ano aqui - só o ano embutido no próprio
# número da nota é confiável em casos de "resto a pagar".
PADROES_EXTRA_ORCAMENTARIO = {
    "numero": [
        r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO\s*N[ºo°]*\s*(\d{4,7})/\d{4}",
    ],
    "ano": [
        r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO\s*N[ºo°']*\s*\d{4,7}/(\d{4})",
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
#
# IMPORTANTE: esse padrão só exige a BARRA depois do número, sem exigir
# que o ano depois dela tenha exatamente 4 dígitos certinhos. Isso é
# proposital: em PDFs escaneados com OCR malfeito da impressora, o ANO é
# a parte que mais costuma vir corrompida (ex: "202f" em vez de "2025",
# ou "202:" com um caractere estranho no lugar do último dígito) - mas
# como o ano nem é usado no nome final do arquivo (só o número importa),
# não faz sentido exigir que ele esteja perfeito pra considerar a busca
# um sucesso. O "N" depois de "EMPENHO" também aceita aspas duplas (")
# além de apóstrofo/acento/grau, porque o símbolo "º" às vezes é lido
# como qualquer um desses pela camada de OCR da impressora.
_PADRAO_NUMERO_EMPENHO = r'EMPENHO\s*N[\'´o°"]*\s*([\doO]{4,7})/'

# Empenho Estimativo (EE) ou Global (EG) - identificados pelo campo
# "Tipo:". Só chega aqui depois que o programa já checou (e descartou)
# que NÃO é uma Anulação nem Complementação (ver detectar_tipo_documento
# em extracao.py).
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
    "ficha": [
        r"Ficha\s*[:,]?\s*(\d+)",
        r"Ficha\s+(\d+)",
    ],
    "empenho": [
        r"Empenho\s*[:,]?\s*(\d+)",
        r"Empenho\s+(\d+)",
        r"Empenho\s*:\s*(\d[\d\s]{3,8}\d)\s*/\s*\d{4}",
    ],
    "tipo_original": [
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(Estimativo|Global|Ordin[aá]rio)",
    ],
}

ROTULOS_ANULACAO_EMPENHO = {
    "numero": "Número da própria AE",
    "ficha": "Ficha",
    "empenho": "Empenho anulado",
    "tipo_original": "Tipo do empenho original (informativo)",
}

# Complementação de Empenho (EC) - mesma lógica da Anulação: o código EC
# vem do TÍTULO do documento, não do campo "Tipo:".
PADROES_COMPLEMENTACAO_EMPENHO = {
    "numero": [_PADRAO_NUMERO_EMPENHO],
    "ficha": [
        r"Ficha\s*[:,]?\s*(\d+)",
        r"Ficha\s+(\d+)",
    ],
    "empenho": [
        r"Empenho\s*[:,]?\s*(\d+)",
        r"Empenho\s+(\d+)",
    ],
    "tipo_original": [
        r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(Estimativo|Global|Ordin[aá]rio)",
    ],
}

ROTULOS_COMPLEMENTACAO_EMPENHO = {
    "numero": "Número do Empenho complementado",
    "ficha": "Ficha",
    "empenho": "Empenho",
    "tipo_original": "Tipo do empenho original (informativo)",
}

# Mapeia o texto do campo "Tipo" pro código de 2 letras usado no nome
# final do arquivo - usado SOMENTE pelo tipo "empenho_tipo" (EE/EG).
CODIGO_POR_TIPO_TEXTO = {
    "estimativo": "EE",
    "global": "EG",
}

# Código fixo de 2 letras para os tipos cujo código NÃO depende do campo
# "Tipo:", e sim do título do documento (ver detectar_tipo_documento em
# extracao.py).
CODIGO_FIXO_POR_TIPO_DOCUMENTO = {
    "anulacao_empenho": "AE",
    "complementacao_empenho": "EC",
}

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

# Campos cujo valor deve ter os zeros à esquerda removidos
# (ex: "0000237" -> "237"), porque é assim que aparece no nome do arquivo.
CAMPOS_SEM_ZERO_ESQUERDA = {"ficha", "empenho", "numero"}

# Prefixo que a impressora gera (ex: DOC_0072) - usado para manter o
# início do nome do arquivo igual ao original.
PADRAO_PREFIXO = r"^(DOC_\d+)"

# Nomes finais que o PRÓPRIO programa gera (depois de processar). Em vez
# de tentar adivinhar todo formato que um scanner pode usar pra nomear um
# arquivo novo (DOC_0001, data/hora, aleatório, etc.), o programa faz o
# caminho inverso: reconhece o que ELE MESMO já produziu, e trata tudo o
# mais como "ainda não processado". Isso funciona não importa como o
# scanner nomeia o arquivo original.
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

# Tipos de documento cujo campo "numero" vem do padrão "EMPENHO Nº .../...."
# (título da NOTA DE EMPENHO/ANULAÇÃO/COMPLEMENTAÇÃO) - são os que se
# beneficiam do fallback de OCR em extracao.py, porque são justamente os
# PDFs escaneados em lote (mais sujeitos a essa camada de OCR malfeita da
# impressora).
TIPOS_COM_FALLBACK_OCR_NUMERO = {"empenho_tipo", "anulacao_empenho", "complementacao_empenho", "extra_orcamentario"}

# Data de início e fim do sistema (marco temporal, usado em relatórios).
# Configuráveis via .env (formato AAAA-MM-DD) - ver .env.example. Se a
# variável não estiver definida, ou vier num formato inválido, cai no
# valor padrão hardcoded abaixo.
def _data_de_env(nome_variavel, padrao):
    valor = os.environ.get(nome_variavel)
    if not valor:
        return padrao
    try:
        return datetime.strptime(valor.strip(), "%Y-%m-%d")
    except ValueError:
        return padrao


DATA_INICIO_SISTEMA = _data_de_env("DATA_INICIO_SISTEMA", datetime(2025, 7, 3))
DATA_FIM_SISTEMA = _data_de_env("DATA_FIM_SISTEMA", datetime(2025, 12, 31))