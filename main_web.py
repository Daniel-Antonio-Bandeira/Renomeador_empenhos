"""
Renomeador de Empenhos - versão com tela no navegador
--------------------------------------------------------------
Ponto de entrada da versão web. Sobe o servidor local e abre o navegador.
O motor (extracao, separador_lote, nomeacao, monitoramento) roda a partir
dos módulos organizados nas pastas core/, services/ e web/.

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
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def _porta_em_uso(porta):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", porta)) == 0


if __name__ == "__main__":
    _configurar_log()

    from web.state import PORTA
    from web.app import criar_app

    url = f"http://127.0.0.1:{PORTA}"

    if _porta_em_uso(PORTA):
        webbrowser.open(url)
        sys.exit(0)

    threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    app = criar_app()
    app.run(host="127.0.0.1", port=PORTA, threaded=True, debug=False, use_reloader=False)