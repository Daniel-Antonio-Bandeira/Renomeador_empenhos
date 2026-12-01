"""
Ferramentas de PDF (manuais) - Renomeador de Empenhos
--------------------------------------------------------------
Dividir um PDF em vários arquivos escolhendo as faixas de páginas.

Regras de segurança do módulo:
- Nunca altera nem apaga o PDF original (no máximo move para a
  subpasta "_originais", se o usuário pedir).
- Gera tudo primeiro numa pasta temporária e só publica os arquivos
  finais quando todos foram gerados com sucesso. Assim o monitor da
  pasta nunca enxerga um PDF pela metade.
- Nunca sobrescreve: se o nome já existe, cria "_v2", "_v3"...
"""

import os
import re
import shutil
import tempfile

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject

PASTA_ORIGINAIS = "_originais"
_FAIXA = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?$", re.ASCII)
_PROIBIDOS_NOME = re.compile(r'[\\/:*?"<>|]')
MAX_ARQUIVOS_JUNTAR = 300


# ----------------------------------------------------------------------
# Leitura
# ----------------------------------------------------------------------
def abrir_pdf(caminho):
    """Abre o PDF e devolve o leitor. Levanta ValueError com mensagem clara."""
    try:
        leitor = PdfReader(caminho)
    except Exception:
        raise ValueError("Não consegui abrir esse PDF (arquivo corrompido?).")
    if leitor.is_encrypted:
        try:
            liberado = leitor.decrypt("")
        except Exception:
            liberado = 0
        if not liberado:
            raise ValueError("Esse PDF é protegido por senha e não pode ser dividido.")
    try:
        if len(leitor.pages) == 0:
            raise ValueError("Esse PDF não tem páginas.")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Não consegui ler as páginas desse PDF (arquivo corrompido?).")
    return leitor


def contar_paginas(caminho):
    return len(abrir_pdf(caminho).pages)


# ----------------------------------------------------------------------
# Faixas de páginas
# ----------------------------------------------------------------------
def interpretar_faixas(texto, total_paginas):
    """
    "1-8, 9-20" -> [(1, 8), (9, 20)]      "5" -> [(5, 5)]
    Levanta ValueError (mensagem em português) se algo estiver errado.
    """
    texto = (texto or "").replace(";", ",").strip()
    exemplo = "Informe as páginas de cada arquivo, por exemplo: 1-8, 9-20."
    if not texto:
        raise ValueError(exemplo)

    faixas = []
    for pedaco in texto.split(","):
        pedaco = pedaco.strip()
        if not pedaco:
            continue  # tolera vírgula sobrando no fim
        m = _FAIXA.match(pedaco)
        if not m:
            raise ValueError(f'"{pedaco}" não é um formato válido. Use 5 (uma página) ou 3-7 (de 3 a 7).')
        inicio = int(m.group(1))
        fim = int(m.group(2)) if m.group(2) else inicio
        if inicio < 1 or fim < 1:
            raise ValueError("As páginas começam em 1.")
        if inicio > fim:
            raise ValueError(f'Na faixa "{pedaco}" a página inicial é maior que a final.')
        if fim > total_paginas:
            raise ValueError(f'A faixa "{pedaco}" passa do total: o PDF tem {total_paginas} página(s).')
        faixas.append((inicio, fim))

    if not faixas:
        raise ValueError(exemplo)

    ordenadas = sorted(faixas)
    for (a1, b1), (a2, b2) in zip(ordenadas, ordenadas[1:]):
        if a2 <= b1:
            raise ValueError(f"As faixas {a1}-{b1} e {a2}-{b2} se sobrepõem. Confira os números.")
    return faixas


def paginas_nao_usadas(faixas, total_paginas):
    """Texto com as páginas que ficaram fora de todas as faixas. Ex: '9, 12-14'."""
    usadas = set()
    for ini, fim in faixas:
        usadas.update(range(ini, fim + 1))
    livres = [p for p in range(1, total_paginas + 1) if p not in usadas]
    if not livres:
        return ""
    grupos, inicio, anterior = [], livres[0], livres[0]
    for p in livres[1:]:
        if p == anterior + 1:
            anterior = p
            continue
        grupos.append((inicio, anterior))
        inicio = anterior = p
    grupos.append((inicio, anterior))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in grupos)


