import sys
sys.path.insert(0, r'W:\Desktop\Renomeador_empenhos')

import pdfplumber
from detection_engine import DEFAULT_ENGINE

with pdfplumber.open(r'w:/desktop/DOC_0097_157_1526_(1)_2026.pdf') as pdf:
    page = pdf.pages[2]  # página 3 (índice 2)
    text = page.extract_text() or ''
    print('Text sample:', text[:200])
    
    is_start, conf, evidence = DEFAULT_ENGINE.detect(pdf.pages[2], '')
    print(f'is_start: {DEFAULT_ENGINE.detect(pdf.pages[2], "")[0]}')
    print(f'confidence: {DEFAULT_ENGINE.detect(pdf.pages[2], "")[1]}')
    print(f'evidence: {DEFAULT_ENGINE.detect(pdf.pages[2], "")[2]}')