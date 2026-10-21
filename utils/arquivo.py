import os
import time
import errno
import logging

log = logging.getLogger(__name__)

def aguardar_arquivo_livre(caminho, max_tentativas=10, intervalo_inicial=0.2, intervalo_max=2.0):
    """
    Tenta abrir o arquivo em modo exclusivo (r+b) para confirmar que não está travado.
    Retry com backoff exponencial. Também tolera o arquivo ainda não existir
    (ex: scanner grava em nome temporário e renomeia depois).
    """
    intervalo = intervalo_inicial
    for tentativa in range(1, max_tentativas + 1):
        try:
            with open(caminho, 'r+b') as f:
                pass
            if tentativa > 1:
                log.debug(f"Arquivo liberado após {tentativa} tentativas: {caminho}")
            return True
        except OSError as e:
            travado = getattr(e, 'winerror', None) == 32 or e.errno in (errno.EACCES, errno.EBUSY)
            nao_existe = e.errno == errno.ENOENT

            if travado or nao_existe:
                if tentativa == max_tentativas:
                    motivo = "não encontrado" if nao_existe else "travado"
                    log.warning(f"Timeout aguardando arquivo ({motivo}): {caminho} ({max_tentativas} tentativas)")
                    return False
                log.debug(f"Tentativa {tentativa}/{max_tentativas}: arquivo {'ausente' if nao_existe else 'travado'}, aguardando {intervalo:.1f}s...")
                time.sleep(intervalo)
                intervalo = min(intervalo * 1.5, intervalo_max)
            else:
                raise
    return False


def renomear_com_retry(
    origem,
    destino,
    max_tentativas=10,
    intervalo_inicial=0.2,
    intervalo_max=2.0,
    substituir=False,
):
    """Renomeia com retry para WinError 32 / arquivo em uso.

    Quando ``substituir`` é verdadeiro, substitui atomicamente um destino
    existente. O padrão mantém o comportamento seguro de nunca sobrescrever.
    """
    if not aguardar_arquivo_livre(origem, max_tentativas, intervalo_inicial, intervalo_max):
        return False
    if os.path.exists(destino):
        if not aguardar_arquivo_livre(destino, max_tentativas, intervalo_inicial, intervalo_max):
            return False
    intervalo = intervalo_inicial
    for tentativa in range(1, max_tentativas + 1):
        try:
            if substituir:
                os.replace(origem, destino)
            else:
                os.rename(origem, destino)
            if tentativa > 1:
                log.debug(f"Renomeado após {tentativa} tentativas: {origem} -> {destino}")
            return True
        except OSError as e:
            if getattr(e, 'winerror', None) == 32 or e.errno in (errno.EACCES, errno.EBUSY):
                if tentativa == max_tentativas:
                    log.error(f"Falha ao renomear após {max_tentativas} tentativas: {origem} -> {destino}: {e}")
                    return False
                log.debug(f"Tentativa {tentativa}/{max_tentativas}: renomear falhou (travado), aguardando...")
                time.sleep(intervalo)
                intervalo = min(intervalo * 1.5, 2.0)
            else:
                raise
    return False


def remover_com_retry(caminho, max_tentativas=10, intervalo_inicial=0.2, intervalo_max=2.0):
    """Remove arquivo com retry para WinError 32."""
    if not aguardar_arquivo_livre(caminho, max_tentativas, intervalo_inicial, intervalo_max):
        return False
    intervalo = 0.2
    for tentativa in range(1, max_tentativas + 1):
        try:
            os.remove(caminho)
            if tentativa > 1:
                log.debug(f"Removido após {tentativa} tentativas: {caminho}")
            return True
        except OSError as e:
            if getattr(e, 'winerror', None) == 32 or e.errno in (errno.EACCES, errno.EBUSY):
                if tentativa == max_tentativas:
                    log.error(f"Falha ao remover após {max_tentativas} tentativas: {caminho}: {e}")
                    return False
                time.sleep(intervalo)
                intervalo = min(intervalo * 1.5, 2.0)
            else:
                raise
    return False