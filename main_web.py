"""
Renomeador de Empenhos - versão com tela no navegador
--------------------------------------------------------------
Ponto de entrada da versão web. Sobe o servidor local e abre o navegador.
O motor (extracao, separador_lote, nomeacao, monitoramento) é o mesmo da
versão tkinter (main.py), que continua funcionando normalmente.

Rode este arquivo para abrir o programa:
    python main_web.py
"""

import logging
import os
import socket
import sys
import threading
import webbrowser


def _pasta_dados():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _configurar_log():
    """Grava o log em renomeador.log ao lado do .exe (ou deste arquivo)."""
    try:
        logging.basicConfig(
            filename=os.path.join(_pasta_dados(), "renomeador.log"),
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            encoding="utf-8",
        )
    except OSError:
        pass  # sem permissão de escrita: segue sem log, sem travar
    # O servidor registraria uma linha a cada consulta da tela (a cada 1,5 s)
    # e o log ficaria gigante e ilegível.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def _porta_em_uso(porta):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", porta)) == 0


if __name__ == "__main__":
    _configurar_log()

    from web.servidor import PORTA, criar_app

    url = f"http://127.0.0.1:{PORTA}"

    if _porta_em_uso(PORTA):
        # O programa já está aberto: só leva o usuário até ele, em vez de
        # abrir um segundo monitoramento da mesma pasta.
        webbrowser.open(url)
        sys.exit(0)

    threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    app = criar_app()
    # 127.0.0.1 = só este computador. threaded=True: a tela e o PDF podem ser
    # pedidos ao mesmo tempo. Sem reloader/debug (não use isso no .exe).
    app.run(host="127.0.0.1", port=PORTA, threaded=True, debug=False, use_reloader=False)
