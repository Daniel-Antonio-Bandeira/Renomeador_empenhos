"""
Monitoramento de pasta - Renomeador de Empenhos
--------------------------------------------------------------
Fica de olho na pasta escolhida (modo automático). Quando aparece um PDF
novo que ainda não bate com um nome já processado pelo programa, espera
o arquivo terminar de ser escrito e coloca o caminho na fila.
"""

import os
import threading
import time

from watchdog.events import FileSystemEventHandler

from config import PADRAO_ARQUIVO_JA_PROCESSADO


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


class VigiaDePasta(FileSystemEventHandler):
    """
    Fica de olho na pasta escolhida. Quando aparece um PDF novo que ainda
    NÃO bate com um nome já processado pelo programa (não importa o nome
    que o scanner deu - DOC_0001, data/hora, aleatório, etc.), ele espera
    o arquivo terminar de ser escrito e coloca o caminho na fila.
    Cada arquivo é tratado de forma independente - nada de variável
    global compartilhada entre eventos.
    """

    def __init__(self, fila_saida):
        super().__init__()
        self.fila_saida = fila_saida

    def on_created(self, event):
        if event.is_directory:
            return
        nome_arquivo = os.path.basename(event.src_path)
        if not nome_arquivo.lower().endswith(".pdf"):
            return
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome_arquivo):
            return  # já é um nome que o programa mesmo gerou, ignora

        # Roda a espera de estabilidade numa thread separada, pra não
        # travar o watchdog, e só bota na fila quando o arquivo estiver
        # pronto de verdade.
        def esperar_e_enfileirar(caminho):
            if arquivo_esta_estavel(caminho):
                self.fila_saida.put(caminho)

        threading.Thread(
            target=esperar_e_enfileirar, args=(event.src_path,), daemon=True
        ).start()
