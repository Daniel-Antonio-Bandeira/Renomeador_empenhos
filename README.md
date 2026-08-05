# Renomeador de Empenhos

Ferramenta desktop (Python + Tkinter) que automatiza a renomeação de documentos
de empenho escaneados, desenvolvida para o setor de arquivo da Prefeitura
Municipal de Monte Santo de Minas (MG).

## O problema

O arquivo recebe centenas de PDFs de empenho por dia, escaneados em lote. Cada
scanner nomeia os arquivos de forma genérica (`DOC_0001.pdf`, carimbo de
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
4. **Mostra uma tela de confirmação** antes de renomear — a extração automática
   nunca é "cega": o usuário sempre revisa e pode corrigir antes de salvar.
5. **Modo de monitoramento de pasta**: pode vigiar uma pasta continuamente e
   processar automaticamente qualquer PDF novo que aparecer (com ou sem
   confirmação manual, dependendo do modo escolhido). Arquivos processados em
   lote entram numa fila e são tratados um de cada vez, evitando condição de
   corrida entre arquivos que chegam juntos.
6. **Calculadora de divisão de pastas físicas**: dado um conjunto de PDFs já
   renomeados, calcula onde cortar para formar pastas físicas de arquivo
   (por número de folhas), sem nunca dividir um documento no meio, respeitando
   a ordem real de digitalização de cada tipo de documento.

## Resultado

Reduziu o processamento manual de documentos de aproximadamente 100 para 400
documentos por dia.

## Estrutura do projeto

```
renomeador_empenhos/
├── main.py              # ponto de entrada
├── config.py             # padrões regex, tipos de documento, rótulos
├── extracao.py           # detecção de tipo e extração de campos (+ fallbacks de OCR/posição)
├── nomeacao.py            # montagem do nome final do arquivo
├── pastas_fisicas.py      # calculadora de divisão de pastas físicas
├── monitoramento.py       # vigia de pasta (modo automático)
└── interface.py           # interface gráfica (Tkinter)
```

O núcleo de regras de negócio (`config`, `extracao`, `nomeacao`, `pastas_fisicas`)
não depende de interface gráfica — só `interface.py` importa `tkinter`, o que
facilita testar a lógica isoladamente ou trocar a camada de interface no futuro.

## Como rodar

```bash
pip install pdfplumber watchdog
# opcional, para o fallback de OCR em scans corrompidos:
pip install pytesseract
```

Se for usar o fallback de OCR, instale o [Tesseract-OCR](https://github.com/tesseract-ocr/tesseract)
separadamente e, se ele não estiver no PATH do sistema, defina o caminho via
variável de ambiente:

```bash
# Windows (PowerShell)
$env:TESSERACT_CMD = "C:\Caminho\Para\tesseract.exe"

# Linux/Mac
export TESSERACT_CMD="/usr/bin/tesseract"
```

Depois:

```bash
python main.py
```

## Stack

Python, Tkinter, pdfplumber, watchdog, pytesseract (opcional), expressões
regulares.

## Nota sobre os dados

Este repositório não contém nenhum documento real da prefeitura. Todos os
exemplos de nomes de arquivo na documentação do código são fictícios/genéricos.
