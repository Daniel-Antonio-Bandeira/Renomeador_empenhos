"""
Monitoramento de pasta - Renomeador de Empenhos
--------------------------------------------------------------
Fica de olho na pasta escolhida (modo automático). Quando aparece um PDF
novo que ainda não bate com um nome já processado pelo programa, espera
o arquivo terminar de ser escrito, checa se é um PDF DE LOTE (vários
documentos escaneados de uma vez no ADF, dentro de um único PDF) e, se
for, separa em documentos individuais ANTES de colocar qualquer coisa
na fila - assim quem consome a fila (interface.py) nunca vê um PDF de
lote, só documentos já separados, um por vez, como sempre esperou.
"""

import os
import logging
import threading
import time

from watchdog.events import FileSystemEventHandler
from utils.arquivo import aguardar_arquivo_livre
from core.config import PADRAO_ARQUIVO_JA_PROCESSADO
from core.separador_lote import agrupar_paginas_por_documento, separar_pdf_em_documentos

log = logging.getLogger(__name__)


def arquivo_esta_estavel(caminho, checagens=3, intervalo=0.5):
    """
    Espera o tamanho do arquivo parar de mudar E o arquivo estar livre para escrita.
    Evita ler um PDF que o scanner ainda está gravando.
    """
    tamanho_anterior = -1
    estavel_desde = 0
    while estavel_desde < checagens:
        try:
            tamanho_atual = os.path.getsize(caminho)
        except OSError:
            return False
        if tamanho_atual == tamanho_anterior and tamanho_atual > 0:
            estavel_desde += 1
        else:
            estavel_desde = 0
        tamanho_anterior = tamanho_atual
        time.sleep(intervalo)
    
    # NOVO: Verifica se o arquivo está livre para escrita
    return aguardar_arquivo_livre(caminho)


def _separar_se_for_lote(caminho, fila_saida, vigia, modo="principal"):
    """
    Checa se o PDF que acabou de chegar tem mais de um documento dentro
    (foi escaneado em lote no ADF). Se tiver, separa em PDFs individuais
    NA MESMA pasta, apaga o arquivo de lote original, e bota CADA
    documento gerado direto na fila (fila_saida) - sem depender de o
    watchdog "perceber" sozinho essas renomeações.

    IMPORTANTE - por que botar direto na fila em vez de confiar no
    watchdog: numa versão anterior, a ideia era deixar cada renomeação
    (dos arquivos temporários pros nomes finais DOC_XXXX) disparar um
    evento novo no watchdog (on_moved), que aí colocava o arquivo na
    fila sozinho. Isso funciona bem a maior parte do tempo, mas o
    Windows pode PERDER ou AGRUPAR eventos de sistema de arquivos
    quando várias renomeações acontecem muito rápido, uma atrás da
    outra, na mesma pasta - o que é exatamente o que acontece aqui num
    lote com vários documentos. Resultado: os arquivos ficavam
    separados e com o nome certo na pasta, mas nunca entravam na fila
    de renomeação automática.

    Só que, em sistemas onde o watchdog NÃO perde o evento (ex: Linux),
    isso criava um problema NOVO: o mesmo arquivo gerado aqui também
    dispara um evento "de verdade" no watchdog, que tentaria colocar
    ele na fila de novo, duplicado. Por isso cada caminho gerado é
    marcado em vigia._marcar_para_ignorar() ANTES de seguir - assim, se
    o watchdog também perceber essa mesma renomeação, ele sabe que já
    foi tratada e não faz nada.

    O parâmetro "modo" ("principal" ou "anexo") é repassado direto pra
    separar_pdf_em_documentos - ver a docstring dele/de separador_lote.py
    pra entender a diferença. É configurado uma vez, ao ligar o
    monitoramento (ver VigiaDePasta), não por arquivo.

    Se for um PDF com várias páginas e nenhum corte for detectado, ele é
    colocado na fila com um aviso para revisão, em vez de ser renomeado
    automaticamente como se a detecção estivesse certa.

    Se NÃO for um lote (documento de uma página, ou não deu pra checar
    por algum erro de leitura), retorna False - quem chamou deve colocar
    o caminho original na fila normalmente.
    """
    log.info("[MON] %s: agrupando páginas", os.path.basename(caminho))
    try:
        grupos = agrupar_paginas_por_documento(caminho, modo=modo)
    except Exception:
        # Não deu pra nem checar - deixa seguir pro fluxo normal. Se o
        # PDF estiver corrompido de verdade, o erro real aparece do
        # mesmo jeito na hora de extrair os dados, onde já existe
        # tratamento pra isso.
        log.exception("Não foi possível verificar se o PDF é um lote: %s", caminho)
        return False

    log.info("[MON] %s: %d documento(s) detectado(s)", os.path.basename(caminho), len(grupos))
    if len(grupos) <= 1:
        if grupos and len(grupos[0]) > 1:
            motivo = (
                "PDF com várias páginas sem cortes detectados; confira se "
                "é um documento único ou um lote não separado"
            )
            vigia._marcar_motivo_revisao(caminho, motivo)
            fila_saida.put(caminho)
            return True
        return False

    pasta = os.path.dirname(caminho)
    log.info("[MON] %s: iniciando separação", os.path.basename(caminho))
    gerados = separar_pdf_em_documentos(caminho, pasta, modo=modo, remover_original=True)
    log.info("[MON] %s: separação concluída (%d arquivo(s))", os.path.basename(caminho), len(gerados))

    for caminho_gerado in gerados:
        vigia._marcar_para_ignorar(caminho_gerado)
        fila_saida.put(caminho_gerado)

    return True


