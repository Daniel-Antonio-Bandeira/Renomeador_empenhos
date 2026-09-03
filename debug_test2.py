import pdfplumber
import re

# Test the pattern directly
test_strings = ["EMPENHO", "EMPENno", "EMPENHo", "EMPENho", "EMPEN", "EMPENO", "EMPENno"]
padrao = re.compile(r"EMPEN[HHOon]{0,2}$", re.IGNORECASE)

for s in test_strings:
    match = padrao.search(s.upper())
    print(f"'{s}' -> {'MATCH' if match else 'NO MATCH'} (match: {match.group() if match else 'None'})")

# Test actual PDF
import pdfplumber
with pdfplumber.open(r'w:/desktop/DOC_0097_157_1526_(1)_2026.pdf') as pdf:
    pagina = pdf.pages[2]  # página 3 (índice 2)
    palavras = pagina.extract_words()
    
    # Find PARCEL
    idx_parcela = next(
        (i for i, p in enumerate(palavras) if 'PARCEL' in p['text'].upper()),
        None
    )
    print(f'idx_parcela: {idx_parcela}')
    if idx_parcela is not None:
        print(f'  palavra: {palavras[idx_parcela]}')
    
    # Check for EMPENHO variations nearby
    if idx_parcela is not None:
        idx = idx_parcela
        parcela_top = palavras[idx]['top']
        parcela_bottom = palavras[idx]['bottom']
        
        padrao = re.compile(r"EMPEN[HHOon]{0,2}$", re.IGNORECASE)
        
        for i in range(max(0, idx - 5), idx):
            p = palavras[i]
            texto = p['text'].upper()
            match = padrao.search(texto)
            if match:
                print(f'  MATCH idx {i}: text="{p["text"]}" top={p["top"]:.1f} match={match.group()}')
            else:
                print(f'  NO MATCH idx {i}: text="{p["text"]}"')