# ----------------------------------------------------------------------
# Dividir
# ----------------------------------------------------------------------
def _destino_livre(pasta, nome):
    """Devolve um caminho que ainda não existe (acrescenta _v2, _v3...)."""
    base, ext = os.path.splitext(nome)
    caminho = os.path.join(pasta, nome)
    contador = 2
    while os.path.exists(caminho):
        caminho = os.path.join(pasta, f"{base}_v{contador}{ext}")
        contador += 1
    return caminho


def dividir_pdf(caminho, texto_faixas, mover_original=True):
    """
    Divide `caminho` conforme `texto_faixas`. Cada faixa vira um PDF na
    mesma pasta do original, chamado "<original>_p<ini>-<fim>.pdf".

    Devolve um dict:
      arquivos        [{"nome", "paginas"}, ...]
      nao_usadas      texto com páginas que ficaram de fora ("" se nenhuma)
      original_movido caminho relativo onde o original foi guardado (ou None)
      aviso           mensagem extra (ou None)
    """
    leitor = abrir_pdf(caminho)
    total = len(leitor.pages)
    faixas = interpretar_faixas(texto_faixas, total)

    pasta = os.path.dirname(caminho)
    base = os.path.splitext(os.path.basename(caminho))[0]
    criados = []

    try:
        with tempfile.TemporaryDirectory(prefix="_tmp_div_", dir=pasta) as tmp:
            temporarios = []
            for i, (ini, fim) in enumerate(faixas, start=1):
                escritor = PdfWriter()
                for n in range(ini - 1, fim):
                    escritor.add_page(leitor.pages[n])
                temp = os.path.join(tmp, f"{i}.pdf")
                with open(temp, "wb") as f:
                    escritor.write(f)
                temporarios.append((temp, ini, fim))

            # tudo gerado: agora publica os arquivos finais
            for temp, ini, fim in temporarios:
                sufixo = f"p{ini}" if ini == fim else f"p{ini}-{fim}"
                destino = _destino_livre(pasta, f"{base}_{sufixo}.pdf")
                os.replace(temp, destino)
                criados.append((destino, fim - ini + 1))
    except Exception:
        for destino, _ in criados:  # desfaz o que foi publicado
            try:
                os.remove(destino)
            except OSError:
                pass
        raise

    resultado = {
        "arquivos": [{"nome": os.path.basename(d), "paginas": n} for d, n in criados],
        "nao_usadas": paginas_nao_usadas(faixas, total),
        "original_movido": None,
        "aviso": None,
    }

    if mover_original:
        try:
            pasta_orig = os.path.join(pasta, PASTA_ORIGINAIS)
            os.makedirs(pasta_orig, exist_ok=True)
            destino = _destino_livre(pasta_orig, os.path.basename(caminho))
            shutil.move(caminho, destino)
            resultado["original_movido"] = os.path.join(PASTA_ORIGINAIS, os.path.basename(destino))
        except OSError:
            resultado["aviso"] = (
                "Os arquivos foram criados, mas não consegui mover o PDF original "
                "(ele pode estar aberto em outro programa)."
            )

    return resultado


# ----------------------------------------------------------------------
# Juntar
# ----------------------------------------------------------------------
def listar_pdfs_da_pasta(pasta):
    """Caminhos dos PDFs de uma pasta (sem entrar em subpastas), em ordem de nome."""
    pasta = str(pasta or "").strip().strip('"')
    if not pasta:
        raise ValueError("Informe o caminho da pasta.")
    pasta = os.path.abspath(pasta)
    if not os.path.isdir(pasta):
        raise ValueError("Essa pasta não existe. Confira o caminho.")
    try:
        nomes = sorted(os.listdir(pasta), key=str.lower)
    except OSError as e:
        raise ValueError(f"Não consegui ler essa pasta: {e}")
    caminhos = [
        os.path.join(pasta, n) for n in nomes
        if n.lower().endswith(".pdf") and os.path.isfile(os.path.join(pasta, n))
    ]
    if not caminhos:
        raise ValueError("Não há PDFs nessa pasta.")
    return caminhos


