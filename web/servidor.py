"""
Servidor web local - Renomeador de Empenhos
--------------------------------------------------------------
Substitui só a CAMADA VISUAL (interface.py, tkinter) por páginas web. Todo
o motor continua o mesmo: extracao.py, separador_lote.py, nomeacao.py e
monitoramento.py não foram alterados - este módulo só os chama.

Roda SÓ nesta máquina (127.0.0.1): o endereço http://127.0.0.1:8765 não é
acessível de outros computadores da rede.

O que este módulo faz:
- guarda o estado do monitoramento (pasta, modo, histórico, pendentes);
- uma thread "trabalhadora" consome a fila que o VigiaDePasta alimenta e
  faz o mesmo que a tela "100% automático" fazia (renomeia sozinho ou manda
  para a lista "Precisa revisar");
- expõe uma pequena API (JSON) que a página (static/) consulta.
"""

import json
import logging
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime

from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from watchdog.observers import Observer

from config import PADRAO_ARQUIVO_JA_PROCESSADO, TIPOS_DOCUMENTO
from extracao import extrair_dados
from monitoramento import VigiaDePasta
from nomeacao import montar_novo_nome, obter_prefixo

log = logging.getLogger(__name__)

PORTA = 8765
HOSTS_PERMITIDOS = ("127.0.0.1", "localhost")

MODOS = {
    "principal": "Lote Principal (Empenho / Extra Orçamentário)",
    "AE": "Lote de AE (Anulação de Empenho)",
    "EE": "Lote de EE (Empenho Estimativo)",
    "EG": "Lote de EG (Empenho Global)",
    "EC": "Lote de EC (Complementação de Empenho)",
}

NOMES_TIPO = {
    "empenho": "Empenho",
    "extra_orcamentario": "Extra Orçamentário",
    "empenho_tipo": "Empenho Estimativo (EE) ou Global (EG)",
    "anulacao_empenho": "Anulação de Empenho (AE)",
    "complementacao_empenho": "Complementação de Empenho (EC)",
}

# Campos que só informam e nunca bloqueiam a renomeação (igual ao interface.py)
CAMPOS_INFORMATIVOS = {"tipo_original"}

# Caracteres proibidos em nome de arquivo no Windows
_PROIBIDOS_NOME = re.compile(r'[\\/:*?"<>|]')

MAX_EVENTOS = 500


def _pasta_dados():
    """Pasta onde ficam os arquivos do programa (ao lado do .exe, ou do projeto)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pasta_estatica():
    """Onde estão o HTML/CSS/JS (dentro do .exe, se empacotado com PyInstaller)."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        return os.path.join(base, "web", "static")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


ARQUIVO_CONFIG = os.path.join(_pasta_dados(), "web_config.json")


def _renomear(origem, destino, substituir=False, tentativas=10):
    """
    Renomeia com algumas novas tentativas (o scanner/antivírus às vezes
    segura o arquivo por instantes no Windows). Nunca sobrescreve sem
    substituir=True. Retorna True/False.
    """
    if os.path.exists(destino) and not substituir:
        return False
    espera = 0.2
    for tentativa in range(1, tentativas + 1):
        try:
            if substituir:
                os.replace(origem, destino)
            else:
                os.rename(origem, destino)
            return True
        except PermissionError:
            if tentativa == tentativas:
                log.error("Arquivo travado, não renomeou: %s -> %s", origem, destino)
                return False
            time.sleep(espera)
            espera = min(espera * 1.5, 2.0)
    return False


def _evitar_renomear_de_novo(vigia, novo_caminho):
    """
    O vigia só ignora sozinho os nomes que batem com PADRAO_ARQUIVO_JA_PROCESSADO
    (config.py), que sempre começam com DOC_, EE_, EG_, AE_, EC_. Se o PDF
    original NÃO tinha nome "DOC_xxxx" (ex: alguém colou um PDF com outro
    nome na pasta), o nome final também não bate com esse padrão - e o vigia
    veria a própria renomeação como "arquivo novo" e renomearia de novo,
    sem parar (o nome só cresce). Marcar o caminho como "já tratado" evita isso.
    """
    if vigia is None or PADRAO_ARQUIVO_JA_PROCESSADO.match(os.path.basename(novo_caminho)):
        return
    marcar = getattr(vigia, "_marcar_para_ignorar", None)
    if marcar:
        marcar(novo_caminho)


def _nome_final_valido(nome):
    """Garante que o nome montado é um nome de arquivo (e não um caminho)."""
    return bool(nome) and not _PROIBIDOS_NOME.search(nome) and nome == os.path.basename(nome)


