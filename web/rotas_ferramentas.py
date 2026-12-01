"""
Rotas das Ferramentas de PDF - Renomeador de Empenhos
--------------------------------------------------------------
Endpoints da aba "Ferramentas" do painel web (dividir PDF manual).
Registrado a partir de routes.configurar_rotas().
"""

import os

from flask import abort, jsonify, request, send_file

from web.ferramentas_pdf import (
    contar_paginas,
    dividir_pdf,
    girar_pdf,
    info_paginas,
    info_pdfs,
    juntar_pdfs,
    listar_pdfs_da_pasta,
)
from web.dialogo_arquivo import escolher_pdf, escolher_pdfs
from web.state import painel


def _caminho_pdf(valor):
    """Valida o caminho vindo da tela. Levanta ValueError com mensagem clara."""
    caminho = str(valor or "").strip().strip('"')
    if not caminho:
        raise ValueError("Informe o caminho completo do PDF.")
    caminho = os.path.abspath(caminho)
    if not caminho.lower().endswith(".pdf"):
        raise ValueError("O arquivo precisa ser um PDF (.pdf).")
    if not os.path.isfile(caminho):
        raise ValueError("Não achei esse arquivo. Confira o caminho.")
    return caminho


def registrar_rotas_ferramentas(app):
    @app.post("/api/ferramentas/pdf-info")
    def ferramentas_info():
        corpo = request.get_json(silent=True) or {}
        try:
            caminho = _caminho_pdf(corpo.get("caminho"))
            paginas = contar_paginas(caminho)
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        return jsonify({"caminho": caminho, "nome": os.path.basename(caminho), "paginas": paginas})

    @app.get("/api/ferramentas/pdf")
    def ferramentas_pdf():
        try:
            caminho = _caminho_pdf(request.args.get("caminho"))
        except ValueError:
            abort(404)
        return send_file(caminho, mimetype="application/pdf", conditional=True)

    @app.post("/api/ferramentas/escolher-pdf")
    def ferramentas_escolher_pdf():
        # Abre a janela do Windows e espera a escolha (pode levar um tempo).
        try:
            caminho = escolher_pdf(getattr(painel, "pasta", None))
        except RuntimeError as e:
            return jsonify({"erro": str(e)}), 500
        return jsonify({"caminho": caminho})   # "" = o usuário cancelou

    @app.post("/api/ferramentas/escolher-pdfs")
    def ferramentas_escolher_pdfs():
        try:
            caminhos = escolher_pdfs(getattr(painel, "pasta", None))
        except RuntimeError as e:
            return jsonify({"erro": str(e)}), 500
        return jsonify({"caminhos": caminhos})   # [] = o usuário cancelou

    @app.post("/api/ferramentas/dividir")
    def ferramentas_dividir():
        corpo = request.get_json(silent=True) or {}
        try:
            caminho = _caminho_pdf(corpo.get("caminho"))
            resultado = dividir_pdf(
                caminho,
                str(corpo.get("faixas", "")),
                bool(corpo.get("mover_original", True)),
            )
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        except OSError as e:
            return jsonify({"erro": f"Não consegui gravar os arquivos: {e}"}), 500

        painel.registrar(
            "ok",
            f"Dividir PDF (manual): {os.path.basename(caminho)} → {len(resultado['arquivos'])} arquivo(s)",
        )
        return jsonify({"ok": True, **resultado})

    def _lista_de_caminhos(corpo):
        bruto = corpo.get("caminhos", [])
        if not isinstance(bruto, list):
            raise ValueError("Lista de arquivos inválida.")
        return [str(c) for c in bruto]

    @app.post("/api/ferramentas/juntar-info")
    def ferramentas_juntar_info():
        corpo = request.get_json(silent=True) or {}
        try:
            arquivos, erros = info_pdfs(_lista_de_caminhos(corpo))
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        return jsonify({"arquivos": arquivos, "erros": erros})

    @app.post("/api/ferramentas/listar-pasta")
    def ferramentas_listar_pasta():
        corpo = request.get_json(silent=True) or {}
        try:
            arquivos, erros = info_pdfs(listar_pdfs_da_pasta(corpo.get("pasta")))
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        return jsonify({"arquivos": arquivos, "erros": erros})

    @app.post("/api/ferramentas/juntar")
    def ferramentas_juntar():
        corpo = request.get_json(silent=True) or {}
        try:
            resultado = juntar_pdfs(
                _lista_de_caminhos(corpo),
                str(corpo.get("nome", "")),
                bool(corpo.get("mover_originais", False)),
            )
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        except OSError as e:
            return jsonify({"erro": f"Não consegui gravar o arquivo: {e}"}), 500

        painel.registrar(
            "ok",
            f"Juntar PDFs (manual): {len(corpo.get('caminhos', []))} arquivo(s) → {resultado['nome']}",
        )
        return jsonify({"ok": True, **resultado})

    @app.post("/api/ferramentas/girar-info")
    def ferramentas_girar_info():
        corpo = request.get_json(silent=True) or {}
        try:
            caminho = _caminho_pdf(corpo.get("caminho"))
            paginas = info_paginas(caminho)
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        return jsonify({"caminho": caminho, "nome": os.path.basename(caminho), "total": len(paginas), "paginas": paginas})

    @app.post("/api/ferramentas/girar")
    def ferramentas_girar():
        corpo = request.get_json(silent=True) or {}
        try:
            caminho = _caminho_pdf(corpo.get("caminho"))
            resultado = girar_pdf(caminho, corpo.get("giros"), bool(corpo.get("guardar_original", True)))
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        except OSError as e:
            return jsonify({"erro": f"Não consegui gravar o arquivo: {e}"}), 500

        painel.registrar(
            "ok",
            f"Girar páginas (manual): {os.path.basename(caminho)} → {resultado['paginas_giradas']} página(s) girada(s)",
        )
        return jsonify({"ok": True, **resultado})