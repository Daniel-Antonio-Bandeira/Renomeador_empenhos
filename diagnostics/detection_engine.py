"""
Motor de Detecção Multi-Sinal para Separação de Lote
-----------------------------------------------------
Arquitetura: Júri de especialistas com votação ponderada

ATENÇÃO - MÓDULO EXPERIMENTAL, DESCONECTADO DO FLUXO ATUAL:
O import deste módulo está comentado em separador_lote.py - a detecção
usada em produção hoje é a de separador_lote.py (pagina_e_inicio_de_documento
com modos exclusivos "principal"/"AE"/"EC"/"EE"/"EG"), não esta aqui.

A função pagina_e_inicio_de_documento() deste arquivo ainda usa um modo
"anexo" genérico (versão antiga da API, anterior à separação em modos
exclusivos) - NÃO reflete o comportamento atual do programa. Se um dia
for reativar este motor multi-sinal, atualize essa função pros modos
exclusivos atuais antes de religar o import em separador_lote.py.
Use test_engine.py só se estiver trabalhando especificamente nisso.
"""

import re
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Dict, Any, List
import pdfplumber

log = logging.getLogger(__name__)


@dataclass
class DetectionResult:
    """Resultado de um detector individual"""
    is_start: bool
    confidence: float  # 0.0 a 1.0
    evidence: dict  # evidências para debug/auditoria


@dataclass
class DetectionResultAggregated:
    """Resultado agregado do motor"""
    is_start: bool
    confidence: float  # 0.0 a 1.0
    evidence: dict  # evidências de cada detector


class BaseDetector(ABC):
    """Interface base para detectores"""
    
    @abstractmethod
    def detect(self, page, text: str) -> tuple[bool, float, dict]:
        """
        Detecta se a página é início de documento.
        
        Returns:
            tuple: (is_start: bool, confidence: 0.0-1.0, evidence: dict)
        """
        pass


