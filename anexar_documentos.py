"""
Módulo para anexar documentos AEXX (AE, EC, etc.) a documentos já escaneados.
--------------------------------------------------------------
Funcionalidade:
- Extrai ficha e empenho de documentos AEXX (AE, EC, etc.)
- Busca documento alvo na pasta por ficha + empenho
- Anexa o documento AEXX ao final do documento alvo
- Salva na pasta de saída com nome _anexado (com versionamento _v2, _v3...)
"""

import os
import re
import shutil
from pathlib import Path
from typing import Optional, Tuple, Dict, Optional

from pypdf import PdfReader, PdfWriter

from config import (
    TIPOS_DOCUMENTO,
    TIPOS_COM_FALLBACK_OCR_NUMERO,
)
from extracao import extrair_dados
from utils.arquivo import renomear_com_retry

# ============================================================
# EXTRAÇÃO DE CAMPOS DE DOCUMENTOS AEXX (AE, EC, etc.)
# ============================================================

def extrair_campos_anexo(caminho_pdf: str) -> Tuple[Optional[str], Optional[str], str]:
    """
    Extrai ficha e empenho de um documento AEXX (AE, EC, etc.).
    
    Returns:
        Tuple (ficha, empenho, tipo_documento) ou (None, None, tipo) se não encontrar.
    """
    try:
        tipo, dados, divergencias, texto = extrair_dados(caminho_pdf)
    except Exception as e:
        print(f"Erro ao extrair dados de {caminho_pdf}: {e}")
        return None, None, ""
    
    # Para documentos AE/EC, os campos ficha e empenho estão nos dados extraídos
    ficha = dados.get("ficha", "").strip()
    empenho = dados.get("empenho", "").strip()
    tipo = detectar_tipo_documento_anexo(caminho_pdf)
    
    # Remove zeros à esquerda
    if empenho:
        empenho = str(int(empenho))
    if ficha:
        ficha = str(int(ficha))
    
    return ficha if ficha else None, empenho if empenho else None, tipo


def detectar_tipo_documento_anexo(caminho_pdf: str) -> str:
    """Detecta se é AE, EC, ou outro tipo de anexo."""
    try:
        with open(caminho_pdf, "rb") as f:
            import pdfplumber
            with pdfplumber.open(caminho_pdf) as pdf:
                texto = pdf.pages[0].extract_text() or ""
        if re.search(r"ANULA[CÇ][AÃ]O\s*DE\s*EMPENHO", texto, re.IGNORECASE):
            return "anulacao_empenho"
        if re.search(r"COMPLEMENTA[CÇ][AÃ]O\s*DE\s*EMPENHO", texto, re.IGNORECASE):
            return "complementacao_empenho"
    except Exception:
        pass
    return ""


# ============================================================
# BUSCA DE DOCUMENTO ALVO
# ============================================================

