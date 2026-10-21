# Renomeador de Empenhos

Ferramenta desktop (Python + Tkinter) que automatiza a renomeação e anexação de documentos
de empenho escaneados, desenvolvida para o setor de arquivo da Prefeitura
Municipal de Monte Santo de Minas (MG).

## O problema

O arquivo recebe centenas de PDFs de empenho por dia, escaneados em lote. Cada
scanner nomeia os arquivos de forma genérica (DOC_0001.pdf, carimbo de
data/hora, etc.), e a equipe precisava abrir cada PDF manualmente para
identificar o tipo de documento e renomear o arquivo de acordo com o padrão
de arquivamento correto. Esse processo manual limitava o volume de documentos
processados por dia.

## O que o programa faz

1. **Detecta o tipo de documento automaticamente**, lendo o texto da primeira
   página do PDF (Empenho Parcela, Extra Orçamentário, Empenho Estimativo/Global,
   Anulação de Empenho, Complementação de Empenho).
2. **Extrai os campos relevantes** (ficha, número do empenho, parcela, ano) via
   expressões regulares ajustadas ao layout real dos documentos da prefeitura.
3. **Lida com scans problemáticos**: quando o texto embutido no PDF vem
   corrompido (comum em OCR malfeito de impressora), o programa usa fallbacks
   baseados na *posição* das palavras na página (não só no texto extraído) para
   tentar recuperar o dado com confiança, incluindo um fallback opcional via
   OCR (Tesseract) recortando só a região da página onde o dado deveria estar.
4. **Mostra uma tela de confirmação** antes de renomear - a extração automática
   nunca é cega: o usuário sempre revisa e pode corrigir antes de salvar.
5. **Separador de lote**: PDFs escaneados no ADF com vários documentos
   empilhados são separados automaticamente em arquivos individuais antes de
   entrar no fluxo normal de renomeação, usando modos exclusivos
   ("Lote Principal", ou o tipo âncora do lote de anexos: AE/EE/EG/EC).
6. **Modo de monitoramento de pasta**: pode vigiar uma pasta continuamente e
   processar automaticamente qualquer PDF novo que aparecer (com ou sem
   confirmação manual, dependendo do modo escolhido). Arquivos processados em
   lote entram numa fila e são tratados um de cada vez, evitando condição de
   corrida entre arquivos que chegam juntos. PDFs com várias páginas sem
   cortes detectados são encaminhados para revisão, em vez de serem renomeados
   automaticamente como se a detecção fosse certa.
7. **Calculadora de divisão de pastas físicas**: dado um conjunto de PDFs já
   renomeados, calcula onde cortar para formar pastas físicas de arquivo
   (por número de folhas), sem nunca dividir um documento no meio, respeitando
   a ordem real de digitalização de cada tipo de documento.
8. **Anexação de documentos AE**: anexa documentos de anulação ao final dos
   documentos correspondentes, localizando-os por **ficha** e **empenho**
   extraídos da própria AE. Os arquivos originais são preservados e o resultado
   é salvo em uma pasta de saída separada com versionamento automático
   (_v2, _v3...). A interface atual aceita arquivos AE; anexação de EC não está
   implementada.

## Resultado

Reduziu o processamento manual de documentos de aproximadamente 100 para 400
documentos por dia.

## Estrutura do projeto

```
renomeador_empenhos/
├── main.py                    # ponto de entrada
├── config.py                  # padrões regex, TIPOS_DOCUMENTO, constantes
├── extracao.py                # detecção de tipo + extração de campos (com fallback de OCR/posição)
├── nomeacao.py                # montagem do nome final do arquivo
├── separador_lote.py          # separa PDFs de lote (ADF) em documentos individuais
├── contador_minuta.py         # mantém a sequência de minuta (DOC_XXXX) entre execuções
├── pastas_fisicas.py          # calculadora de divisão de pastas físicas
├── monitoramento.py           # vigia de pasta (modo automático)
├── anexacao_ae.py             # anexação em lote de AE ao DOC correspondente
├── interface.py               # classe App - única camada que depende de tkinter
├── detection_engine.py        # motor de detecção multi-sinal - EXPERIMENTAL, desconectado hoje
├── diagnostico_separador.py   # script de diagnóstico local (separador de lote)
├── diagnostico_ae.py          # script de diagnóstico local (extração de AE)
├── diagnostico_tesseract.py   # script de diagnóstico local (instalação do Tesseract)
├── debug_test2.py             # script de debug local (padrão OCR de "EMPENHO")
├── test_check.py              # teste manual rápido do separador de lote
├── test_engine.py             # teste manual rápido do detection_engine (experimental)
├── utils/
│   ├── __init__.py
│   └── arquivo.py             # renomear/remover com retry, checagem de arquivo livre
├── requirements.txt
├── .env.example
├── LICENSE
└── README.md
```

O núcleo de regras de negócio (config, extracao, nomeacao, separador_lote,
contador_minuta, pastas_fisicas, monitoramento, anexacao_ae) não depende de
interface gráfica — só `interface.py` importa tkinter, o que facilita testar
a lógica isoladamente ou trocar a camada de interface no futuro.
`detection_engine.py` é uma segunda tentativa (multi-sinal, com votação
ponderada) de resolver a mesma detecção que `separador_lote.py` já resolve em
produção; hoje está desconectada (import comentado) e serve só de referência
para uma eventual evolução futura.

## Como rodar

```bash
# 1. Instale as dependências
pip install -r requirements.txt

# 2. Opcional: configure o Tesseract-OCR (fallback de OCR para scans corrompidos)
# Baixe em: https://github.com/tesseract-ocr/tesseract
# Se não estiver no PATH do sistema, informe o caminho do executável via
# variável de ambiente TESSERACT_CMD (ou no arquivo .env, veja .env.example).

# Windows (PowerShell)
$env:TESSERACT_CMD = "C:\Caminho\Para\tesseract.exe"

# Linux/macOS
export TESSERACT_CMD=/usr/bin/tesseract

# 3. Rode o programa
python main.py
```

Para conferir se o Tesseract está instalado e funcionando corretamente antes
de rodar o programa principal, use:

```bash
python diagnostico_tesseract.py
```
