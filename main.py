"""
Renomeador de Empenhos - Prefeitura de Monte Santo de Minas
--------------------------------------------------------------
Ponto de entrada do programa. Toda a lógica está separada em módulos:

- config.py           -> padrões regex, TIPOS_DOCUMENTO, rótulos, constantes
- extracao.py          -> detecção de tipo e extração de campos (com
                          fallbacks de OCR/posição pra scans corrompidos)
- nomeacao.py           -> montagem do nome final do arquivo
- pastas_fisicas.py     -> calculadora de divisão de pastas físicas
- monitoramento.py      -> vigia de pasta (modo automático)
- interface.py          -> classe App, a GUI (tkinter) - única camada
                          que depende de interface gráfica

Rode este arquivo para abrir o programa.
"""

import logging
import os
import sys
import tkinter as tk

from desktop.interface import App


def _configurar_log():
    """
    Grava o log num arquivo (renomeador.log) ao lado do executável (ou do
    main.py, rodando em Python). Sem isso, no .exe sem console, todo erro
    e todo aviso some sem deixar rastro.
    """
    if getattr(sys, "frozen", False):
        pasta = os.path.dirname(sys.executable)
    else:
        pasta = os.path.dirname(os.path.abspath(__file__))
    try:
        logging.basicConfig(
            filename=os.path.join(pasta, "renomeador.log"),
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            encoding="utf-8",
        )
    except OSError:
        pass  # sem permissão de escrita: segue sem log, não trava o programa


if __name__ == "__main__":
    _configurar_log()
    root = tk.Tk()
    app = App(root)
    root.mainloop()
