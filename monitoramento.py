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
from config import PADRAO_ARQUIVO_JA_PROCESSADO
from separador_lote import agrupar_paginas_por_documento, separar_pdf_em_documentos

log = logging.getLogger(__name__)


# Quantas rodadas de "esperar o arquivo ficar livre" (cada uma leva ~15s
# no pior caso, ver aguardar_arquivo_livre) antes de desistir e mandar o
# arquivo pra revisão manual. 8 rodadas = ~2 minutos.
TENTATIVAS_ESTABILIDADE = 8

# Quanto tempo (segundos) uma marca de "arquivo gerado pelo separador"
# continua valendo. Passado isso, a marca é considerada velha e descartada
# - senão ela poderia "engolir" um arquivo novo do scanner que por acaso
# tenha o mesmo nome (ex: DOC_0050.pdf).
VALIDADE_MARCA_IGNORAR_S = 30


def arquivo_esta_estavel(caminho, checagens=3, intervalo=0.5, tempo_max=120):
    """
    Espera o tamanho do arquivo parar de mudar E o arquivo estar livre para escrita.
    Evita ler um PDF que o scanner ainda está gravando.

    tempo_max evita ficar preso pra sempre num arquivo que nunca estabiliza
    (ex: tamanho 0 eternamente).
    """
    inicio = time.monotonic()
    tamanho_anterior = -1
    estavel_desde = 0
    while estavel_desde < checagens:
        if time.monotonic() - inicio > tempo_max:
            log.warning("Arquivo não estabilizou em %ss: %s", tempo_max, caminho)
            return False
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
    try:
        grupos = agrupar_paginas_por_documento(caminho, modo=modo)
    except Exception:
        # Não deu pra nem checar. ANTES: seguia pro fluxo normal e um lote
        # inteiro podia ser renomeado como se fosse UM documento. AGORA:
        # vai pra fila COM motivo de revisão, pra nunca renomear
        # automaticamente um arquivo que não conseguimos verificar.
        log.exception("Não foi possível verificar se o PDF é um lote: %s", caminho)
        vigia._marcar_motivo_revisao(
            caminho, "não foi possível verificar se é um lote (erro ao ler o PDF)"
        )
        fila_saida.put(caminho)
        return True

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
    gerados = separar_pdf_em_documentos(caminho, pasta, modo=modo, remover_original=True)

    for caminho_gerado in gerados:
        vigia._marcar_para_ignorar(caminho_gerado)
        fila_saida.put(caminho_gerado)

    return True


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
        self._ignorar = {}  # caminho_abs -> instante (monotonic) em que foi marcado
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
            self._ignorar[os.path.abspath(caminho)] = time.monotonic()

    def _deve_ignorar(self, caminho):
        """
        True só se o caminho foi marcado pelo separador HÁ POUCO TEMPO.
        Marcas velhas são descartadas: antes, uma marca que nunca era
        consumida (porque o arquivo já tinha sido renomeado quando o
        evento do watchdog chegou) ficava pra sempre e fazia o programa
        ignorar um arquivo NOVO do scanner com o mesmo nome (ex: DOC_0050.pdf).
        """
        caminho_abs = os.path.abspath(caminho)
        agora = time.monotonic()
        with self._lock_ignorar:
            # limpa marcas vencidas
            vencidas = [
                c for c, t in self._ignorar.items()
                if agora - t > VALIDADE_MARCA_IGNORAR_S
            ]
            for c in vencidas:
                del self._ignorar[c]

            if caminho_abs in self._ignorar:
                del self._ignorar[caminho_abs]
                return True
        return False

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
        if PADRAO_ARQUIVO_JA_PROCESSADO.match(nome_arquivo):
            return  # já é um nome que o programa mesmo gerou, ignora
        caminho_abs = os.path.abspath(caminho_arquivo)
        with self._lock_processamento:
            if caminho_abs in self._em_processamento:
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
                log.info("Arquivo novo detectado: %s", caminho)

                # Tenta várias vezes antes de desistir (lote grande pode
                # demorar a ser gravado, antivírus pode segurar o arquivo).
                estavel = False
                for tentativa in range(1, TENTATIVAS_ESTABILIDADE + 1):
                    if not os.path.exists(caminho):
                        # sumiu (foi renomeado/movido por outro fluxo) - nada a fazer
                        log.info("Arquivo não existe mais, ignorando: %s", caminho)
                        return
                    if arquivo_esta_estavel(caminho):
                        estavel = True
                        break
                    log.warning(
                        "Arquivo ainda não estável (rodada %s/%s): %s",
                        tentativa, TENTATIVAS_ESTABILIDADE, caminho,
                    )

                if not estavel:
                    # NÃO desiste em silêncio: manda pra revisão manual.
                    log.error("Arquivo nunca ficou estável, enviando pra revisão: %s", caminho)
                    if os.path.isfile(caminho):
                        self._marcar_motivo_revisao(
                            caminho,
                            "arquivo não ficou disponível pra leitura "
                            "(scanner/antivírus ainda segurando); tente de novo",
                        )
                        self.fila_saida.put(caminho)
                    return

                if not os.path.isfile(caminho):
                    log.info("Arquivo sumiu após estabilizar: %s", caminho)
                    return

                stat = os.stat(caminho)
                assinatura = (stat.st_size, stat.st_mtime_ns)
                with self._lock_processamento:
                    if self._vistos.get(os.path.abspath(caminho)) == assinatura:
                        log.info("Arquivo já visto (mesmo tamanho/data), ignorando: %s", caminho)
                        return

                if self._deve_ignorar(caminho):
                    log.info("Arquivo gerado pelo separador (marca válida), ignorando: %s", caminho)
                    with self._lock_processamento:
                        self._vistos[os.path.abspath(caminho)] = assinatura
                    return
                if _separar_se_for_lote(
                    caminho, self.fila_saida, self, modo=self.modo_lote
                ):
                    with self._lock_processamento:
                        self._vistos[os.path.abspath(caminho)] = assinatura
                    return  # já colocou cada documento gerado na fila

                self.fila_saida.put(caminho)
                with self._lock_processamento:
                    self._vistos[os.path.abspath(caminho)] = assinatura
            except Exception:
                log.exception("Falha ao verificar PDF recebido: %s", caminho)
                if os.path.isfile(caminho):
                    # ANTES: ia pra fila sem aviso e um lote que falhou ao
                    # separar podia ser renomeado como documento único.
                    self._marcar_motivo_revisao(
                        caminho, "falha ao separar/verificar o PDF (veja o log)"
                    )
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

        threading.Thread(
            target=esperar_e_enfileirar, args=(caminho_arquivo,), daemon=True
        ).start()