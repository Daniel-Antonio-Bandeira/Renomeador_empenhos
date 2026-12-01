"""
Fábrica do App Web - Renomeador de Empenhos
--------------------------------------------------------------
Inicializa a aplicação Flask e registra as rotas.
"""

from flask import Flask
from web.routes import configurar_rotas


def criar_app():
    app = Flask(__name__, static_folder=None)
    configurar_rotas(app)
    return app