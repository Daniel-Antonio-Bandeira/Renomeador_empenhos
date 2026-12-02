"""
orientacao.py
-------------
Detecta páginas escaneadas "de lado" (documento impresso em modo paisagem)
e gira cada uma para a posição normal de leitura.

Como funciona:
  1. Cada página é rasterizada em baixa resolução (rápido).
  2. O Tesseract OSD (detecção de orientação) diz quantos graus girar
     (0, 90, 180 ou 270) e com que confiança.
  3. Se a confiança for baixa (página em branco, pouco texto), NÃO gira:
     apenas registra no relatório para revisão manual.

DESEMPENHO (ajustes de dez/2026):
  - Cada chamada do Tesseract tem TIMEOUT_OSD: uma página problemática não
    trava mais o lote inteiro (antes, sem timeout, o programa ficava parado
    para sempre).
  - O OSD roda em paralelo (TRABALHADORES_OSD processos do Tesseract ao
    mesmo tempo). A rasterização continua sequencial (pdfplumber não é
    thread-safe no mesmo PDF).
  - O cache de cada página é liberado logo após rasterizar (evita consumo
    de memória crescente em lotes grandes).
  - Para desligar a detecção sem mexer no código, coloque no .env:
        ORIENTACAO_ATIVA=0

DUAS FORMAS DE USO:

  - detectar_angulos_lote(caminho_pdf)  <-- USADA PELO separador_lote.py
    Só ANALISA o PDF e devolve {indice_da_pagina: graus}. Não escreve
    nenhum arquivo. O separador aplica o giro ao montar cada documento
    (pagina.rotate), então o arquivo temporário é gravado UMA vez só,
    já correto, e nada mexe nele até o rename final.

  - corrigir_orientacao_pdf / corrigir_orientacao_no_lugar
    Versões que geram/substituem arquivo em disco. Mantidas para uso
    avulso (teste pela linha de comando), mas NÃO devem ser chamadas
    no meio do fluxo do separador: reescrever o temporário e trocá-lo
    com os.replace deixa o arquivo sujeito a trava do Windows
    (antivírus/indexador) e faz o rename final falhar.

Requisitos: pdfplumber, pypdf, pytesseract, Pillow e o arquivo
osd.traineddata dentro da pasta tessdata do Tesseract.
O caminho do tesseract.exe deve estar configurado antes (como já é feito
no config.py do projeto).
"""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pdfplumber
import pytesseract
from pypdf import PdfReader, PdfWriter

# Cada processo do Tesseract usa vários núcleos por conta própria (OpenMP).
# Como agora rodamos vários em paralelo, limita cada um a 1 thread para não
# disputar CPU entre si. setdefault: respeita se o usuário já definiu.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

# Garante que o pytesseract encontre o tesseract.exe mesmo que este módulo
# seja importado antes de quem configura o caminho (extracao.py/config.py).
# Só mexe se o caminho ainda for o padrão "tesseract" (não configurado).
if pytesseract.pytesseract.tesseract_cmd in ("tesseract", None, ""):
    _candidato = os.environ.get(
        "TESSERACT_CMD",
        r"C:\Users\Prefeitura\AppData\Local\Tesseract-OCR\tesseract.exe",
    )
    if os.path.exists(_candidato):
        pytesseract.pytesseract.tesseract_cmd = _candidato

# Confiança mínima do OSD para aceitar o giro. Abaixo disso, só reporta.
LIMIAR_CONFIANCA = 2.0
# Resolução usada só para detectar a orientação. NÃO baixar de 150: a 100 dpi
# o Tesseract responde "Too few characters" e desiste (testado).
RESOLUCAO_OSD = 200
# Tempo máximo (segundos) que o Tesseract pode gastar numa única página.
# Passou disso, a página é tratada como "sem certeza" e o lote segue.
TIMEOUT_OSD = 20
# Quantas páginas o Tesseract analisa ao mesmo tempo.
TRABALHADORES_OSD = max(1, min(4, os.cpu_count() or 2))


def _liberar_cache(pagina_plumber):
    """Libera o cache de objetos da página (chars, imagens...) do pdfplumber."""
    try:
        pagina_plumber.flush_cache()
    except Exception:
        pass