def info_pdfs(caminhos):
    """
    Confere uma lista de caminhos. Devolve (arquivos, erros):
      arquivos [{"caminho", "nome", "paginas"}]   erros ["mensagem", ...]
    """
    arquivos, erros = [], []
    for bruto in caminhos:
        texto = str(bruto or "").strip().strip('"')
        if not texto:
            continue
        caminho = os.path.abspath(texto)
        nome = os.path.basename(caminho)
        if not caminho.lower().endswith(".pdf"):
            erros.append(f"{nome or texto}: não é um PDF.")
        elif not os.path.isfile(caminho):
            erros.append(f"{nome}: arquivo não encontrado.")
        else:
            try:
                arquivos.append({"caminho": caminho, "nome": nome, "paginas": contar_paginas(caminho)})
            except ValueError as e:
                erros.append(f"{nome}: {e}")
    return arquivos, erros


def _nome_saida_valido(nome, caminho_primeiro):
    nome = str(nome or "").strip()
    if not nome:
        base = os.path.splitext(os.path.basename(caminho_primeiro))[0]
        return f"{base}_unido.pdf"
    if not nome.lower().endswith(".pdf"):
        nome += ".pdf"
    if _PROIBIDOS_NOME.search(nome) or nome != os.path.basename(nome) or nome.startswith("."):
        raise ValueError('O nome do arquivo não pode ter / \\ : * ? " < > |')
    return nome


def juntar_pdfs(caminhos, nome_saida="", mover_originais=False):
    """
    Junta os PDFs de `caminhos`, na ordem recebida, em um único arquivo
    salvo na pasta do primeiro. Nunca sobrescreve (cria _v2, _v3...).

    Devolve: {"nome", "pasta", "paginas", "originais_movidos", "aviso"}
    """
    caminhos = [os.path.abspath(str(c).strip().strip('"')) for c in (caminhos or []) if str(c).strip()]
    if len(caminhos) < 2:
        raise ValueError("Escolha pelo menos 2 PDFs para juntar.")
    if len(caminhos) > MAX_ARQUIVOS_JUNTAR:
        raise ValueError(f"São arquivos demais de uma vez (máximo {MAX_ARQUIVOS_JUNTAR}).")
    vistos = set()
    for c in caminhos:
        chave = os.path.normcase(c)
        if chave in vistos:
            raise ValueError(f"O arquivo {os.path.basename(c)} aparece mais de uma vez na lista.")
        vistos.add(chave)

    leitores = []
    for c in caminhos:
        if not os.path.isfile(c):
            raise ValueError(f"Arquivo não encontrado: {os.path.basename(c)}")
        try:
            leitores.append((c, abrir_pdf(c)))
        except ValueError as e:
            raise ValueError(f"{os.path.basename(c)}: {e}")

    pasta = os.path.dirname(caminhos[0])
    nome_final = _nome_saida_valido(nome_saida, caminhos[0])

    total = 0
    with tempfile.TemporaryDirectory(prefix="_tmp_junta_", dir=pasta) as tmp:
        escritor = PdfWriter()
        for c, leitor in leitores:
            for pagina in leitor.pages:
                escritor.add_page(pagina)
                total += 1
        temp = os.path.join(tmp, "unido.pdf")
        with open(temp, "wb") as f:
            escritor.write(f)
        destino = _destino_livre(pasta, nome_final)
        os.replace(temp, destino)

    resultado = {
        "nome": os.path.basename(destino),
        "pasta": pasta,
        "paginas": total,
        "originais_movidos": 0,
        "aviso": None,
    }

    if mover_originais:
        falhas = 0
        for c, _ in leitores:
            try:
                pasta_orig = os.path.join(os.path.dirname(c), PASTA_ORIGINAIS)
                os.makedirs(pasta_orig, exist_ok=True)
                shutil.move(c, _destino_livre(pasta_orig, os.path.basename(c)))
                resultado["originais_movidos"] += 1
            except OSError:
                falhas += 1
        if falhas:
            resultado["aviso"] = (
                f"O PDF unido foi criado, mas {falhas} arquivo(s) original(is) não puderam ser movidos "
                "(podem estar abertos em outro programa)."
            )
    return resultado


