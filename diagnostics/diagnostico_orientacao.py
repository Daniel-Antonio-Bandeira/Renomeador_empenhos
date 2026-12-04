"""
Estado e Fila do Painel Web - Renomeador de Empenhos
--------------------------------------------------------------
Gerencia o estado do monitoramento, a thread trabalhadora da fila,
o histórico de eventos e a lista de arquivos pendentes para revisão.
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

from watchdog.observers import Observer

from core.config import PADRAO_ARQUIVO_JA_PROCESSADO, TIPOS_DOCUMENTO
from core.extracao import extrair_dados
from services.monitoramento import VigiaDePasta
from core.nomeacao import montar_novo_nome, obter_prefixo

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

CAMPOS_INFORMATIVOS = {"tipo_original"}
_PROIBIDOS_NOME = re.compile(r'[\\/:*?"<>|]')
MAX_EVENTOS = 500
# Varredura automática da pasta (rede de segurança contra avisos perdidos do watchdog)
INTERVALO_VARREDURA = 20  # segundos entre uma conferência da pasta e outra
MAX_TENTATIVAS_VARREDURA = 3  # quantas vezes reenviar o mesmo arquivo parado


def _pasta_dados():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


ARQUIVO_CONFIG = os.path.join(_pasta_dados(), "web_config.json")


def _renomear(origem, destino, substituir=False, tentativas=10):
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
    if vigia is None or PADRAO_ARQUIVO_JA_PROCESSADO.match(os.path.basename(novo_caminho)):
        return
    marcar = getattr(vigia, "_marcar_para_ignorar", None)
    if marcar:
        marcar(novo_caminho)


def _nome_final_valido(nome):
    return bool(nome) and not _PROIBIDOS_NOME.search(nome) and nome == os.path.basename(nome)


def _pdfs_nao_tratados(pasta):
    """
    Lista (caminho, chave) dos PDFs da pasta que ainda não têm nome final.
    A chave (nome, tamanho, data de modificação) identifica o arquivo naquele estado.
    """
    achados = []
    for nome in os.listdir(pasta):
        if not nome.lower().endswith(".pdf"):
            continue
        if nome.startswith(".tmp_separando_"):
            continue
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome):
            continue
        caminho = os.path.join(pasta, nome)
        try:
            st = os.stat(caminho)
        except OSError:
            continue
        achados.append((caminho, (nome, st.st_size, st.st_mtime_ns)))
    return achados


class Painel:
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
        self.pendentes = {}
        self._id_pendente = 0
        self.contadores = {"renomeados": 0, "erros": 0}
        self.config = self._carregar_config()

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

    def registrar(self, nivel, texto):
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

    def adicionar_pendente(self, caminho, motivo):
        caminho = os.path.abspath(caminho)
        with self.lock:
            for p in self.pendentes.values():
                if p["caminho"] == caminho:
                    p["motivo"] = motivo
                    p["analise"] = None
                    return p["id"]
            self._id_pendente += 1
            self.pendentes[self._id_pendente] = {
                "id": self._id_pendente,
                "caminho": caminho,
                "motivo": motivo,
                "criado_em": datetime.now().strftime("%H:%M:%S"),
                "analise": None,
            }
            return self._id_pendente

    def obter_pendente(self, id_pendente):
        with self.lock:
            return self.pendentes.get(id_pendente)

    def remover_pendente(self, id_pendente):
        with self.lock:
            self.pendentes.pop(id_pendente, None)

    def iniciar(self, pasta, modo, auto):
        self.parar(silencioso=True)
        fila = queue.Queue()
        vigia = VigiaDePasta(fila, modo_lote=modo)
        # PDFs que já estavam na pasta ao ligar o monitoramento: a varredura automática
        # não mexe neles (igual ao comportamento de antes; só o botão "verificar" os envia).
        try:
            base = {chave for _, chave in _pdfs_nao_tratados(pasta)}
        except OSError:
            base = set()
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
        threading.Thread(
            target=self._loop_varredura, args=(vigia, pasta, parar, base), daemon=True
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

    def _loop_varredura(self, vigia, pasta, parar, base):
        """
        Rede de segurança contra avisos perdidos do watchdog (acontece no Windows,
        principalmente em pasta de rede, depois de muitas operações de arquivo
        seguidas). A cada INTERVALO_VARREDURA segundos confere a pasta. Um PDF sem
        nome final, que não estava lá quando o monitoramento começou, que ainda não
        foi visto pelo programa e que continua parado por duas conferências seguidas
        é enviado para análise pelo mesmo caminho do aviso normal (mesmos filtros e
        mesma proteção contra duplicidade).
        """
        ja_visto = getattr(vigia, "ja_visto", lambda caminho: False)
        anterior = set()
        tentativas = {}
        while not parar.wait(INTERVALO_VARREDURA):
            try:
                atual = set()
                for caminho, chave in _pdfs_nao_tratados(pasta):
                    if chave in base or ja_visto(caminho):
                        continue
                    atual.add(chave)
                    if chave not in anterior:
                        continue  # só age se continuar parado na conferência seguinte
                    if tentativas.get(chave, 0) >= MAX_TENTATIVAS_VARREDURA:
                        continue
                    tentativas[chave] = tentativas.get(chave, 0) + 1
                    nome = chave[0]
                    log.info(
                        "[VARREDURA] %s parado na pasta sem ser tratado; enviando para análise (tentativa %d)",
                        nome, tentativas[chave],
                    )
                    self.registrar(
                        "aviso",
                        f"{nome} não tinha sido percebido; enviado pela varredura automática.",
                    )
                    vigia._tratar_arquivo_novo(caminho)
                anterior = atual
            except Exception:
                log.exception("Erro na varredura automática da pasta")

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

    def analisar(self, pendente):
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