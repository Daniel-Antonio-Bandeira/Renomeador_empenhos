# Renomeador de Empenhos

Ferramenta desktop (Python + Tkinter) e web (Flask) que automatiza a renomeação e anexação de documentos de empenho escaneados, desenvolvida para o setor de arquivo da Prefeitura Municipal de Monte Santo de Minas (MG).

## O problema

O arquivo recebe centenas de PDFs de empenho por dia, escaneados em lote. Cada scanner nomeia os arquivos de forma genérica (`DOC_0001.pdf`, carimbo de data/hora, etc.), e a equipe precisava abrir cada PDF manualmente para identificar o tipo de documento e renomear o arquivo de acordo com o padrão de arquivamento correto. Esse processo manual limitava o volume de documentos processados por dia.

## O que o programa faz

1. **Detecta o tipo de documento automaticamente**, lendo o texto da primeira página do PDF (Empenho Parcela, Extra Orçamentário, Empenho Estimativo/Global, Anulação de Empenho, Complementação de Empenho).
2. **Extrai os campos relevantes** (ficha, número do empenho, parcela, ano) via expressões regulares ajustadas ao layout real dos documentos da prefeitura.
3. **Lida com scans problemáticos**: quando o texto embutido no PDF vem corrompido (comum em OCR malfeito de impressora), o programa usa fallbacks baseados na *posição* das palavras na página (não só no texto extraído) para tentar recuperar o dado com confiança, incluindo um fallback opcional via OCR (Tesseract) recortando só a região da página onde o dado deveria estar.
4. **Mostra uma tela de confirmação** antes de renomear: a extração automática nunca é cega, o usuário sempre revisa e pode corrigir antes de salvar.
5. **Separador de lote**: PDFs escaneados no ADF com vários documentos empilhados são separados automaticamente em arquivos individuais antes de entrar no fluxo normal de renomeação, usando modos exclusivos ("Lote Principal", ou o tipo âncora do lote de anexos: AE/EE/EG/EC).
6. **Modo de monitoramento de pasta**: pode vigiar uma pasta continuamente e processar automaticamente qualquer PDF novo que aparecer (com ou sem confirmação manual, dependendo do modo escolhido). Arquivos processados em lote entram numa fila e são tratados um de cada vez, evitando condição de corrida entre arquivos que chegam juntos.
7. **Calculadora de divisão de pastas físicas**: dado um conjunto de PDFs já renomeados, calcula onde cortar para formar pastas físicas de arquivo (por número de folhas), sem nunca dividir um documento no meio, respeitando a ordem real de digitalização de cada tipo de documento.
8. **Anexação de documentos AEXX (AE, EC, etc.)**: anexa documentos de anulação (AE), complementação (EC), etc. ao final dos documentos correspondentes, localizando-os por **ficha** e **empenho** extraídos do próprio documento AE/EC. Os arquivos originais são preservados e o resultado é salvo em uma pasta de saída separada com versionamento automático (`_v2`, `_v3`...).

## Duas interfaces, um núcleo

O mesmo núcleo de regras de negócio atende duas interfaces:

- **Desktop (Tkinter)**: `main.py`, a interface original de uso diário no setor.
- **Painel Web (Flask)**: `main_web.py`, uma API REST com frontend em HTML/CSS/JS puro (sem Node, sem React), que roda localmente no navegador. Possui fila e worker próprios para processar os arquivos em segundo plano.

## Resultado

Reduziu o processamento manual de documentos de aproximadamente 100 para 400 documentos por dia.

## Estrutura do projeto

O projeto segue uma arquitetura modularizada, separando as regras de negócio, os serviços em background, as interfaces (Desktop e Web) e os utilitários. O núcleo (`core/`), os serviços (`services/`) e os utilitários (`utils/`) não dependem de interface gráfica, o que facilita testes isolados e a manutenção do código.

```
renomeador_empenhos/
├── main.py                    # Ponto de entrada da versão Desktop (Tkinter)
├── main_web.py                # Ponto de entrada da versão Web (Flask)
├── RenomeadorEmpenhos.spec    # Configuração do PyInstaller (build do executável)
├── web_config.json            # Configurações salvas do painel web
├── requirements.txt
├── LICENSE
├── README.md
├── core/                      # Regras de negócio puras (sem acoplamento de UI)
│   ├── __init__.py
│   ├── config.py              # Padrões regex, TIPOS_DOCUMENTO, constantes
│   ├── extracao.py            # Detecção de tipo + extração de campos (com fallback)
│   ├── nomeacao.py            # Montagem do nome final do arquivo
│   ├── separador_lote.py      # Separa PDFs de lote (ADF) em documentos individuais
│   ├── contador_minuta.py     # Mantém a sequência de minuta (DOC_XXXX) entre execuções
│   ├── pastas_fisicas.py      # Calculadora de divisão de pastas físicas
│   └── anexacao_ae.py         # Anexação em lote de AE ao DOC correspondente
├── services/                  # Processos em background
│   ├── __init__.py
│   └── monitoramento.py       # Vigia de pasta (modo automático e fila)
├── desktop/                   # Interface gráfica Desktop
│   ├── __init__.py
│   └── interface.py           # Classe App (Tkinter)
├── web/                       # Painel Web (Flask API + frontend)
│   ├── __init__.py
│   ├── app.py                 # Fábrica da aplicação Flask
│   ├── routes.py              # Endpoints da API REST
│   ├── state.py               # Gerenciamento de estado, fila e worker web
│   └── static/                # Frontend estático
│       ├── index.html
│       ├── app.js
│       └── style.css
├── utils/                     # Utilitários gerais
│   ├── __init__.py
│   └── arquivo.py             # Renomear/remover com retry, checagem de arquivo livre
├── diagnostics/               # Scripts de diagnóstico local
│   ├── diagnostico_ae.py
│   ├── diagnostico_separador.py
│   ├── diagnostico_tesseract.py
│   ├── debug_test2.py
│   └── detection_engine.py    # Motor experimental desconectado
└── tests/                     # Testes automatizados
    ├── test_check.py
    └── test_engine.py
```

## Como rodar

### 1. Pré-requisitos

- Python 3.10 ou superior
- (Opcional) [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) instalado, para o fallback de OCR em scans com texto corrompido

### 2. Instalação das dependências

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Executar

Versão Desktop:

```bash
python main.py
```

Versão Web:

```bash
python main_web.py
```

Com a versão web em execução, abra o endereço exibido no terminal no navegador.

## Gerando o executável (Windows)

O build é feito com PyInstaller, usando o arquivo `RenomeadorEmpenhos.spec` já configurado:

```bash
pip install pyinstaller
pyinstaller RenomeadorEmpenhos.spec
```

O executável é gerado em `dist/RenomeadorEmpenhos/`. As pastas `build/` e `dist/` são geradas automaticamente e não devem ser versionadas.

## Diagnóstico

A pasta `diagnostics/` reúne scripts para investigar falhas em arquivos específicos (separação de lote, anexação de AE, Tesseract) sem passar pela interface. São úteis para isolar por que um scan real foi cortado ou lido errado.

## Licença

Veja o arquivo [LICENSE](LICENSE).