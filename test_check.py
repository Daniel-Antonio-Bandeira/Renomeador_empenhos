import sys
sys.path.insert(0, r'W:\Desktop\Renomeador_empenhos')

from separador_lote import pagina_e_inicio_de_documento
import pdfplumber

with pdfplumber.open(r'w:/desktop/DOC_0097_157_1526_(1)_2026.pdf') as pdf:
    for i, p in enumerate(pdf.pages):
        t = p.extract_text() or ''
        r = pagina_e_inicio_de_documento(t, 'principal', p)
        print(f'Página {i+1}: {"INICIO" if r else "continuação"}')