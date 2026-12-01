"""
Janela para escolher arquivo - Renomeador de Empenhos
--------------------------------------------------------------
O navegador não informa o caminho completo de um arquivo escolhido
(só o nome), e o programa precisa do caminho para gravar os PDFs novos
na mesma pasta. Como o servidor roda no próprio computador do usuário,
quem abre a janela "Abrir arquivo" do Windows é o Python (tkinter).
"""

import os
import threading

_trava = threading.Lock()
_ultima_pasta = None


def _pasta_inicial(sugestao):
    for candidato in (_ultima_pasta, sugestao):
        if candidato and os.path.isdir(candidato):
            return candidato
    return os.path.expanduser("~")


def _abrir_janela(pasta_sugerida, multiplos, titulo):
    """Abre a janela e devolve uma lista de caminhos (vazia se cancelar)."""
    global _ultima_pasta

    if not _trava.acquire(blocking=False):
        raise RuntimeError("Já existe uma janela de escolha de arquivo aberta. Termine ou feche aquela primeiro.")
    try:
        try:
            import tkinter
            from tkinter import filedialog
        except ImportError:
            raise RuntimeError("Não consegui abrir a janela de escolha de arquivo neste computador. Cole o caminho do PDF.")

        try:
            raiz = tkinter.Tk()
        except tkinter.TclError:
            raise RuntimeError("Não consegui abrir a janela de escolha de arquivo. Cole o caminho do PDF.")

        try:
            raiz.withdraw()
            raiz.attributes("-topmost", True)   # a janela aparece na frente do navegador
            opcoes = dict(
                parent=raiz,
                title=titulo,
                initialdir=_pasta_inicial(pasta_sugerida),
                filetypes=[("Arquivos PDF", "*.pdf"), ("Todos os arquivos", "*.*")],
            )
            if multiplos:
                bruto = filedialog.askopenfilenames(**opcoes)
                # Em alguns Windows o tkinter devolve um texto único em vez de lista.
                escolhidos = list(raiz.tk.splitlist(bruto)) if isinstance(bruto, str) else list(bruto or [])
            else:
                um = filedialog.askopenfilename(**opcoes)
                escolhidos = [um] if um else []
        finally:
            raiz.destroy()
    finally:
        _trava.release()

    caminhos = [os.path.normpath(c) for c in escolhidos if isinstance(c, str) and c]
    if caminhos:
        _ultima_pasta = os.path.dirname(caminhos[0])
    return caminhos


def escolher_pdf(pasta_sugerida=None):
    """Escolhe UM PDF. Devolve o caminho completo ou "" se cancelar."""
    caminhos = _abrir_janela(pasta_sugerida, False, "Escolha o PDF")
    return caminhos[0] if caminhos else ""


def escolher_pdfs(pasta_sugerida=None):
    """Escolhe VÁRIOS PDFs. Devolve a lista de caminhos ([] se cancelar)."""
    return _abrir_janela(pasta_sugerida, True, "Escolha os PDFs (Ctrl ou Shift para marcar vários)")