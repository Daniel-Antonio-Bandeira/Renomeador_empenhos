# Renomeador de Empenhos

Ferramenta desktop (Python + Tkinter) que automatiza a renomeacao e anexacao de documentos
de empenho escaneados, desenvolvida para o setor de arquivo da Prefeitura
Municipal de Monte Santo de Minas (MG).

## O problema

O arquivo recebe centenas de PDFs de empenho por dia, escaneados em lote. Cada
scanner nomeia os arquivos de forma generica (DOC_0001.pdf, carimbo de
data/hora, etc.), e a equipe precisava abrir cada PDF manualmente para
identificar o tipo de documento e renomear o arquivo de acordo com o padrao
de arquivamento correto. Esse processo manual limitava o volume de documentos
processados por dia.

## O que o programa faz

1. **Detecta o tipo de documento automaticamente**, lendo o texto da primeira
   pagina do PDF (Empenho Parcela, Extra Orcamentario, Empenho Estimativo/Global,
   Anulacao de Empenho, Complementacao de Empenho).
2. **Extrai os campos relevantes** (ficha, numero do empenho, parcela, ano) via
   expressoes regulares ajustadas ao layout real dos documentos da prefeitura.
3. **Lida com scans problematicos**: quando o texto embutido no PDF vem
   corrompido (comum em OCR malfeito de impressora), o programa usa fallbacks
   baseados na *posicao* das palavras na pagina (nao so no texto extraido) para
   tentar recuperar o dado com confianca, incluindo um fallback opcional via
   OCR (Tesseract) recortando so a regiao da pagina onde o dado deveria estar.
4. **Mostra uma tela de confirmacao** antes de renomear - a extracao automatica
   nunca e cega: o usuario sempre revisa e pode corrigir antes de salvar.
5. **Modo de monitoramento de pasta**: pode vigiar uma pasta continuamente e
   processar automaticamente qualquer PDF novo que aparecer (com ou sem
   confirmacao manual, dependendo do modo escolhido). Arquivos processados em
   lote entram numa fila e sao tratados um de cada vez, evitando condicao de
   corrida entre arquivos que chegam juntos.
6. **Calculadora de divisao de pastas fisicas**: dado um conjunto de PDFs ja
   renomeados, calcula onde cortar para formar pastas fisicas de arquivo
   (por numero de folhas), sem nunca dividir um documento no meio, respeitando
   a ordem real de digitalizacao de cada tipo de documento.
7. **Anexacao de documentos AEXX (AE, EC, etc.)**: Anexa documentos de anulacao
   (AE), complementacao (EC), etc. ao final dos documentos correspondentes,
   localizando-os por **ficha** e **empenho** extraidos do proprio documento AE/EC.
   Os arquivos originais sao preservados e o resultado e salvo em uma pasta de
   saida separada com versionamento automatico (_anexado, _v2, _v3...).

## Resultado

Reduziu o processamento manual de documentos de aproximadamente 100 para 400
documentos por dia.


## Estrutura do projeto

`
renomeador_empenhos/
├── main.py
├── config.py
├── detection_engine.py
├── extracao.py
├── nomeacao.py
├── pastas_fisicas.py
├── monitoramento.py
├── interface.py
├── anexacao_ae.py
├── anexar_documentos.py
├── contador_minuta.py
├── diagnostico_separador.py
├── utils/arquivo.py
├── utils/__init__.py
├── main.py
├── config.py
├── extracao.py
├── nomeacao.py
├── pastas_fisicas.py
├── monitoramento.py
├── interface.py
├── anexacao_ae.py
├── anexar_documentos.py
├── contador_minuta.py
├── diagnostico_separador.py
├── detection_engine.py
├── requirements.txt
├── .env.example
├── LICENSE
└── README.md
`

O nucleo de regras de negocio (config, extracao, nomeacao, pastas_fisicas,
detection_engine, anexacao_ae, anexar_documentos) nao depende de interface
grafica — so interface.py importa tkinter, o que facilita testar a logica
isoladamente ou trocar a camada de interface no futuro.

## Como rodar

`ash
# 1. Instale as dependencias
pip install -r requirements.txt

# 2. Opcional: configure o Tesseract-OCR (para fallback OCR em scans corrompidos)
# Baixe em: https://github.com/tesseract-ocr/tesseract
# Se nao estiver no PATH do sistema, defina o caminho via variavel de ambiente:

# Windows (PowerShell)
\ = " C:\\Caminho\Para\tesseract.exe\n
