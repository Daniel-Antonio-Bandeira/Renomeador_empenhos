"""
Rotas da API Web - Renomeador de Empenhos
--------------------------------------------------------------
Define os endpoints consumidos pelo frontend (estático).
"""

import os
import threading
from flask import abort, jsonify, request, send_file, send_from_directory

from core.config import TIPOS_DOCUMENTO
from core.extracao import extrair_dados
from core.nomeacao import montar_novo_nome, obter_prefixo
from web.rotas_ferramentas import registrar_rotas_ferramentas
from web.state import (
    CAMPOS_INFORMATIVOS,
    MODOS,
    NOMES_TIPO,
    HOSTS_PERMITIDOS,
    painel,
    _nome_final_valido,
    _renomear,
    _evitar_renomear_de_novo,
)


def _pasta_estatica():
    import sys
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        return os.path.join(base, "web", "static")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def configurar_rotas(app):
    @app.before_request
    def _proteger():
        host = (request.host or "").split(":")[0]
        if host not in HOSTS_PERMITIDOS:
            abort(403)
        if request.method == "POST" and not request.is_json:
            abort(415)

    @app.after_request
    def _sem_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def pagina_inicial():
        return send_from_directory(_pasta_estatica(), "index.html")

    @app.get("/static/<path:nome>")
    def arquivo_estatico(nome):
        return send_from_directory(_pasta_estatica(), nome)

    @app.get("/api/estado")
    def estado():
        desde = request.args.get("desde", default=0, type=int)
        with painel.lock:
            novos = [e for e in painel.eventos if e["id"] > desde]
            pendentes = [
                {
                    "id": p["id"],
                    "nome": os.path.basename(p["caminho"]),
                    "motivo": p["motivo"],
                    "hora": p["criado_em"],
                }
                for p in painel.pendentes.values()
            ]
            return jsonify(
                {
                    "monitorando": painel.pasta is not None,
                    "pasta": painel.pasta,
                    "modo": painel.modo,
                    "modo_rotulo": MODOS.get(painel.modo, painel.modo),
                    "auto": painel.auto,
                    "contadores": {**painel.contadores, "revisar": len(pendentes)},
                    "eventos": novos,
                    "ultimo_evento": painel._id_evento,
                    "pendentes": pendentes,
                    "modos": MODOS,
                    "salvo": painel.config,
                }
            )

    @app.post("/api/iniciar")
    def iniciar():
        corpo = request.get_json(silent=True) or {}
        pasta = str(corpo.get("pasta", "")).strip().strip('"')
        modo = corpo.get("modo", "principal")
        auto = bool(corpo.get("auto", True))
        if modo not in MODOS:
            return jsonify({"erro": "Tipo de lote inválido."}), 400
        if not pasta or not os.path.isdir(pasta):
            return jsonify({"erro": "Essa pasta não existe. Confira o caminho."}), 400
        try:
            painel.iniciar(os.path.abspath(pasta), modo, auto)
        except OSError as e:
            return jsonify({"erro": f"Não consegui monitorar essa pasta: {e}"}), 400
        return jsonify({"ok": True})

    @app.post("/api/parar")
    def parar():
        painel.parar()
        return jsonify({"ok": True})

    @app.post("/api/verificar")
    def verificar():
        enviados = painel.verificar_parados()
        return jsonify({"ok": True, "enviados": enviados})

    @app.post("/api/encerrar")
    def encerrar():
        painel.parar(silencioso=True)
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return jsonify({"ok": True})

    def _pendente_ou_404(id_pendente):
        p = painel.obter_pendente(id_pendente)
        if p is None:
            abort(404)
        return p

    @app.get("/api/pendentes/<int:id_pendente>")
    def detalhe_pendente(id_pendente):
        p = _pendente_ou_404(id_pendente)
        if not os.path.isfile(p["caminho"]):
            painel.remover_pendente(id_pendente)
            return jsonify({"erro": "O arquivo não está mais na pasta."}), 410
        analise = painel.analisar(p)
        nome = os.path.basename(p["caminho"])
        resposta = {
            "id": id_pendente,
            "nome": nome,
            "motivo": p["motivo"],
            "erro": analise["erro"],
            "tipo": analise["tipo"],
            "tipo_rotulo": NOMES_TIPO.get(analise["tipo"], analise["tipo"]),
            "divergencias": analise["divergencias"],
            "campos": [],
            "nome_sugerido": "",
        }
        if analise["tipo"]:
            rotulos = TIPOS_DOCUMENTO[analise["tipo"]]["rotulos"]
            resposta["campos"] = [
                {
                    "chave": chave,
                    "rotulo": rotulo,
                    "valor": analise["dados"].get(chave, ""),
                    "informativo": chave in CAMPOS_INFORMATIVOS,
                    "divergente": chave in analise["divergencias"],
                }
                for chave, rotulo in rotulos.items()
            ]
            resposta["nome_sugerido"] = montar_novo_nome(
                analise["tipo"], obter_prefixo(nome), analise["dados"]
            )
        return jsonify(resposta)

    @app.get("/api/pendentes/<int:id_pendente>/pdf")
    def pdf_pendente(id_pendente):
        p = _pendente_ou_404(id_pendente)
        if not os.path.isfile(p["caminho"]):
            abort(410)
        return send_file(p["caminho"], mimetype="application/pdf", conditional=True)

    def _valores_do_corpo(analise):
        corpo = request.get_json(silent=True) or {}
        bruto = corpo.get("valores", {})
        if not isinstance(bruto, dict):
            bruto = {}
        chaves = TIPOS_DOCUMENTO[analise["tipo"]]["rotulos"].keys()
        valores = {k: str(bruto.get(k, "")).strip() for k in chaves}
        return corpo, valores

    @app.post("/api/pendentes/<int:id_pendente>/previa")
    def previa(id_pendente):
        p = _pendente_ou_404(id_pendente)
        analise = painel.analisar(p)
        if not analise["tipo"]:
            return jsonify({"nome": ""})
        _, valores = _valores_do_corpo(analise)
        nome = montar_novo_nome(analise["tipo"], obter_prefixo(os.path.basename(p["caminho"])), valores)
        return jsonify({"nome": nome, "valido": _nome_final_valido(nome)})

    @app.post("/api/pendentes/<int:id_pendente>/confirmar")
    def confirmar(id_pendente):
        p = _pendente_ou_404(id_pendente)
        analise = painel.analisar(p)
        if not analise["tipo"]:
            return jsonify({"erro": "Não consegui ler esse PDF, então não dá para renomear por aqui."}), 400
        if not os.path.isfile(p["caminho"]):
            painel.remover_pendente(id_pendente)
            return jsonify({"erro": "O arquivo não está mais na pasta."}), 410

        corpo, valores = _valores_do_corpo(analise)
        obrigatorios = {k: v for k, v in valores.items() if k not in CAMPOS_INFORMATIVOS}
        if not all(obrigatorios.values()):
            return jsonify({"erro": "Preencha todos os campos obrigatórios antes de confirmar."}), 400

        nome_origem = os.path.basename(p["caminho"])
        novo_nome = montar_novo_nome(analise["tipo"], obter_prefixo(nome_origem), valores)
        if not _nome_final_valido(novo_nome):
            return jsonify({"erro": f"O nome gerado não é válido ({novo_nome}). Evite / \\ : * ? \" < > |"}), 400

        novo_caminho = os.path.join(os.path.dirname(p["caminho"]), novo_nome)
        substituir = bool(corpo.get("substituir"))
        if os.path.exists(novo_caminho) and os.path.abspath(novo_caminho) != p["caminho"] and not substituir:
            return jsonify({"existe": True, "nome": novo_nome}), 409

        _evitar_renomear_de_novo(painel.vigia, novo_caminho)
        if not _renomear(p["caminho"], novo_caminho, substituir=substituir):
            return jsonify({"erro": "Não consegui renomear (arquivo travado?). Tente de novo em instantes."}), 500

        painel.remover_pendente(id_pendente)
        with painel.lock:
            painel.contadores["renomeados"] += 1
        painel.registrar("ok", f"{nome_origem} → {novo_nome} (revisado manualmente)")
        return jsonify({"ok": True, "nome": novo_nome})

    @app.post("/api/pendentes/<int:id_pendente>/dispensar")
    def dispensar(id_pendente):
        p = _pendente_ou_404(id_pendente)
        painel.remover_pendente(id_pendente)
        painel.registrar("info", f"{os.path.basename(p['caminho'])} tirado da lista (o arquivo continua na pasta).")
        return jsonify({"ok": True})

    registrar_rotas_ferramentas(app)