TTL_IGNORAR = 120  # segundos que uma marca "ignorar" continua valendo


class VigiaDePasta(FileSystemEventHandler):
    """
    Fica de olho na pasta escolhida. Quando aparece um PDF novo que ainda
    NÃO bate com um nome já processado pelo programa (não importa o nome
    que o scanner deu - DOC_0001, data/hora, aleatório, etc.), ele espera
    o arquivo terminar de ser escrito e coloca o caminho na fila.
    Cada arquivo é tratado de forma independente - nada de variável
    global compartilhada entre eventos.

    Escuta tanto "on_created" (arquivo novo escrito do zero - o caso do
    scanner) quanto "on_moved" (arquivo que apareceu por ter sido
    RENOMEADO/MOVIDO pra dentro da pasta monitorada) - esse segundo caso
    fica como rede de segurança geral (ex: alguém move um PDF de outra
    pasta pra dentro da monitorada).

    Arquivos que o PRÓPRIO separador de lote gera (ver
    _separar_se_for_lote) já são colocados na fila diretamente, sem
    depender de evento nenhum - mas em sistemas onde o watchdog TAMBÉM
    detecta essa mesma renomeação (ex: Linux), isso duplicaria a fila.
    Por isso existe o conjunto _ignorar: cada caminho gerado pelo
    separador é marcado ali, e checado (uma única vez, "consumindo" a
    marca) antes de qualquer arquivo ser colocado na fila por esse
    caminho normal de evento - assim nunca processa o mesmo arquivo
    duas vezes, não importa o sistema operacional.
    """

    def __init__(self, fila_saida, modo_lote="principal"):
        super().__init__()
        self.fila_saida = fila_saida
        self.modo_lote = modo_lote
        # caminho -> momento em que foi marcado. A marca expira (TTL_IGNORAR): antes, se o
        # aviso do watchdog daquele arquivo nunca chegasse, a marca ficava para sempre e um
        # lote novo com o MESMO NOME era ignorado em silêncio.
        self._ignorar = {}
        self._lock_ignorar = threading.Lock()
        self._em_processamento = set()
        self._lock_processamento = threading.Lock()
        self._vistos = {}
        self._motivos_revisao = {}

    def _marcar_motivo_revisao(self, caminho, motivo):
        with self._lock_processamento:
            self._motivos_revisao[os.path.abspath(caminho)] = motivo

    def consumir_motivo_revisao(self, caminho):
        with self._lock_processamento:
            return self._motivos_revisao.pop(os.path.abspath(caminho), None)

    def _marcar_para_ignorar(self, caminho):
        with self._lock_ignorar:
            self._ignorar[os.path.abspath(caminho)] = time.time()

    def _descartar_marca(self, caminho):
        """Apaga a marca "ignorar" de um caminho (sem testar a idade dela)."""
        with self._lock_ignorar:
            self._ignorar.pop(os.path.abspath(caminho), None)

    def _deve_ignorar(self, caminho):
        caminho_abs = os.path.abspath(caminho)
        with self._lock_ignorar:
            marcado_em = self._ignorar.pop(caminho_abs, None)
        if marcado_em is None:
            return False
        if time.time() - marcado_em > TTL_IGNORAR:
            log.info("[MON] marca de ignorar antiga descartada: %s", os.path.basename(caminho))
            return False
        return True

    def ja_visto(self, caminho):
        """
        True se este arquivo já foi tratado/enfileirado antes (mesmo tamanho e mesma
        data de modificação) ou se foi gerado pelo separador e ainda aguarda a fila.
        Usado pela varredura automática do painel para não reenviar o que já foi visto.
        Não "consome" nenhuma marca.
        """
        try:
            stat = os.stat(caminho)
        except OSError:
            return True  # sumiu: nada a fazer
        caminho_abs = os.path.abspath(caminho)
        with self._lock_ignorar:
            marcado_em = self._ignorar.get(caminho_abs)
        if marcado_em is not None and time.time() - marcado_em <= TTL_IGNORAR:
            return True
        with self._lock_processamento:
            return self._vistos.get(caminho_abs) == (stat.st_size, stat.st_mtime_ns)

    def on_created(self, event):
        if event.is_directory:
            return
        self._tratar_arquivo_novo(event.src_path)

    def on_moved(self, event):
        if event.is_directory:
            return
        caminho_origem = os.path.abspath(event.src_path)
        with self._lock_processamento:
            self._vistos.pop(caminho_origem, None)
            self._motivos_revisao.pop(caminho_origem, None)
        self._tratar_arquivo_novo(event.dest_path)

    def _tratar_arquivo_novo(self, caminho_arquivo):
        nome_arquivo = os.path.basename(caminho_arquivo)
        if not nome_arquivo.lower().endswith(".pdf"):
            return
        if nome_arquivo.startswith(".tmp_separando_"):
            return  # temporário do separador: quem cuida dele é o separador, não o monitor
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome_arquivo):
            return  # já é um nome que o programa mesmo gerou, ignora
        caminho_abs = os.path.abspath(caminho_arquivo)
        log.info("[MON] evento recebido: %s", nome_arquivo)
        with self._lock_processamento:
            if caminho_abs in self._em_processamento:
                log.info("[MON] %s: ignorado (já em processamento)", nome_arquivo)
                return
            self._em_processamento.add(caminho_abs)

        # Roda a espera de estabilidade numa thread separada, pra não
        # travar o watchdog, e só bota na fila quando o arquivo estiver
        # pronto de verdade. A checagem de "_deve_ignorar" acontece só
        # DEPOIS dessa espera (dá tempo de sobra pro separador de lote,
        # rodando em outra thread, marcar o caminho antes da gente
        # chegar na hora de decidir se enfileira ou não).
        def esperar_e_enfileirar(caminho):
            try:
                log.info("[MON] %s: aguardando o arquivo estabilizar", os.path.basename(caminho))
                if not arquivo_esta_estavel(caminho):
                    log.info("[MON] %s: ignorado (arquivo não ficou estável/livre)", os.path.basename(caminho))
                    # Se o arquivo sumiu (já foi renomeado pelo painel), a marca "ignorar"
                    # dele não vai mais ser consumida: apaga, para não bloquear um arquivo
                    # NOVO que chegue depois com o mesmo nome (ex: DOC_0251 do scanner).
                    if not os.path.exists(caminho):
                        self._descartar_marca(caminho)
                    return
                if not os.path.isfile(caminho):
                    log.info("[MON] %s: ignorado (arquivo sumiu)", os.path.basename(caminho))
                    self._descartar_marca(caminho)
                    return

                stat = os.stat(caminho)
                assinatura = (stat.st_size, stat.st_mtime_ns)
                with self._lock_processamento:
                    if self._vistos.get(os.path.abspath(caminho)) == assinatura:
                        log.info("[MON] %s: ignorado (já visto com mesmo tamanho/data)", os.path.basename(caminho))
                        return

                if self._deve_ignorar(caminho):
                    log.info("[MON] %s: ignorado (arquivo gerado pelo separador)", os.path.basename(caminho))
                    with self._lock_processamento:
                        self._vistos[os.path.abspath(caminho)] = assinatura
                    return
                log.info("[MON] %s: verificando se é lote", os.path.basename(caminho))
                if _separar_se_for_lote(
                    caminho, self.fila_saida, self, modo=self.modo_lote
                ):
                    with self._lock_processamento:
                        self._vistos[os.path.abspath(caminho)] = assinatura
                    log.info("[MON] %s: tratado como lote (documentos na fila)", os.path.basename(caminho))
                    return  # já colocou cada documento gerado na fila

                self.fila_saida.put(caminho)
                log.info("[MON] %s: colocado na fila (não é lote)", os.path.basename(caminho))
                with self._lock_processamento:
                    self._vistos[os.path.abspath(caminho)] = assinatura
            except Exception:
                log.exception("Falha ao verificar PDF recebido: %s", caminho)
                if os.path.isfile(caminho):
                    self.fila_saida.put(caminho)
                    try:
                        stat = os.stat(caminho)
                    except OSError:
                        log.exception(
                            "Não foi possível registrar o PDF após falha: %s",
                            caminho,
                        )
                    else:
                        with self._lock_processamento:
                            self._vistos[os.path.abspath(caminho)] = (
                                stat.st_size,
                                stat.st_mtime_ns,
                            )
            finally:
                with self._lock_processamento:
                    self._em_processamento.discard(os.path.abspath(caminho))
                log.info("[MON] %s: fim do tratamento", os.path.basename(caminho))

        threading.Thread(
            target=esperar_e_enfileirar, args=(caminho_arquivo,), daemon=True
        ).start()