def extrair_ficha_empenho_para_busca(caminho_pdf: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Extrai ficha e empenho de um documento já processado (DOC_XXXX_FICHA_EMPENHO_PARCELA_ANO.pdf).
    Usado para encontrar o documento alvo correspondente.
    """
    nome = Path(caminho_pdf).name
    # Padrão: DOC_XXXX_FICHA_EMPENHO_PARCELA_ANO.pdf ou DOC_XXXX_NUMERO_ANO.pdf
    # Extrai ficha e empenho do nome do arquivo
    match = re.search(r"DOC_\d+_(\d+)_(\d+)_\(\d+\)_\d{4}\.pdf$", Path(caminho_pdf).name, re.IGNORECASE)
    if match:
        return match.group(1), match.group(2)
    
    # Fallback para extra_orcamentario: DOC_XXXX_NUMERO_ANO.pdf
    match = re.search(r"DOC_\d+_(\d+)_(\d{4})\.pdf$", Path(caminho_pdf).name, re.IGNORECASE)
    if match:
        # Para extra_orcamentario, não tem ficha, só número/ano
        return None, match.group(1)
    
    return None, None


def extrair_ficha_empenho_arquivo(caminho_pdf: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Extrai ficha e empenho de um arquivo PDF já processado (DOC_XXXX...).
    Usa o nome do arquivo se já processado, senão tenta extrair do conteúdo.
    """
    # Primeiro tenta pelo nome do arquivo (mais rápido)
    ficha, empenho = extrair_ficha_empenho_do_nome(caminho_pdf)
    if ficha and empenho:
        return ficha, empenho
    
    # Fallback: extrai do conteúdo do PDF
    try:
        tipo, dados, _, _ = extrair_dados_com_ficha_empenho(caminho_pdf)
        if dados.get("ficha") and dados.get("empenho"):
            return str(int(dados["ficha"])), str(int(dados["empenho"]))
    except Exception:
        pass
    return None, None


def extrair_ficha_empenho_do_nome(caminho_pdf: str) -> Tuple[Optional[str], Optional[str]]:
    """Extrai ficha e empenho do nome do arquivo (padrão DOC_XXXX_FICHA_EMPENHO...)."""
    from pathlib import Path
    nome = Path(caminho_pdf).name
    match = re.search(r"DOC_\d+_(\d+)_(\d+)_\(\d+\)_\d{4}\.pdf$", Path(caminho_pdf).name, re.IGNORECASE)
    if match:
        return match.group(1), match.group(2)
    return None, None


# ============================================================
# BUSCA DE DOCUMENTO ALVO
# ============================================================

def buscar_documento_alvo(pasta_alvos: str, ficha: str, empenho: str) -> Optional[str]:
    """
    Busca recursivamente na pasta por um documento que tenha a mesma ficha e empenho.
    Retorna o caminho do arquivo encontrado ou None.
    """
    pasta = Path(pasta_alvos)
    if not pasta.exists():
        return None
    
    for arquivo in pasta.rglob("*.pdf"):
        # Pula arquivos temporários
        if arquivo.name.startswith(".tmp_") or arquivo.name.startswith("~$"):
            continue
        
        # Tenta extrair ficha e empenho do arquivo
        ficha_arq, empenho_arq = extrair_ficha_empenho_arquivo(str(arquivo))
        
        if ficha_arq and empenho_arq:
            if ficha_arq == ficha and empenho_arq == empenho:
                return str(arquivo)
    
    return None


# ============================================================
# ANEXAR PDF
# ============================================================

def anexar_pdf_ao_final(caminho_alvo: str, caminho_anexo: str, caminho_saida: str) -> bool:
    """
    Anexa o PDF 'anexo' ao final do PDF 'alvo' e salva em 'saida'.
    Retorna True se sucesso, False caso contrário.
    """
    try:
        reader_alvo = PdfReader(caminho_alvo)
        reader_anexo = PdfReader(caminho_anexo)
        writer = PdfWriter()
        
        # Adiciona páginas do documento alvo
        for page in reader_alvo.pages:
            writer.add_page(page)
        
        # Adiciona páginas do anexo
        for page in reader_anexo.pages:
            writer.add_page(page)
        
        # Salva
        with open(caminho_saida, "wb") as f:
            PdfWriter().write = writer.write  # type: ignore
            writer.write(caminho_saida)
        
        return True
    except Exception as e:
        print(f"Erro ao anexar PDF: {e}")
        return False


def gerar_nome_saida(caminho_alvo: str, pasta_saida: str) -> str:
    """
    Gera nome do arquivo de saída: DOC_XXXX_FICHA_EMPENHO_PARCELA_ANO_anexado.pdf
    Com versionamento _v2, _v3 se já existir.
    """
    nome_original = Path(caminho_alvo).name
    # Remove .pdf e adiciona _anexado
    base = Path(caminho_alvo).stem
    nome_base = f"{base}_anexado"
    
    pasta_saida_path = Path(pasta_saida)
    pasta_saida.mkdir(parents=True, exist_ok=True)
    
    contador = 1
    nome_final = f"{base}_anexado.pdf"
    caminho_saida = Path(pasta_saida) / f"{base}_anexado.pdf"
    
    while Path(caminho_saida).exists():
        # Se já existe, incrementa versão
        nome_final = f"{base}_anexado_v{contador}"
        caminho_saida = Path(pasta_saida) / f"{nome_final}.pdf"
        contador += 1
    
    return str(caminho_saida)


# ============================================================
# FUNÇÃO PRINCIPAL - ORQUESTRAÇÃO
# ============================================================

def processar_anexo(
    caminho_anexo: str,
    pasta_alvos: str,
    pasta_saida: str,
) -> Tuple[bool, str]:
    """
    Processa a anexação de um documento AEXX a seu documento correspondente.
    
    Args:
        caminho_anexo: Caminho do PDF AEXX (AE, EC, etc.)
        pasta_alvos: Pasta onde buscar o documento alvo
        pasta_saida: Pasta onde salvar o resultado
        
    Returns:
        (sucesso: bool, mensagem: str)
    """
    # 1. Extrai ficha e empenho do documento AEXX
    ficha, empenho, tipo = extrair_campos_anexo(caminho_anexo)
    
    if not ficha or not empenho:
        return False, f"Não foi possível extrair ficha/empenho do documento anexo. Ficha: {ficha}, Empenho: {empenho}"
    
    print(f"[INFO] Anexando documento tipo {tipo}: Ficha={ficha}, Empenho={empenho}")
    
    # 2. Busca documento alvo na pasta
    caminho_alvo = buscar_documento_alvo(pasta_alvos, ficha, empenho)
    
    if not caminho_alvo:
        return False, f"Documento alvo não encontrado para Ficha={ficha}, Empenho={empenho} na pasta {pasta_alvos}"
    
    print(f"[OK] Documento alvo encontrado: {Path(caminho_alvo).name}")
    
    # 3. Define caminho de saída
    caminho_saida = gerar_nome_saida(caminho_alvo, pasta_saida)
    
    # 3. Anexa PDF
    if not anexar_pdf_ao_final(caminho_alvo, caminho_anexo, caminho_saida):
        return False, "Erro ao anexar PDF"
    
    print(f"[OK] Anexo salvo em: {caminho_saida}")
    return True, f"Sucesso! Arquivo salvo em: {caminho_saida}"


# ============================================================
# FUNÇÕES AUXILIARES PARA EXTRAÇÃO DE TEXTO
# ============================================================

def extrair_texto_primeira_pagina(caminho_pdf: str) -> str:
    """Extrai texto da primeira página do PDF."""
    import pdfplumber
    with pdfplumber.open(caminho_pdf) as pdf:
        return pdf.pages[0].extract_text() or ""