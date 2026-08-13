"""
Monitoramento de pasta - Renomeador de Empenhos
--------------------------------------------------------------
Fica de olho na pasta escolhida (modo automático). Quando aparece um PDF
novo que ainda não bate com um nome já processado pelo programa, espera
o arquivo terminar de ser escrito, checa se é um PDF DE LOTE (vários
documentos escaneados de uma vez no ADF, dentro de um único PDF) e, se
for, separa em documentos individuais ANTES de colocar qualquer coisa
na fila - assim quem consome a fila (interface.py) nunca vê um PDF de
lote, só documentos já separados, um por vez, como sempre esperou.
"""

import os
import threading
import time

from watchdog.events import FileSystemEventHandler

from config import PADRAO_ARQUIVO_JA_PROCESSADO
from separador_lote import agrupar_paginas_por_documento, separar_pdf_em_documentos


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


def _separar_se_for_lote(caminho, modo="principal"):
    """
    Checa se o PDF que acabou de chegar tem mais de um documento dentro
    (foi escaneado em lote no ADF). Se tiver, separa em PDFs individuais
    NA MESMA pasta, apaga o arquivo de lote original, e retorna True -
    nesse caso NÃO bota nada na fila aqui: os PDFs individuais recém
    criados disparam novos eventos no watchdog (on_created ou on_moved,
    dependendo do sistema operacional - ver VigiaDePasta), e como o
    nome deles não bate com PADRAO_ARQUIVO_JA_PROCESSADO, cada um entra
    sozinho na fila daqui a pouco, exatamente como se tivessem sido
    escaneados um de cada vez.

    O parâmetro "modo" ("principal" ou "anexo") é repassado direto pra
    separar_pdf_em_documentos - ver a docstring dele/de separador_lote.py
    pra entender a diferença. É configurado uma vez, ao ligar o
    monitoramento (ver VigiaDePasta), não por arquivo.

    Se NÃO for um lote (documento único, ou não deu pra checar por
    algum erro de leitura), retorna False - quem chamou deve colocar o
    caminho original na fila normalmente, como já fazia antes.
    """
    try:
        grupos = agrupar_paginas_por_documento(caminho, modo=modo)
    except Exception:
        # Não deu pra nem checar - deixa seguir pro fluxo normal. Se o
        # PDF estiver corrompido de verdade, o erro real aparece do
        # mesmo jeito na hora de extrair os dados, onde já existe
        # tratamento pra isso.
        return False

    if len(grupos) <= 1:
        return False

    pasta = os.path.dirname(caminho)
    separar_pdf_em_documentos(caminho, pasta, modo=modo, remover_original=True)

    return True


class VigiaDePasta(FileSystemEventHandler):
    """
    Fica de olho na pasta escolhida. Quando aparece um PDF novo que ainda
    NÃO bate com um nome já processado pelo programa (não importa o nome
    que o scanner deu - DOC_0001, data/hora, aleatório, etc.), ele espera
    o arquivo terminar de ser escrito e coloca o caminho na fila.
    Cada arquivo é tratado de forma independente - nada de variável
    global compartilhada entre eventos.

    Escuta tanto "on_created" (arquivo novo escrito do zero - o caso do
    scanner) quanto "on_moved" (arquivo que apareceu por ter sido
    RENOMEADO/MOVIDO pra dentro da pasta monitorada). Isso é essencial
    pro separador de lote: ele escreve cada documento separado num nome
    temporário e depois renomeia pro nome final (DOC_XXXX.pdf) - e como
    a origem e o destino dessa renomeação estão dentro da MESMA pasta
    monitorada, o sistema operacional avisa isso como "moved", não como
    "created". Sem tratar "on_moved" aqui, os documentos gerados pelo
    separador de lote nunca entravam na fila automaticamente - ficavam
    "invisíveis" pro vigia, mesmo já estando na pasta.
    """

    def __init__(self, fila_saida, modo_lote="principal"):
        super().__init__()
        self.fila_saida = fila_saida
        self.modo_lote = modo_lote
        self._lotes_em_andamento = 0
        self._lock_lotes = threading.Lock()

    def on_created(self, event):
        if event.is_directory:
            return
        self._tratar_arquivo_novo(event.src_path)

    def on_moved(self, event):
        if event.is_directory:
            return
        self._tratar_arquivo_novo(event.dest_path)

    def _tratar_arquivo_novo(self, caminho_arquivo):
        nome_arquivo = os.path.basename(caminho_arquivo)
        if not nome_arquivo.lower().endswith(".pdf"):
            return
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome_arquivo):
            return

        with self._lock_lotes:
            if self._lotes_em_andamento > 0:
                return  # evento provavelmente é a própria separação renomeando arquivos, ignora

        # Roda a espera de estabilidade numa thread separada, pra não
        # travar o watchdog, e só bota na fila quando o arquivo estiver
        # pronto de verdade.
        def esperar_e_enfileirar(caminho):
            if not arquivo_esta_estavel(caminho):
                return

            with self._lock_lotes:
                self._lotes_em_andamento += 1
            try:
                if _separar_se_for_lote(caminho, modo=self.modo_lote):
                    return
            finally:
                with self._lock_lotes:
                    self._lotes_em_andamento -= 1

            self.fila_saida.put(caminho)

        threading.Thread(
            target=esperar_e_enfileirar, args=(caminho_arquivo,), daemon=True
        ).start()