class Painel:
    """Todo o estado do monitoramento. Uma única instância por programa."""

    def __init__(self):
        self.lock = threading.RLock()
        self.observer = None
        self.vigia = None
        self.fila = None
        self._parar_worker = None
        self.pasta = None
        self.modo = "principal"
        self.auto = True
        self.eventos = []
        self._id_evento = 0
        self.pendentes = {}  # id -> dict
        self._id_pendente = 0
        self.contadores = {"renomeados": 0, "erros": 0}
        self.config = self._carregar_config()

    # ---------------- configuração salva ----------------
    def _carregar_config(self):
        try:
            with open(ARQUIVO_CONFIG, "r", encoding="utf-8") as f:
                dados = json.load(f)
            return dados if isinstance(dados, dict) else {}
        except (OSError, ValueError):
            return {}

    def _salvar_config(self):
        try:
            with open(ARQUIVO_CONFIG, "w", encoding="utf-8") as f:
                json.dump(
                    {"pasta": self.pasta, "modo": self.modo, "auto": self.auto},
                    f,
                    ensure_ascii=False,
                )
        except OSError:
            log.exception("Não consegui salvar a configuração")

    # ---------------- histórico ----------------
    def registrar(self, nivel, texto):
        """nivel: 'ok', 'aviso', 'erro' ou 'info'."""
        with self.lock:
            self._id_evento += 1
            self.eventos.append(
                {
                    "id": self._id_evento,
                    "hora": datetime.now().strftime("%H:%M:%S"),
                    "nivel": nivel,
                    "texto": texto,
                }
            )
            if len(self.eventos) > MAX_EVENTOS:
                del self.eventos[: len(self.eventos) - MAX_EVENTOS]

    # ---------------- pendentes (fila "Precisa revisar") ----------------
    def adicionar_pendente(self, caminho, motivo):
        caminho = os.path.abspath(caminho)
        with self.lock:
            for p in self.pendentes.values():
                if p["caminho"] == caminho:
                    p["motivo"] = motivo  # já está na lista: só atualiza o motivo
                    p["analise"] = None
                    return p["id"]
            self._id_pendente += 1
            self.pendentes[self._id_pendente] = {
                "id": self._id_pendente,
                "caminho": caminho,
                "motivo": motivo,
                "criado_em": datetime.now().strftime("%H:%M:%S"),
                "analise": None,  # cache da extração, preenchido ao abrir a revisão
            }
            return self._id_pendente

    def obter_pendente(self, id_pendente):
        with self.lock:
            return self.pendentes.get(id_pendente)

    def remover_pendente(self, id_pendente):
        with self.lock:
            self.pendentes.pop(id_pendente, None)

    # ---------------- monitoramento ----------------
    def iniciar(self, pasta, modo, auto):
        self.parar(silencioso=True)
        fila = queue.Queue()
        vigia = VigiaDePasta(fila, modo_lote=modo)
        observer = Observer()
        observer.schedule(vigia, pasta, recursive=False)
        observer.start()

        parar = threading.Event()
        with self.lock:
            self.pasta, self.modo, self.auto = pasta, modo, auto
            self.vigia, self.fila, self.observer = vigia, fila, observer
            self._parar_worker = parar
            self.contadores = {"renomeados": 0, "erros": 0}
            self.pendentes = {}
            self._salvar_config()

        threading.Thread(
            target=self._loop_trabalhador, args=(fila, vigia, parar), daemon=True
        ).start()
        self.registrar(
            "info",
            f"Monitoramento iniciado ({MODOS[modo]}, "
            f"{'automático' if auto else 'tudo para revisão'}).",
        )

    def parar(self, silencioso=False):
        with self.lock:
            observer, parar = self.observer, self._parar_worker
            self.observer = self.vigia = self.fila = self._parar_worker = None
            tinha_pasta = self.pasta is not None
            self.pasta = None
        if parar is not None:
            parar.set()
        if observer is not None:
            observer.stop()
            observer.join(timeout=5)
        if tinha_pasta and not silencioso:
            self.registrar("info", "Monitoramento parado.")

    def verificar_parados(self):
        """
        Reapresenta ao vigia os PDFs que JÁ estão na pasta e que ainda não
        têm o nome final do programa (ex: um lote que ficou parado). Retorna
        quantos arquivos foram enviados para análise.
        """
        with self.lock:
            vigia, pasta = self.vigia, self.pasta
        if vigia is None or pasta is None:
            return 0
        enviados = 0
        for nome in sorted(os.listdir(pasta)):
            if not nome.lower().endswith(".pdf"):
                continue
            if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome):
                continue
            vigia._tratar_arquivo_novo(os.path.join(pasta, nome))
            enviados += 1
        self.registrar("info", f"Verificação da pasta: {enviados} arquivo(s) enviado(s) para análise.")
        return enviados

    # ---------------- trabalhador (consome a fila) ----------------
    def _loop_trabalhador(self, fila, vigia, parar):
        while not parar.is_set():
            try:
                caminho = fila.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._tratar_item(caminho, vigia)
            except Exception:
                log.exception("Erro inesperado ao tratar %s", caminho)
                self.registrar("erro", f"Erro inesperado em {os.path.basename(caminho)} (veja o log).")
                with self.lock:
                    self.contadores["erros"] += 1
                if os.path.isfile(caminho):
                    self.adicionar_pendente(caminho, "erro inesperado ao processar")

    def _tratar_item(self, caminho, vigia):
        nome = os.path.basename(caminho)
        if not os.path.isfile(caminho):
            self.registrar("info", f"{nome} não existe mais na pasta (ignorado).")
            return

        consumir = getattr(vigia, "consumir_motivo_revisao", None)
        motivo = consumir(caminho) if consumir else None
        if motivo:
            self.registrar("aviso", f"{nome} precisa de revisão ({motivo})")
            self.adicionar_pendente(caminho, motivo)
            return

        if not self.auto:
            self.registrar("aviso", f"{nome} aguardando sua confirmação.")
            self.adicionar_pendente(caminho, "aguardando confirmação (modo manual)")
            return

        self._processar_auto(caminho)

    def _processar_auto(self, caminho):
        """Mesma regra da tela 100% automático do interface.py."""
        nome = os.path.basename(caminho)
        try:
            tipo, dados, divergencias, _texto = extrair_dados(caminho)
        except Exception as e:
            log.exception("Erro ao ler %s", caminho)
            self.registrar("erro", f"Erro ao ler {nome}: {e}")
            with self.lock:
                self.contadores["erros"] += 1
            self.adicionar_pendente(caminho, "erro ao ler o PDF")
            return

        obrigatorios = {k: v for k, v in dados.items() if k not in CAMPOS_INFORMATIVOS}
        faltando = [k for k, v in obrigatorios.items() if not v]
        if faltando or divergencias:
            partes = []
            if faltando:
                partes.append("não encontrado: " + ", ".join(faltando))
            if divergencias:
                partes.append("divergência em: " + ", ".join(divergencias))
            motivo = "; ".join(partes)
            self.registrar("aviso", f"{nome} precisa de revisão ({motivo})")
            self.adicionar_pendente(caminho, motivo)
            return

        novo_nome = montar_novo_nome(tipo, obter_prefixo(nome), dados)
        if not _nome_final_valido(novo_nome):
            self.registrar("aviso", f"{nome}: nome gerado inválido ({novo_nome})")
            self.adicionar_pendente(caminho, "nome gerado inválido, confira os campos")
            return

        pasta = os.path.dirname(caminho)
        novo_caminho = os.path.join(pasta, novo_nome)
        if os.path.exists(novo_caminho):
            base, ext = os.path.splitext(novo_nome)
            contador = 2
            while os.path.exists(os.path.join(pasta, f"{base}_v{contador}{ext}")):
                contador += 1
            novo_nome = f"{base}_v{contador}{ext}"
            novo_caminho = os.path.join(pasta, novo_nome)

        _evitar_renomear_de_novo(self.vigia, novo_caminho)
        if not _renomear(caminho, novo_caminho):
            self.registrar("erro", f"Não consegui renomear {nome} (arquivo travado?)")
            with self.lock:
                self.contadores["erros"] += 1
            self.adicionar_pendente(caminho, "erro ao renomear (arquivo travado?)")
            return

        with self.lock:
            self.contadores["renomeados"] += 1
        self.registrar("ok", f"{nome} → {novo_nome}")

    # ---------------- análise para a tela de revisão ----------------
    def analisar(self, pendente):
        """Extrai os dados do PDF (uma vez só) e guarda no cache do pendente."""
        if pendente["analise"] is not None:
            return pendente["analise"]
        caminho = pendente["caminho"]
        try:
            tipo, dados, divergencias, _ = extrair_dados(caminho)
            analise = {"tipo": tipo, "dados": dados, "divergencias": divergencias, "erro": None}
        except Exception as e:
            log.exception("Erro ao analisar %s", caminho)
            analise = {"tipo": None, "dados": {}, "divergencias": [], "erro": str(e)}
        pendente["analise"] = analise
        return analise