def _eh_paisagem(pagina_pypdf):
    """True se a página, considerando o /Rotate, é mais larga que alta."""
    caixa = pagina_pypdf.mediabox
    largura, altura = float(caixa.width), float(caixa.height)
    rotacao = (pagina_pypdf.get("/Rotate", 0) or 0) % 360
    if rotacao in (90, 270):
        largura, altura = altura, largura
    return largura > altura


def _angulo_de_correcao(imagem):
    """
    Pergunta ao Tesseract quantos graus (sentido horário) é preciso girar
    a imagem para o texto ficar em pé. Retorna 0/90/180/270,
    ou None se não houver certeza (inclui timeout).
    """
    try:
        osd = pytesseract.image_to_osd(
            imagem,
            output_type=pytesseract.Output.DICT,
            timeout=TIMEOUT_OSD,
        )
    except Exception:
        # Pouco texto, página em branco, osd.traineddata ausente, timeout etc.
        return None

    try:
        confianca = float(osd.get("orientation_conf", 0))
        angulo = int(osd.get("rotate", 0)) % 360
    except (TypeError, ValueError):
        return None

    if confianca < LIMIAR_CONFIANCA:
        return None
    return angulo


def detectar_angulos_lote(caminho_pdf):
    """
    Analisa todas as páginas do PDF (sem escrever NENHUM arquivo) e diz
    quais precisam girar.

    Retorna (angulos, relatorio), onde:
      - angulos: {indice_da_pagina (0-based): graus (90/180/270)}
        só com as páginas que precisam girar;
      - relatorio: {"giradas": [(pagina, graus), ...],
                    "sem_certeza": [pagina, ...],
                    "indeterminadas": [pagina, ...]}
        (números de página começando em 1; "sem_certeza" lista só as
        páginas geometricamente em paisagem que o OSD não conseguiu
        decidir; "indeterminadas" é qualquer página em que o OSD não
        decidiu - serve só para diagnóstico).
        Se algo falhar de forma geral, o relatório ganha "erro": True e
        os ângulos já detectados até ali são mantidos.
        Se ORIENTACAO_ATIVA=0, devolve ({}, relatorio) com "desativada": True.

    NUNCA levanta exceção: no pior caso devolve ({}, relatorio) e o
    separador segue sem girar nada.
    """
    angulos = {}
    relatorio = {"giradas": [], "sem_certeza": [], "indeterminadas": []}

    if os.environ.get("ORIENTACAO_ATIVA", "1").strip() == "0":
        relatorio["desativada"] = True
        return angulos, relatorio

    # Rasteriza em blocos pequenos: o bloco inteiro é analisado em paralelo
    # e as imagens são descartadas antes do próximo (memória sob controle).
    tamanho_bloco = TRABALHADORES_OSD * 2

    try:
        leitor = PdfReader(caminho_pdf)
        with pdfplumber.open(caminho_pdf) as pdf, \
                ThreadPoolExecutor(max_workers=TRABALHADORES_OSD) as pool:
            total = len(pdf.pages)

            for inicio in range(0, total, tamanho_bloco):
                fim = min(inicio + tamanho_bloco, total)

                # 1) rasteriza o bloco (sequencial) e dispara o OSD (paralelo)
                futuros = {}
                for indice in range(inicio, fim):
                    pagina_plumber = pdf.pages[indice]
                    try:
                        imagem = pagina_plumber.to_image(
                            resolution=RESOLUCAO_OSD
                        ).original
                    except Exception:
                        imagem = None
                    _liberar_cache(pagina_plumber)
                    if imagem is not None:
                        futuros[indice] = pool.submit(_angulo_de_correcao, imagem)

                # 2) coleta os resultados do bloco, na ordem das páginas
                for indice in range(inicio, fim):
                    numero = indice + 1
                    futuro = futuros.get(indice)
                    try:
                        angulo = futuro.result() if futuro is not None else None
                    except Exception:
                        angulo = None

                    if angulo is None:
                        relatorio["indeterminadas"].append(numero)
                        try:
                            if _eh_paisagem(leitor.pages[indice]):
                                relatorio["sem_certeza"].append(numero)
                        except Exception:
                            pass
                    elif angulo != 0:
                        angulos[indice] = angulo
                        relatorio["giradas"].append((numero, angulo))
    except Exception:
        relatorio["erro"] = True

    return angulos, relatorio