# ----------------------------------------------------------------------
# Girar páginas
# ----------------------------------------------------------------------
def info_paginas(caminho):
    """
    Formato de cada página como o leitor de PDF mostra (já com o giro atual).
    Devolve [{"numero", "largura", "altura", "deitada"}, ...]
    """
    leitor = abrir_pdf(caminho)
    paginas = []
    for numero, pagina in enumerate(leitor.pages, start=1):
        try:
            caixa = pagina.cropbox
            largura, altura = float(caixa.width), float(caixa.height)
            giro_atual = int(getattr(pagina, "rotation", 0) or 0) % 360
        except Exception:
            raise ValueError(f"Não consegui ler o formato da página {numero} (arquivo corrompido?).")
        if giro_atual in (90, 270):
            largura, altura = altura, largura
        paginas.append({
            "numero": numero,
            "largura": round(largura, 1),
            "altura": round(altura, 1),
            "deitada": largura > altura,
        })
    return paginas


def interpretar_giros(giros, total_paginas):
    """
    {"3": 90, "5": 270} -> {3: 90, 5: 270}. Os graus são relativos ao estado atual
    da página (90 = horário, 270 = anti-horário). Zero é ignorado.
    Levanta ValueError se algo estiver errado ou se nenhuma página for girada.
    """
    if not isinstance(giros, dict):
        raise ValueError("Nenhuma página foi girada.")
    resultado = {}
    for chave, graus in giros.items():
        try:
            numero, graus = int(chave), int(graus)
        except (TypeError, ValueError):
            raise ValueError("Giro inválido.")
        if numero < 1 or numero > total_paginas:
            raise ValueError(f"A página {numero} não existe: o PDF tem {total_paginas} página(s).")
        graus %= 360
        if graus not in (0, 90, 180, 270):
            raise ValueError("Os giros precisam ser de 90, 180 ou 270 graus.")
        if graus:
            resultado[numero] = graus
    if not resultado:
        raise ValueError("Nenhuma página foi girada.")
    return resultado


def girar_pdf(caminho, giros, guardar_original=True):
    """
    Gira as páginas indicadas em `giros` ({numero: graus}).

    guardar_original=True : o original vai para "_originais" e o PDF corrigido
                            fica com o nome original (o nome do empenho não se perde).
    guardar_original=False: o original não é tocado; o corrigido é salvo como
                            "<nome>_girado.pdf" (nunca sobrescreve: _v2, _v3...).

    Devolve: {"nome", "caminho", "paginas_giradas", "original_movido", "aviso"}
    """
    leitor = abrir_pdf(caminho)
    giros = interpretar_giros(giros, len(leitor.pages))

    pasta = os.path.dirname(caminho)
    nome = os.path.basename(caminho)
    base = os.path.splitext(nome)[0]

    escritor = PdfWriter()
    for numero, pagina in enumerate(leitor.pages, start=1):
        if numero in giros:
            final = (int(getattr(pagina, "rotation", 0) or 0) + giros[numero]) % 360   # sempre 0, 90, 180 ou 270
            pagina[NameObject("/Rotate")] = NumberObject(final)
        escritor.add_page(pagina)

    resultado = {"nome": None, "caminho": None, "paginas_giradas": len(giros), "original_movido": None, "aviso": None}

    with tempfile.TemporaryDirectory(prefix="_tmp_giro_", dir=pasta) as tmp:
        temp = os.path.join(tmp, "girado.pdf")
        with open(temp, "wb") as f:
            escritor.write(f)

        destino, guardado = None, None
        if guardar_original:
            try:
                pasta_orig = os.path.join(pasta, PASTA_ORIGINAIS)
                os.makedirs(pasta_orig, exist_ok=True)
                guardado = _destino_livre(pasta_orig, nome)
                shutil.move(caminho, guardado)
                destino = caminho
                resultado["original_movido"] = os.path.join(PASTA_ORIGINAIS, os.path.basename(guardado))
            except OSError:
                guardado = None
                resultado["aviso"] = (
                    "Não consegui guardar o original (ele pode estar aberto em outro programa). "
                    "O PDF corrigido foi salvo com o final “_girado”."
                )
        if destino is None:
            destino = _destino_livre(pasta, f"{base}_girado.pdf")

        try:
            os.replace(temp, destino)
        except OSError:
            if guardado:   # desfaz: devolve o original para o lugar
                try:
                    shutil.move(guardado, caminho)
                except OSError:
                    pass
            raise

    resultado["nome"] = os.path.basename(destino)
    resultado["caminho"] = destino
    return resultado