class RegexDetector:
    """Detector baseado em regex no texto extraído"""
    
    def __init__(self, patterns: dict[str, str]):
        """
        patterns: dict com chaves 'empenho_parcela', 'nota_ordem', etc.
        """
        self.patterns = {k: re.compile(v, re.IGNORECASE) for k, v in patterns.items()}
    
    def detect(self, page, text: str) -> tuple[bool, float, dict]:
        if not text or not text.strip():
            return False, 0.0, {"reason": "empty_text"}
        
        evidence = {"matches": {}}
        
        # Verifica padrões principais
        for name, pattern in self.patterns.items():
            match = pattern.search(text)
            evidence["matches"][name] = bool(match)
            if match:
                return True, 0.9, {"matched_pattern": name, "match_text": match.group()[:100]}
        
        # Fallback: regex mais flexível para EMPENHO PARCELA com erros de OCR
        # EMPENHO -> EMPEN[HHOon]{0,2} cobre: EMPENHO, EMPENno, EMPENHo, EMPENho, EMPEN, etc.
        if re.search(r"EMPEN[HHOon]{0,2}\s*PARCELA", text, re.IGNORECASE):
            return True, 0.85, {"matched_pattern": "empenho_parcela_flexivel"}
        
        # Fallback adicional: padrões de OCR corrompido conhecidos
        # ENIPENHO, EMPIENHO, ENPIENHO, etc.
        if re.search(r"ENI[PN]?ENHO\s*PARCELA", text, re.IGNORECASE):
            return True, 0.8, {"matched_pattern": "empenho_parcela_enipenho"}
        if re.search(r"EMPI?ENHO\s*PARCELA", text, re.IGNORECASE):
            return True, 0.8, {"matched_pattern": "empenho_parcela_empi"}
        if re.search(r"ENPENHO\s*PARCELA", text, re.IGNORECASE):
            return True, 0.8, {"matched_pattern": "empenho_parcela_enpenho"}
        
        # NOTA DE ORDEM DE PAGAMENTO
        if re.search(r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO", text, re.IGNORECASE):
            return True, 0.95, {"matched_pattern": "nota_ordem_pagamento"}
        
        return False, 0.0, {"reason": "no_pattern_matched"}


class PosicaoDetector:
    """Detector baseado na posição geométrica das palavras na página"""
    
    def __init__(self):
        # Padrões flexíveis para EMPENHO com erros de OCR comuns
        # Cobre: EMPENHO, EMPENno, EMPENHo, EMPENho, EMPEN, EMPENO, EMPENno, etc.
        # Também cobre variações com inserção/omissão: ENIPENHO, EMPIENHO, ENPIENHO, etc.
        self.padroes_empenho_ocr = [
            re.compile(r"EMPEN[HHOon]{0,2}$", re.IGNORECASE),           # Padrão original
            re.compile(r"ENIPENHO$", re.IGNORECASE),                     # ENIPENHO (caso visto)
            re.compile(r"EMPI?ENHO$", re.IGNORECASE),                    # EMPIENHO, EMPENHO
            re.compile(r"ENPI?ENHO$", re.IGNORECASE),                    # ENPIENHO, ENIPENHO
            re.compile(r"EMP?ENHO$", re.IGNORECASE),                     # EMPENHO, EMPENHO
            re.compile(r"EMPEN?HO$", re.IGNORECASE),                     # EMPENO, EMPENHO
        ]
    
    def detect(self, page, text: str) -> tuple[bool, float, dict]:
        # Se não há página, não podemos usar detecção por posição
        if page is None:
            return False, 0.0, {"reason": "no_page_object"}
        
        try:
            palavras = page.extract_words()
        except Exception as e:
            return False, 0.0, {"error": str(e)}
        
        if not palavras:
            return False, 0.0, {"reason": "no_words_extracted"}
        
        # Procura palavra contendo "PARCEL" (cobre PARCELA, PARCEL, PARCEL T A, etc)
        idx_parcela = next(
            (i for i, p in enumerate(palavras) if "PARCEL" in p["text"].upper()),
            None
        )
        if idx_parcela is None:
            return False, 0.0, {"reason": "PARCEL_not_found"}
        
        parcela_top = palavras[idx_parcela]["top"]
        parcela_bottom = palavras[idx_parcela]["bottom"]
        
        # Verifica múltiplos padrões de EMPENHO com erros de OCR
        for i in range(max(0, idx_parcela - 5), idx_parcela):
            palavra = palavras[i]
            texto_palavra = palavra["text"].upper()
            
            # Testa todos os padrões conhecidos
            for padrao in self.padroes_empenho_ocr:
                if padrao.search(texto_palavra):
                    # Verifica se está na mesma região vertical (mesma linha ou header)
                    if (palavra["top"] <= parcela_bottom and 
                        palavra["bottom"] >= parcela_top):
                        return True, 0.9, {
                            "matched_word": palavra["text"],
                            "matched_pattern": padrao.pattern,
                            "distance_px": abs(palavra["top"] - parcela_top)
                        }
                    # Mesmo se não for exatamente mesma linha, se estiver muito próximo verticalmente
                    if abs(palavra["top"] - parcela_top) < 30:
                        return True, 0.75, {
                            "matched_word": palavra["text"],
                            "matched_pattern": padrao.pattern,
                            "distance_px": abs(palavra["top"] - parcela_top),
                            "note": "near_vertical"
                        }
        
        return False, 0.0, {"reason": "EMPENHO_not_found_near_PARCEL"}


class LayoutDetector:
    """Detector baseado em layout visual (caixas, linhas, logos) - placeholder para futuro"""
    
    def detect(self, page, text: str) -> tuple[bool, float, dict]:
        # Placeholder para implementação futura
        # Poderia detectar: logos, linhas horizontais, caixas, posicionamento de campos
        return False, 0.0, {"reason": "not_implemented"}


class DetectionEngine:
    """Motor de detecção com votação ponderada"""
    
    def __init__(self, weights: dict = None, regex_patterns: dict = None):
        """
        weights: dict com pesos para cada detector
        Ex: {"RegexDetector": 0.4, "PosicaoDetector": 0.4, "LayoutDetector": 0.2}
        regex_patterns: dict com padrões para o RegexDetector
        """
        # Padrões padrão para o RegexDetector
        default_patterns = {
            "empenho_parcela": r"EMPENHO\s*PARCELA",
            "nota_ordem_pagamento": r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO",
        }
        regex_patterns = regex_patterns or {}
        
        self.weights = weights or {
            "RegexDetector": 0.45,
            "PosicaoDetector": 0.45,
            "LayoutDetector": 0.10
        }
        
        self.detectors = {
            "RegexDetector": RegexDetector(patterns={
                "empenho_parcela": r"EMPENHO\s*PARCELA",
                "nota_ordem_pagamento": r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO",
            }),
            "PosicaoDetector": PosicaoDetector(),
            "LayoutDetector": LayoutDetector()
        }
        
        # Normaliza pesos
        total = sum(self.weights.values())
        self.weights = {k: v/total for k, v in self.weights.items()}
    
    def detect(self, page, text: str) -> tuple[bool, float, dict]:
        """
        Detecta se página é início de documento.
        
        Returns:
            tuple: (is_start: bool, confidence: 0.0-1.0, evidence: dict)
        """
        results = {}
        weighted_votes = 0.0
        total_weight = 0.0
        all_evidence = {}
        
        for name, detector in self.detectors.items():
            weight = self.weights.get(name, 0.0)
            if weight <= 0:
                continue
            
            try:
                is_start, confidence, evidence = detector.detect(page, text)
                results[name] = (is_start, confidence, evidence)
                
                # Só conta o peso se o detector conseguiu rodar (não retornou erro de indisponibilidade)
                detector_available = evidence.get("reason") not in ("no_page_object", "not_implemented", "no_words_extracted", "PARCEL_not_found", "EMPENHO_not_found_near_PARCEL", "PARCEL_not_found")
                
                if is_start:
                    weighted_votes += confidence * self.weights[name]
                if detector_available:
                    total_weight += self.weights[name]
                
                all_evidence[name] = evidence
            except Exception as e:
                log.warning(f"Detector {name} falhou: {e}")
                results[name] = (False, 0.0, {"error": str(e)})
        
        # Calcula confiança ponderada
        confidence = weighted_votes / total_weight if total_weight > 0 else 0.0
        is_start = confidence >= 0.65  # threshold configurável
        
        evidence = {
            "detectors": all_evidence,
            "confidence": confidence,
            "threshold": 0.65
        }
        
        return confidence >= 0.65, confidence, evidence


def _create_default_engine():
    """Cria engine padrão com padrões configurados"""
    engine = DetectionEngine()
    # Injeta padrões padrão no RegexDetector
    engine.detectors["RegexDetector"] = RegexDetector(
        patterns={
            "empenho_parcela": r"EMPENHO\s*PARCELA",
            "nota_ordem_pagamento": r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO",
        }
    )
    return engine


# Instância global com configuração padrão
DEFAULT_ENGINE = None


def _init_default_engine():
    global DEFAULT_ENGINE
    DEFAULT_ENGINE = DetectionEngine(
        weights={
            "RegexDetector": 0.45,
            "PosicaoDetector": 0.45,
            "LayoutDetector": 0.10
        }
    )
    # Injeta padrões padrão no RegexDetector
    DEFAULT_ENGINE.detectors["RegexDetector"] = RegexDetector(
        patterns={
            "empenho_parcela": r"EMPENHO\s*PARCELA",
            "nota_ordem_pagamento": r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO",
        }
    )


def pagina_e_inicio_de_documento(texto: str, modo: str = "principal", pagina=None) -> bool:
    """
    Função de compatibilidade com API existente.
    Usa o novo motor de detecção.
    """
    if modo not in ("principal", "anexo"):
        raise ValueError(f"modo inválido: {modo!r}")
    
    if modo == "anexo":
        # Para modo anexo, usa lógica simplificada (regex apenas)
        from config import PADRAO_TITULO_ANULACAO, PADRAO_TITULO_COMPLEMENTACAO
        if re.search(r"ANULA[CÇ][AÃ]O\s*DE\s*EMPENHO", texto, re.IGNORECASE):
            return True
        if re.search(r"COMPLEMENTA[CÇ][AÃ]O\s*DE\s*EMPENHO", texto, re.IGNORECASE):
            return True
        if re.search(
            r"Tipo\s*(?:de\s*Empenho)?\s*:?\s*(?:Estimativo|Global)",
            texto,
            re.IGNORECASE,
        ):
            return True
        return False
    
    # Modo principal: usa engine completo
    if not isinstance(pagina, pdfplumber.page.Page):
        # Fallback para modo legacy se page não for objeto pdfplumber
        if re.search(r"EMPENHO\s*PARCELA", texto, re.IGNORECASE):
            return True
        if re.search(r"NOTA\s*D[EÊÉ]\s*ORDEM\s*D[EÊÉ]\s*PAGAMENTO", texto, re.IGNORECASE):
            return True
        return False
    
    is_start, confidence, evidence = DEFAULT_ENGINE.detect(pagina, texto or "")
    return is_start


_init_default_engine()