def corrigir_orientacao_pdf(caminho_pdf):
    """
    Analisa todas as páginas do PDF e gira as que estiverem de lado.

    Retorna (caminho_resultante, relatorio), onde:
      - caminho_resultante: PDF corrigido (cópia temporária) ou o original
        se nenhuma página precisou girar;
      - relatorio: {"giradas": [(pagina, graus), ...],
                    "sem_certeza": [pagina, ...]}
        (números de página começando em 1; "sem_certeza" lista só as
        páginas geometricamente em paisagem que o OSD não conseguiu decidir)

    Uso avulso (teste). O separador_lote.py usa detectar_angulos_lote.
    """
    # "indeterminadas": QUALQUER página em que o OSD não decidiu (inclui
    # páginas em retrato e em branco) - serve só para diagnóstico.
    relatorio = {"giradas": [], "sem_certeza": [], "indeterminadas": []}

    leitor = PdfReader(caminho_pdf)
    escritor = PdfWriter()

    with pdfplumber.open(caminho_pdf) as pdf:
        for indice, pagina_plumber in enumerate(pdf.pages):
            pagina = leitor.pages[indice]
            numero = indice + 1

            imagem = pagina_plumber.to_image(resolution=RESOLUCAO_OSD).original
            angulo = _angulo_de_correcao(imagem)
            _liberar_cache(pagina_plumber)

            if angulo is None:
                relatorio["indeterminadas"].append(numero)
                if _eh_paisagem(pagina):
                    relatorio["sem_certeza"].append(numero)
            elif angulo != 0:
                pagina.rotate(angulo)  # pypdf gira no sentido horário
                relatorio["giradas"].append((numero, angulo))

            escritor.add_page(pagina)

    if not relatorio["giradas"]:
        return caminho_pdf, relatorio

    pasta_temp = tempfile.mkdtemp(prefix="orient_")
    caminho_saida = os.path.join(pasta_temp, os.path.basename(caminho_pdf))
    with open(caminho_saida, "wb") as arquivo:
        escritor.write(arquivo)

    return caminho_saida, relatorio


def corrigir_orientacao_no_lugar(caminho_pdf):
    """
    Corrige o arquivo NO PRÓPRIO CAMINHO (grava uma cópia ao lado e troca
    com os.replace). Retorna o relatório. Nunca levanta exceção.

    ATENÇÃO: não usar no meio do fluxo do separador (ver docstring do
    módulo) - o separador usa detectar_angulos_lote.
    """
    try:
        corrigido, relatorio = corrigir_orientacao_pdf(caminho_pdf)
        if corrigido != caminho_pdf:
            caminho_novo = caminho_pdf + ".rot"
            with open(corrigido, "rb") as origem, open(caminho_novo, "wb") as destino:
                destino.write(origem.read())
            os.replace(caminho_novo, caminho_pdf)
            try:
                os.remove(corrigido)
                os.rmdir(os.path.dirname(corrigido))
            except OSError:
                pass
        return relatorio
    except Exception:
        return {"giradas": [], "sem_certeza": [], "erro": True}


if __name__ == "__main__":
    # Teste rápido (da raiz do projeto): python -m core.orientacao arquivo.pdf
    import sys

    if len(sys.argv) != 2:
        print("Uso: python -m core.orientacao arquivo.pdf")
        sys.exit(1)

    print("tesseract_cmd:", pytesseract.pytesseract.tesseract_cmd)
    resultado, rel = corrigir_orientacao_pdf(sys.argv[1])
    if resultado != sys.argv[1]:
        # Copia o corrigido para ao lado do original, para facilitar a conferência
        # (o original continua intacto).
        import shutil

        base, ext = os.path.splitext(sys.argv[1])
        destino = base + "_girado" + ext
        shutil.copyfile(resultado, destino)
        resultado = destino
    print("Arquivo resultante:", resultado)
    print("Páginas giradas:", rel["giradas"] or "nenhuma")
    print("Em paisagem sem certeza (revisar):", rel["sem_certeza"] or "nenhuma")
    print("Páginas em que o OSD não decidiu:", rel["indeterminadas"] or "nenhuma")