painel = Painel()


def criar_app():
    app = Flask(__name__, static_folder=None)

    @app.before_request
    def _proteger():
        # Só aceita requisições endereçadas a localhost (bloqueia DNS rebinding)
        host = (request.host or "").split(":")[0]
        if host not in HOSTS_PERMITIDOS:
            abort(403)
        # POST só em JSON: um site qualquer aberto no navegador não consegue
        # mandar JSON para cá sem passar por uma checagem que o servidor nega.
        if request.method == "POST" and not request.is_json:
            abort(415)

    @app.after_request
    def _sem_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------------- páginas ----------------
    @app.get("/")
    def pagina_inicial():
        return send_from_directory(_pasta_estatica(), "index.html")

    @app.get("/static/<path:nome>")
    def arquivo_estatico(nome):
        return send_from_directory(_pasta_estatica(), nome)

    # ---------------- estado ----------------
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
        # responde primeiro e só depois encerra o programa
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return jsonify({"ok": True})

    # ---------------- revisão ----------------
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
        # Só serve arquivos que estão na lista de pendentes (nunca um caminho
        # qualquer vindo do navegador).
        p = _pendente_ou_404(id_pendente)
        if not os.path.isfile(p["caminho"]):
            abort(410)
        return send_file(p["caminho"], mimetype="application/pdf", conditional=True)

    def _valores_do_corpo(analise):
        corpo = request.get_json(silent=True) or {}
        bruto = corpo.get("valores", {})
        if not isinstance(bruto, dict):
            bruto = {}
        # só aceita os campos que esse tipo de documento realmente tem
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

    return app
