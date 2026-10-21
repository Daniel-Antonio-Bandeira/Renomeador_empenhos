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

import tkinter as tk

from interface import App

if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()

