"""
Interface gráfica - Renomeador de Empenhos
--------------------------------------------------------------
Classe App: única camada do programa que depende de tkinter. Se um dia
for preciso trocar a GUI ou rodar isso sem interface, só este módulo
muda - o núcleo de regras de negócio (config, extracao, nomeacao,
pastas_fisicas, monitoramento) não sabe nada sobre tkinter.
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from watchdog.observers import Observer

from core.config import TIPOS_DOCUMENTO
from core.extracao import extrair_dados
from services.monitoramento import VigiaDePasta
from core.nomeacao import montar_novo_nome, obter_prefixo
from core.pastas_fisicas import calcular_divisao_pastas_fisicas
from core.separador_lote import agrupar_paginas_por_documento, separar_pdf_em_documentos
from utils.arquivo import renomear_com_retry
from core.anexacao_ae import processar_lote_ae, processar_uma_ae

TIPOS_ANEXO = [
    ("AE", "AE — Anulação de Empenho", "Use quando o lote tem só anulações de empenho."),
    ("EE", "EE — Empenho Estimativo", "Use quando o lote tem só empenhos estimativos."),
    ("EG", "EG — Empenho Global", "Use quando o lote tem só empenhos globais."),
    ("EC", "EC — Complementação de Empenho", "Use quando o lote tem só complementações de empenho."),
]

ROTULOS_MODO_LOTE = {
    "principal": "Lote Principal (Empenho / Extra Orçamentário)",
    "AE": "Lote de AE (Anulação de Empenho)",
    "EE": "Lote de EE (Empenho Estimativo)",
    "EG": "Lote de EG (Empenho Global)",
    "EC": "Lote de EC (Complementação de Empenho)",
}


class App:
    INTERVALO_VERIFICACAO_FILA_MS = 800

    def __init__(self, root):
        self.root = root
        self.root.title("Renomeador de Empenhos")
        self.root.geometry("500x540")
        self.caminho_pdf = None

        self.campos = {}  # nome_campo -> tk.StringVar

        self.fila_arquivos = queue.Queue()
        self.observer = None
        self.vigia = None
        self.pasta_monitorada = None
        self.processando_da_fila = False
        self.modo_auto = False
        self.modo_lote = "principal"  # "principal", "AE", "EE", "EG" ou "EC" - ver separador_lote.py
        self.pendentes = []  # lista de (caminho, motivo) que precisam revisão manual

        self._montar_tela_inicial()

    def _limpar_tela(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    def _perguntar_modo_lote(self, ao_escolher):
        """
        Abre uma janelinha pra escolher o MODO de separação de lote
        antes de ligar o monitoramento (ou antes do separador manual) -
        ver a docstring de separador_lote.py pra entender a diferença
        entre "Lote Principal" e os tipos de anexo. Chama
        ao_escolher(modo) com "principal", "AE", "EE", "EG" ou "EC"
        assim que o usuário terminar de escolher (o "Lote de Anexos"
        abre um segundo popup pra escolher o tipo exato).
        """
        janela = tk.Toplevel(self.root)
        janela.title("Tipo de lote")
        janela.geometry("420x260")
        janela.transient(self.root)

        # Garante que a janela apareça NA FRENTE e com foco - sem isso,
        # no Windows ela pode abrir atrás da janela principal e parecer
        # que "não apareceu nada".
        janela.update_idletasks()
        largura_root = self.root.winfo_width()
        altura_root = self.root.winfo_height()
        x_root = self.root.winfo_x()
        y_root = self.root.winfo_y()
        x = x_root + (largura_root // 2) - 210
        y = y_root + (altura_root // 2) - 130
        janela.geometry(f"420x260+{max(x, 0)}+{max(y, 0)}")

        janela.lift()
        janela.attributes("-topmost", True)
        janela.after(200, lambda: janela.attributes("-topmost", False))
        janela.focus_force()
        janela.grab_set()  # trava a janela principal até essa aqui fechar

        tk.Label(
            janela,
            text="Que tipo de lote você vai escanear?",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(20, 15), padx=15)

        def escolher(modo):
            janela.destroy()
            ao_escolher(modo)

        def abrir_submenu_anexo():
            janela.destroy()
            self._perguntar_tipo_anexo(ao_escolher)

        tk.Button(
            janela,
            text="Lote Principal\n(Empenho / Extra Orçamentário)",
            font=("Segoe UI", 10),
            width=32,
            height=2,
            command=lambda: escolher("principal"),
        ).pack(pady=6)

        tk.Label(
            janela,
            text="AE/EG/EC/EE que aparecerem juntos são tratados como\nanexo do empenho principal, não separados.",
            font=("Segoe UI", 8),
            fg="gray30",
            justify="center",
        ).pack()

        tk.Button(
            janela,
            text="Lote de Anexos\n(AE / EG / EC / EE avulsos)",
            font=("Segoe UI", 10),
            width=32,
            height=2,
            command=abrir_submenu_anexo,
        ).pack(pady=(15, 6))

        tk.Label(
            janela,
            text="Escolha o tipo exato na próxima tela - outros tipos que\naparecerem anexados ficam junto, não são separados.",
            font=("Segoe UI", 8),
            fg="gray30",
            justify="center",
        ).pack()

    def _perguntar_tipo_anexo(self, ao_escolher):
        """
        Segunda etapa do popup de tipo de lote - só aparece quando o
        usuário escolhe "Lote de Anexos" na primeira tela. Pergunta qual
        dos 4 tipos (AE/EE/EG/EC) é o tipo ÂNCORA daquele lote - ver
        docstring de separador_lote.py sobre modos exclusivos: qualquer
        outro tipo que apareça anexado no meio do lote fica junto do
        documento em vez de virar um corte novo.
        """
        janela = tk.Toplevel(self.root)
        janela.title("Tipo de anexo")
        janela.geometry("420x380")
        janela.transient(self.root)

        janela.update_idletasks()
        largura_root = self.root.winfo_width()
        altura_root = self.root.winfo_height()
        x_root = self.root.winfo_x()
        y_root = self.root.winfo_y()
        x = x_root + (largura_root // 2) - 210
        y = y_root + (altura_root // 2) - 190
        janela.geometry(f"420x380+{max(x, 0)}+{max(y, 0)}")

        janela.lift()
        janela.attributes("-topmost", True)
        janela.after(200, lambda: janela.attributes("-topmost", False))
        janela.focus_force()
        janela.grab_set()

        tk.Label(
            janela,
            text="Qual tipo você vai escanear?",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(20, 15), padx=15)

        def escolher(modo):
            janela.destroy()
            ao_escolher(modo)

        for sigla, titulo, explicacao in TIPOS_ANEXO:
            tk.Button(
                janela,
                text=titulo,
                font=("Segoe UI", 10),
                width=32,
                command=lambda m=sigla: escolher(m),
            ).pack(pady=(8, 0))
            tk.Label(
                janela,
                text=explicacao,
                font=("Segoe UI", 8),
                fg="gray30",
                justify="center",
            ).pack()

        tk.Button(
            janela,
            text="← Voltar",
            font=("Segoe UI", 9),
            command=lambda: (janela.destroy(), self._perguntar_modo_lote(ao_escolher)),
        ).pack(pady=(15, 5))

    # ---------------------------------------------------------------
    # TELA INICIAL
    # ---------------------------------------------------------------
    def _montar_tela_inicial(self):
        self._limpar_tela()
        self.root.geometry("500x600")

        tk.Label(
            self.root,
            text="Renomeador de Empenhos",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(25, 5))

        tk.Label(
            self.root,
            text="Escolha como processar os PDFs escaneados:",
            font=("Segoe UI", 10),
        ).pack(pady=(0, 20))

        tk.Button(
            self.root,
            text="Selecionar um PDF avulso",
            font=("Segoe UI", 11),
            width=30,
            command=self.selecionar_pdf,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Monitorar uma pasta (com confirmação)",
            font=("Segoe UI", 11),
            width=34,
            command=self.selecionar_pasta_para_monitorar,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Monitorar uma pasta (100% automático)",
            font=("Segoe UI", 11),
            width=34,
            command=self.selecionar_pasta_para_monitorar_auto,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Calcular divisão de pastas físicas (nº de folhas)",
            font=("Segoe UI", 11),
            width=34,
            command=self.abrir_calculadora_pastas,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Separar um PDF de lote (vários documentos juntos)",
            font=("Segoe UI", 11),
            width=34,
            command=self.abrir_separador_lote,
        ).pack(pady=8)

        tk.Button(
            self.root,
            text="Anexar AE aos documentos correspondentes",
            font=("Segoe UI", 11),
            width=34,
            command=self.abrir_anexacao_ae,
        ).pack(pady=8)
    # ---------------------------------------------------------------
    # MODO MANUAL
    # ---------------------------------------------------------------
    def selecionar_pdf(self):
        caminho = filedialog.askopenfilename(
            title="Selecione o PDF do empenho",
            filetypes=[("Arquivos PDF", "*.pdf")],
        )
        if not caminho:
            return
        self._processar_arquivo(caminho, voltar_para="inicial")

    # ---------------------------------------------------------------
    # MODO AUTOMÁTICO (MONITORAR PASTA)
    # ---------------------------------------------------------------
    def selecionar_pasta_para_monitorar(self):
        self._perguntar_modo_lote(self._continuar_selecionar_pasta_monitorar)

    def _continuar_selecionar_pasta_monitorar(self, modo_lote):
        pasta = filedialog.askdirectory(title="Selecione a pasta para monitorar")
        if not pasta:
            return

        self.modo_auto = False
        self.modo_lote = modo_lote
        self.pasta_monitorada = pasta
        self._iniciar_monitoramento(pasta)
        self._montar_tela_monitorando()

    def _iniciar_monitoramento(self, pasta):
        if self.observer is not None:
            self.observer.stop()
            self.observer.join()

        handler = VigiaDePasta(self.fila_arquivos, modo_lote=self.modo_lote)
        self.vigia = handler
        self.observer = Observer()
        self.observer.schedule(handler, pasta, recursive=False)
        self.observer.start()

        self.root.after(self.INTERVALO_VERIFICACAO_FILA_MS, self._verificar_fila)

    def _parar_monitoramento(self):
        if self.observer is not None:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        self.vigia = None
        self.pasta_monitorada = None
        self.modo_auto = False
        self.pendentes = []
        self._montar_tela_inicial()

    def _montar_tela_monitorando(self):
        self._limpar_tela()
        self.root.geometry("500x460")

        tk.Label(
            self.root,
            text="Monitorando pasta (com confirmação):",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(25, 2))

        tk.Label(
            self.root,
            text=self.pasta_monitorada,
            font=("Segoe UI", 9),
            wraplength=460,
            fg="darkblue",
        ).pack(pady=(0, 5))

        rotulo_modo = ROTULOS_MODO_LOTE.get(self.modo_lote, self.modo_lote)
        tk.Label(
            self.root,
            text=f"Modo: {rotulo_modo}",
            font=("Segoe UI", 9, "italic"),
            fg="gray30",
        ).pack(pady=(0, 15))

        self.status_var = tk.StringVar(
            value="Aguardando novos arquivos..."
        )
        tk.Label(
            self.root, textvariable=self.status_var, font=("Segoe UI", 10)
        ).pack(pady=10)

        tk.Label(
            self.root,
            text=(
                "Assim que um novo PDF aparecer nessa pasta, a tela de "
                "confirmação abre sozinha."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=460,
            justify="left",
        ).pack(pady=10, padx=20)

        tk.Button(
            self.root,
            text="Parar monitoramento",
            font=("Segoe UI", 11),
            command=self._parar_monitoramento,
        ).pack(pady=20)

    # ---------------------------------------------------------------
    # MODO 100% AUTOMÁTICO (SEM CONFIRMAR)
    # ---------------------------------------------------------------
    def selecionar_pasta_para_monitorar_auto(self):
        self._perguntar_modo_lote(self._continuar_selecionar_pasta_monitorar_auto)

    def _continuar_selecionar_pasta_monitorar_auto(self, modo_lote):
        pasta = filedialog.askdirectory(title="Selecione a pasta para monitorar")
        if not pasta:
            return

        self.modo_auto = True
        self.modo_lote = modo_lote
        self.pasta_monitorada = pasta
        self.pendentes = []
        self._iniciar_monitoramento(pasta)
        self._montar_tela_monitorando_auto()

    def _montar_tela_monitorando_auto(self):
        self._limpar_tela()
        self.root.geometry("560x600")

        tk.Label(
            self.root,
            text="Monitorando pasta (100% automático):",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(20, 2))

        tk.Label(
            self.root,
            text=self.pasta_monitorada,
            font=("Segoe UI", 9),
            wraplength=520,
            fg="darkblue",
        ).pack(pady=(0, 5))

        rotulo_modo = ROTULOS_MODO_LOTE.get(self.modo_lote, self.modo_lote)
        tk.Label(
            self.root,
            text=f"Modo: {rotulo_modo}",
            font=("Segoe UI", 9, "italic"),
            fg="gray30",
        ).pack(pady=(0, 10))

        tk.Label(
            self.root,
            text=(
                "Quando os dados forem encontrados sem divergência, o "
                "arquivo é renomeado sozinho, sem precisar confirmar. Se "
                "algo vier incompleto, o arquivo cai na lista de "
                "\"Precisa revisar\" abaixo, sem risco de salvar errado."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=520,
            justify="left",
        ).pack(pady=(0, 10), padx=20)

        tk.Label(self.root, text="Histórico:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=20
        )
        log_frame = tk.Frame(self.root)
        log_frame.pack(padx=20, pady=(2, 10), fill="both", expand=False)
        self.log_text = tk.Text(log_frame, height=8, font=("Consolas", 9), state="disabled")
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(log_frame, command=self.log_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=scrollbar.set)

        tk.Label(
            self.root, text="Precisa revisar manualmente:", font=("Segoe UI", 10, "bold")
        ).pack(anchor="w", padx=20, pady=(5, 2))
        self.pendentes_frame = tk.Frame(self.root)
        self.pendentes_frame.pack(padx=20, pady=(0, 10), fill="both", expand=True)

        tk.Button(
            self.root,
            text="Parar monitoramento",
            font=("Segoe UI", 11),
            command=self._parar_monitoramento,
        ).pack(pady=15)

        self._atualizar_lista_pendentes()

    def _log_auto(self, texto):
        if not hasattr(self, "log_text") or not self.log_text.winfo_exists():
            return
        self.log_text.config(state="normal")
        self.log_text.insert("end", texto + "\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _adicionar_pendente(self, caminho, motivo):
        self.pendentes.append((caminho, motivo))
        self._atualizar_lista_pendentes()

    def _atualizar_lista_pendentes(self):
        if not hasattr(self, "pendentes_frame"):
            return
        for widget in self.pendentes_frame.winfo_children():
            widget.destroy()

        if not self.pendentes:
            tk.Label(
                self.pendentes_frame,
                text="Nenhum arquivo pendente no momento.",
                font=("Segoe UI", 9),
                fg="gray40",
            ).pack(anchor="w", pady=4)
            return

        for caminho, motivo in list(self.pendentes):
            linha = tk.Frame(self.pendentes_frame)
            linha.pack(fill="x", pady=3)
            texto = f"{os.path.basename(caminho)} — {motivo}"
            tk.Label(
                linha, text=texto, font=("Segoe UI", 9), wraplength=380, justify="left"
            ).pack(side="left", fill="x", expand=True)
            tk.Button(
                linha,
                text="Revisar",
                font=("Segoe UI", 9),
                command=lambda c=caminho: self._revisar_pendente(c),
            ).pack(side="right", padx=5)

    def _revisar_pendente(self, caminho):
        self.pendentes = [(c, m) for c, m in self.pendentes if c != caminho]
        self._atualizar_lista_pendentes()
        self.processando_da_fila = True
        self._processar_arquivo(caminho, voltar_para="monitorando_auto")

    def _processar_arquivo_auto(self, caminho):
        nome_arquivo = os.path.basename(caminho)
        try:
            tipo, dados, divergencias, texto = extrair_dados(caminho)
        except Exception as e:
            self._log_auto(f"❌ Erro ao ler {nome_arquivo}: {e}")
            self._adicionar_pendente(caminho, "erro ao ler o PDF")
            return

        # "tipo_original" (AE/EC) é só informativo - não exigimos que
        # esteja preenchido pra liberar o processamento automático.
        campos_obrigatorios = {
            chave: valor
            for chave, valor in dados.items()
            if chave != "tipo_original"
        }
        campos_faltando = [chave for chave, valor in campos_obrigatorios.items() if not valor]
        if campos_faltando or divergencias:
            partes = []
            if campos_faltando:
                partes.append("não encontrado: " + ", ".join(campos_faltando))
            if divergencias:
                partes.append("divergência em: " + ", ".join(divergencias))
            motivo = "; ".join(partes)
            self._log_auto(f"⚠ {nome_arquivo} precisa de revisão ({motivo})")
            self._adicionar_pendente(caminho, motivo)
            return

        prefixo = obter_prefixo(nome_arquivo)
        novo_nome = montar_novo_nome(tipo, prefixo, dados)
        pasta = os.path.dirname(caminho)
        novo_caminho = os.path.join(pasta, novo_nome)

        if os.path.exists(novo_caminho):
            base, ext = os.path.splitext(novo_nome)
            contador = 2
            while os.path.exists(os.path.join(pasta, f"{base}_v{contador}{ext}")):
                contador += 1
            novo_nome = f"{base}_v{contador}{ext}"
            novo_caminho = os.path.join(pasta, novo_nome)

        try:
            # ANTES: os.rename(caminho, novo_caminho)
            if not renomear_com_retry(caminho, novo_caminho):
                raise OSError(f"Arquivo permaneceu travado após múltiplas tentativas: {caminho}")
        except Exception as e:
            self._log_auto(f"❌ Erro ao renomear {nome_arquivo}: {e}")
            self._adicionar_pendente(caminho, "erro ao renomear")
            return

        self._log_auto(f"✅ {nome_arquivo} → {novo_nome}")

    def _verificar_fila(self):
        if self.pasta_monitorada is None:
            return

        if self.modo_auto:
            if not self.processando_da_fila:
                while True:
                    try:
                        caminho = self.fila_arquivos.get_nowait()
                    except queue.Empty:
                        break
                    motivo_revisao = (
                        self.vigia.consumir_motivo_revisao(caminho)
                        if self.vigia is not None
                        else None
                    )
                    if motivo_revisao:
                        self._log_auto(
                            f"⚠ {os.path.basename(caminho)} precisa de revisão "
                            f"({motivo_revisao})"
                        )
                        self._adicionar_pendente(caminho, motivo_revisao)
                    else:
                        self._processar_arquivo_auto(caminho)
        else:
            # Só processa um arquivo por vez. Se já tiver uma confirmação
            # aberta, não faz nada agora - o próximo ciclo tenta de novo.
            if not self.processando_da_fila:
                try:
                    caminho = self.fila_arquivos.get_nowait()
                except queue.Empty:
                    caminho = None

                if caminho is not None:
                    self.processando_da_fila = True
                    motivo_revisao = (
                        self.vigia.consumir_motivo_revisao(caminho)
                        if self.vigia is not None
                        else None
                    )
                    if motivo_revisao:
                        messagebox.showwarning(
                            "PDF precisa de conferência",
                            f"{os.path.basename(caminho)} tem várias páginas, "
                            "mas não foi possível identificar cortes com "
                            "segurança. Confira se é um documento único antes "
                            "de confirmar a renomeação.",
                        )
                    if hasattr(self, "status_var"):
                        self.status_var.set(
                            f"Novo arquivo detectado: {os.path.basename(caminho)}"
                        )
                    self._processar_arquivo(caminho, voltar_para="monitorando")

        # Continua verificando a fila enquanto a pasta estiver sendo
        # monitorada (mesmo com a tela de confirmação aberta, o after
        # continua rodando em paralelo).
        if self.pasta_monitorada is not None:
            self.root.after(self.INTERVALO_VERIFICACAO_FILA_MS, self._verificar_fila)

    # ---------------------------------------------------------------
    # PROCESSAMENTO COMUM (usado pelos dois modos)
    # ---------------------------------------------------------------
    def _processar_arquivo(self, caminho, voltar_para):
        self.caminho_pdf = caminho
        self.voltar_para = voltar_para  # "inicial" ou "monitorando"

        try:
            tipo, dados, divergencias, texto = extrair_dados(caminho)
        except Exception as e:
            messagebox.showerror("Erro ao ler PDF", f"Não consegui ler o PDF:\n{e}")
            self.processando_da_fila = False
            return

        self.tipo_documento = tipo
        self.dados_extraidos = dados
        self.divergencias = divergencias
        self._montar_tela_confirmacao()

    def _montar_tela_confirmacao(self):
        self._limpar_tela()

        nome_arquivo = os.path.basename(self.caminho_pdf)
        prefixo = obter_prefixo(nome_arquivo)
        self.prefixo = prefixo

        tk.Label(
            self.root,
            text=f"Arquivo: {nome_arquivo}",
            font=("Segoe UI", 10, "bold"),
        ).pack(pady=(15, 5))

        nomes_tipo = {
            "empenho": "Empenho",
            "extra_orcamentario": "Extra Orçamentário",
            "empenho_tipo": "Empenho Estimativo (EE) ou Global (EG)",
            "anulacao_empenho": "Anulação de Empenho (AE)",
            "complementacao_empenho": "Complementação de Empenho (EC)",
        }
        tk.Label(
            self.root,
            text=f"Tipo detectado: {nomes_tipo.get(self.tipo_documento, self.tipo_documento)}",
            font=("Segoe UI", 9),
            fg="gray30",
        ).pack(pady=(0, 5))

        if self.divergencias:
            aviso = (
                "⚠ Atenção: encontrei valores diferentes para: "
                + ", ".join(self.divergencias)
                + ". Confira com cuidado abaixo."
            )
            tk.Label(
                self.root,
                text=aviso,
                fg="darkred",
                wraplength=460,
                justify="left",
                font=("Segoe UI", 9),
            ).pack(pady=5, padx=20)

        campos_frame = tk.Frame(self.root)
        campos_frame.pack(pady=10, padx=20, fill="x")

        rotulos = TIPOS_DOCUMENTO[self.tipo_documento]["rotulos"]

        self.campos = {}
        for i, (chave, rotulo) in enumerate(rotulos.items()):
            tk.Label(campos_frame, text=f"{rotulo}:", font=("Segoe UI", 10)).grid(
                row=i, column=0, sticky="w", pady=6
            )
            var = tk.StringVar(value=self.dados_extraidos.get(chave, ""))
            self.campos[chave] = var
            entry = tk.Entry(campos_frame, textvariable=var, font=("Segoe UI", 10), width=22)
            entry.grid(row=i, column=1, pady=6, padx=10)
            var.trace_add("write", lambda *args: self._atualizar_preview())

        tk.Label(self.root, text="Nome final do arquivo:", font=("Segoe UI", 10, "bold")).pack(
            pady=(15, 2)
        )
        self.preview_var = tk.StringVar()
        tk.Label(
            self.root,
            textvariable=self.preview_var,
            font=("Segoe UI", 10),
            fg="darkblue",
            wraplength=460,
        ).pack(pady=2, padx=20)

        botoes_frame = tk.Frame(self.root)
        botoes_frame.pack(pady=20)

        tk.Button(
            botoes_frame,
            text="Confirmar e renomear",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self.confirmar_renomear,
        ).grid(row=0, column=0, padx=10)

        tk.Button(
            botoes_frame,
            text="Cancelar",
            font=("Segoe UI", 11),
            command=self._cancelar_confirmacao,
        ).grid(row=0, column=1, padx=10)

        self._atualizar_preview()

    def _cancelar_confirmacao(self):
        self.processando_da_fila = False
        if self.voltar_para == "monitorando" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando()
        elif self.voltar_para == "monitorando_auto" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando_auto()
        else:
            self._montar_tela_inicial()

    def _atualizar_preview(self):
        valores = {chave: var.get().strip() for chave, var in self.campos.items()}
        novo_nome = montar_novo_nome(self.tipo_documento, self.prefixo, valores)
        self.preview_var.set(novo_nome)

    def confirmar_renomear(self):
        valores = {chave: var.get().strip() for chave, var in self.campos.items()}

        # "tipo_original" (AE/EC) é só informativo - não bloqueia a
        # confirmação se vier vazio, já que não entra no nome do arquivo.
        campos_obrigatorios = {
            chave: valor for chave, valor in valores.items() if chave != "tipo_original"
        }
        if not all(campos_obrigatorios.values()):
            messagebox.showwarning(
                "Campos incompletos",
                "Preencha todos os campos obrigatórios antes de confirmar.",
            )
            return

        novo_nome = montar_novo_nome(self.tipo_documento, self.prefixo, valores)
        pasta = os.path.dirname(self.caminho_pdf)
        novo_caminho = os.path.join(pasta, novo_nome)

        destino_existia = os.path.exists(novo_caminho)
        substituir = False
        if destino_existia:
            resposta = messagebox.askyesno(
                "Arquivo já existe",
                f"Já existe um arquivo chamado:\n{novo_nome}\n\nDeseja sobrescrever?",
            )
            if not resposta:
                return
            substituir = True

        try:
            if not renomear_com_retry(
                self.caminho_pdf, novo_caminho, substituir=substituir
            ):
                raise OSError(f"Arquivo permaneceu travado após múltiplas tentativas: {self.caminho_pdf}")
        except Exception as e:
            messagebox.showerror("Erro ao renomear", f"Não consegui renomear:\n{e}")
            return

        messagebox.showinfo("Pronto!", f"Arquivo renomeado para:\n{novo_nome}")

        self.processando_da_fila = False
        if self.voltar_para == "monitorando" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando()
        elif self.voltar_para == "monitorando_auto" and self.pasta_monitorada is not None:
            self._montar_tela_monitorando_auto()
            self._log_auto(f"✅ {os.path.basename(self.caminho_pdf)} → {novo_nome} (revisado manualmente)")
        else:
            self._montar_tela_inicial()

    # ---------------------------------------------------------------
    # CALCULADORA DE DIVISÃO DE PASTAS FÍSICAS
    # ---------------------------------------------------------------
    def abrir_calculadora_pastas(self):
        self.pasta_calculadora = None
        self._montar_tela_calculadora_pastas()

    def _montar_tela_calculadora_pastas(self):
        self._limpar_tela()
        self.root.geometry("560x600")

        tk.Label(
            self.root,
            text="Divisão de pastas físicas",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(20, 5))

        tk.Label(
            self.root,
            text=(
                "Escolha a pasta com os PDFs já escaneados e o número de "
                "folhas alvo por pasta física. O programa conta as "
                "páginas de cada PDF e sugere onde cortar, sem nunca "
                "dividir um documento no meio."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=500,
            justify="left",
        ).pack(pady=(0, 15), padx=20)

        pasta_frame = tk.Frame(self.root)
        pasta_frame.pack(pady=5, padx=20, fill="x")

        self.pasta_calculadora_var = tk.StringVar(value="Nenhuma pasta selecionada")
        tk.Label(
            pasta_frame,
            textvariable=self.pasta_calculadora_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=380,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_frame,
            text="Escolher pasta...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_calculadora,
        ).pack(side="right", padx=5)

        alvo_frame = tk.Frame(self.root)
        alvo_frame.pack(pady=15)

        tk.Label(alvo_frame, text="Alvo de folhas por pasta:", font=("Segoe UI", 10)).pack(
            side="left", padx=5
        )
        self.alvo_paginas_var = tk.StringVar(value="200")
        tk.Entry(
            alvo_frame, textvariable=self.alvo_paginas_var, font=("Segoe UI", 10), width=8
        ).pack(side="left", padx=5)

        tk.Button(
            self.root,
            text="Calcular divisão",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self._calcular_e_mostrar_divisao,
        ).pack(pady=10)

        resultado_frame = tk.Frame(self.root)
        resultado_frame.pack(padx=20, pady=(5, 10), fill="both", expand=True)

        self.resultado_text = tk.Text(
            resultado_frame, font=("Consolas", 9), state="disabled", wrap="word"
        )
        self.resultado_text.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(resultado_frame, command=self.resultado_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.resultado_text.config(yscrollcommand=scrollbar.set)

        tk.Button(
            self.root,
            text="Voltar",
            font=("Segoe UI", 11),
            command=self._montar_tela_inicial,
        ).pack(pady=10)

    # ---------------------------------------------------------------
    # SEPARADOR DE PDF DE LOTE (VÁRIOS DOCUMENTOS JUNTOS)
    # ---------------------------------------------------------------
    def abrir_separador_lote(self):
        self.pdf_lote = None
        self.pasta_saida_lote = None
        self.modo_lote_separador_var = tk.StringVar(value="principal")
        self._montar_tela_separador_lote()

    def _montar_tela_separador_lote(self):
        self._limpar_tela()
        self.root.geometry("520x560")

        tk.Label(
            self.root,
            text="Separar PDF de lote",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(20, 5))

        tk.Label(
            self.root,
            text=(
                "Escolha um PDF com vários documentos escaneados juntos "
                "(ex: escaneou uma pilha inteira no ADF de uma vez). O "
                "programa identifica onde cada documento começa e separa "
                "em PDFs individuais (DOC_XXXX), continuando a numeração "
                "de onde parou da última vez nessa pasta - prontos para "
                "renomear."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=460,
            justify="left",
        ).pack(pady=(0, 10), padx=20)

        modo_frame = tk.LabelFrame(self.root, text="Tipo de lote", font=("Segoe UI", 9, "bold"))
        modo_frame.pack(pady=8, padx=20, fill="x")

        tk.Radiobutton(
            modo_frame,
            text="Lote Principal (Empenho / Extra Orçamentário)",
            variable=self.modo_lote_separador_var,
            value="principal",
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=10, pady=(8, 0))
        tk.Label(
            modo_frame,
            text="AE/EG/EC/EE que aparecerem juntos são tratados como anexo,\nnão separados como documento novo.",
            font=("Segoe UI", 8),
            fg="gray30",
            justify="left",
        ).pack(anchor="w", padx=28)

        self.rotulo_tipo_anexo_var = tk.StringVar(
            value=(
                f"Selecionado: {ROTULOS_MODO_LOTE[self.modo_lote_separador_var.get()]}"
                if self.modo_lote_separador_var.get() in ("AE", "EE", "EG", "EC")
                else "Nenhum tipo de anexo escolhido"
            )
        )

        def escolher_tipo_anexo():
            def ao_escolher(modo):
                self.modo_lote_separador_var.set(modo)
                self.rotulo_tipo_anexo_var.set(f"Selecionado: {ROTULOS_MODO_LOTE[modo]}")
            self._perguntar_tipo_anexo(ao_escolher)

        tk.Button(
            modo_frame,
            text="Lote de Anexos (AE / EE / EG / EC avulsos)...",
            font=("Segoe UI", 9),
            command=escolher_tipo_anexo,
        ).pack(anchor="w", padx=10, pady=(10, 0))

        tk.Label(
            modo_frame,
            textvariable=self.rotulo_tipo_anexo_var,
            font=("Segoe UI", 8, "italic"),
            fg="darkblue",
            justify="left",
        ).pack(anchor="w", padx=28, pady=(0, 8))

        pdf_frame = tk.Frame(self.root)
        pdf_frame.pack(pady=10, padx=20, fill="x")

        self.pdf_lote_var = tk.StringVar(value="Nenhum PDF selecionado")
        tk.Label(
            pdf_frame,
            textvariable=self.pdf_lote_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=340,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pdf_frame,
            text="Escolher PDF...",
            font=("Segoe UI", 9),
            command=self._selecionar_pdf_lote,
        ).pack(side="right", padx=5)

        pasta_frame = tk.Frame(self.root)
        pasta_frame.pack(pady=10, padx=20, fill="x")

        self.pasta_saida_lote_var = tk.StringVar(
            value="Pasta de saída: mesma pasta do PDF (padrão)"
        )
        tk.Label(
            pasta_frame,
            textvariable=self.pasta_saida_lote_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=340,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_frame,
            text="Escolher pasta de saída...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_saida_lote,
        ).pack(side="right", padx=5)

        tk.Button(
            self.root,
            text="Separar em documentos",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self._executar_separacao_lote,
        ).pack(pady=20)

        tk.Button(
            self.root,
            text="Voltar",
            font=("Segoe UI", 11),
            command=self._montar_tela_inicial,
        ).pack(pady=5)

    def _selecionar_pdf_lote(self):
        caminho = filedialog.askopenfilename(
            title="Selecione o PDF de lote (vários documentos)",
            filetypes=[("Arquivos PDF", "*.pdf")],
        )
        if not caminho:
            return
        self.pdf_lote = caminho
        self.pdf_lote_var.set(caminho)

    def _selecionar_pasta_saida_lote(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta de saída")
        if not pasta:
            return
        self.pasta_saida_lote = pasta
        self.pasta_saida_lote_var.set(pasta)

    def _executar_separacao_lote(self):
        if not self.pdf_lote:
            messagebox.showwarning("Escolha um PDF", "Selecione o PDF de lote primeiro.")
            return

        pasta_saida = self.pasta_saida_lote or os.path.dirname(self.pdf_lote)
        modo = self.modo_lote_separador_var.get()

        try:
            grupos = agrupar_paginas_por_documento(self.pdf_lote, modo=modo)
        except Exception as e:
            messagebox.showerror("Erro ao ler PDF", f"Não consegui ler o PDF:\n{e}")
            return

        if len(grupos) <= 1:
            messagebox.showinfo(
                "Só um documento",
                "Não encontrei mais de um documento nesse PDF - ele já "
                "parece ser um documento único. Nenhum arquivo novo foi "
                "criado; use o modo normal para renomeá-lo.",
            )
            return

        try:
            gerados = separar_pdf_em_documentos(self.pdf_lote, pasta_saida, modo=modo)
        except Exception as e:
            messagebox.showerror("Erro ao separar", f"Não consegui separar o PDF:\n{e}")
            return

        nomes_gerados = "\n".join(os.path.basename(c) for c in gerados)
        messagebox.showinfo(
            "Pronto!",
            f"Separado em {len(gerados)} documento(s) na pasta:\n{pasta_saida}\n\n"
            f"{nomes_gerados}\n\n"
            "Use o modo \"Selecionar um PDF avulso\" ou monitore essa "
            "pasta para renomeá-los normalmente.",
        )
        self._montar_tela_inicial()

    # ---------------------------------------------------------------
    # ANEXAÇÃO DE AE (Anulação de Empenho) AOS DOCUMENTOS CORRESPONDENTES
    # ---------------------------------------------------------------
    def abrir_anexacao_ae(self):
        self.pasta_ae = None
        self.pasta_docs_ae = None
        self.pasta_saida_ae = None
        self._montar_tela_anexacao_ae()

    def _montar_tela_anexacao_ae(self):
        self._limpar_tela()
        self.root.geometry("560x640")

        tk.Label(
            self.root,
            text="Anexar AE aos documentos correspondentes",
            font=("Segoe UI", 14, "bold"),
        ).pack(pady=(20, 5))

        tk.Label(
            self.root,
            text=(
                "Escolha a pasta com as AEs (Anulação de Empenho), a "
                "pasta com os documentos principais (DOC_XXXX) já "
                "renomeados, e uma pasta de saída NOVA. O programa lê "
                "cada AE, procura o documento com a mesma ficha e "
                "empenho, e salva uma cópia mesclada na pasta de saída - "
                "os arquivos originais nunca são alterados ou apagados."
            ),
            font=("Segoe UI", 9),
            fg="gray30",
            wraplength=500,
            justify="left",
        ).pack(pady=(0, 15), padx=20)

        # --- Pasta das AEs ---
        pasta_ae_frame = tk.Frame(self.root)
        pasta_ae_frame.pack(pady=5, padx=20, fill="x")

        self.pasta_ae_var = tk.StringVar(value="Pasta das AEs: nenhuma selecionada")
        tk.Label(
            pasta_ae_frame,
            textvariable=self.pasta_ae_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=340,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_ae_frame,
            text="Escolher pasta...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_ae,
        ).pack(side="right", padx=5)

        teste_frame = tk.Frame(self.root)
        teste_frame.pack(pady=(0, 5), padx=20, fill="x")
        tk.Label(
            teste_frame,
            text="",
        ).pack(side="left", fill="x", expand=True)
        tk.Button(
            teste_frame,
            text="(ou testar com 1 arquivo só)",
            font=("Segoe UI", 8),
            command=self._selecionar_uma_ae_teste,
        ).pack(side="right", padx=5)

        # --- Pasta dos DOCs ---
        pasta_docs_frame = tk.Frame(self.root)
        pasta_docs_frame.pack(pady=5, padx=20, fill="x")

        self.pasta_docs_ae_var = tk.StringVar(value="Pasta dos DOCs: nenhuma selecionada")
        tk.Label(
            pasta_docs_frame,
            textvariable=self.pasta_docs_ae_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=340,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_docs_frame,
            text="Escolher pasta...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_docs_ae,
        ).pack(side="right", padx=5)

        # --- Pasta de saída ---
        pasta_saida_frame = tk.Frame(self.root)
        pasta_saida_frame.pack(pady=5, padx=20, fill="x")

        self.pasta_saida_ae_var = tk.StringVar(value="Pasta de saída: nenhuma selecionada")
        tk.Label(
            pasta_saida_frame,
            textvariable=self.pasta_saida_ae_var,
            font=("Segoe UI", 9),
            fg="darkblue",
            wraplength=340,
            justify="left",
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            pasta_saida_frame,
            text="Escolher pasta...",
            font=("Segoe UI", 9),
            command=self._selecionar_pasta_saida_ae,
        ).pack(side="right", padx=5)

        tk.Button(
            self.root,
            text="Processar anexações",
            font=("Segoe UI", 11),
            bg="#2e7d32",
            fg="white",
            command=self._executar_anexacao_ae,
        ).pack(pady=15)

        resultado_frame = tk.Frame(self.root)
        resultado_frame.pack(padx=20, pady=(5, 10), fill="both", expand=True)

        self.resultado_ae_text = tk.Text(
            resultado_frame, font=("Consolas", 9), state="disabled", wrap="word"
        )
        self.resultado_ae_text.pack(side="left", fill="both", expand=True)
        scrollbar = tk.Scrollbar(resultado_frame, command=self.resultado_ae_text.yview)
        scrollbar.pack(side="right", fill="y")
        self.resultado_ae_text.config(yscrollcommand=scrollbar.set)

        tk.Button(
            self.root,
            text="Voltar",
            font=("Segoe UI", 11),
            command=self._montar_tela_inicial,
        ).pack(pady=10)

    def _selecionar_pasta_ae(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta com as AEs")
        if not pasta:
            return
        self.pasta_ae = pasta
        self.pasta_ae_var.set(f"Pasta das AEs: {pasta}")

    def _selecionar_uma_ae_teste(self):
        caminho = filedialog.askopenfilename(
            title="Selecione UMA AE para testar",
            filetypes=[("Arquivos PDF", "*.pdf")],
        )
        if not caminho:
            return
        self.pasta_ae = caminho  # guarda o arquivo, não a pasta
        self.pasta_ae_var.set(f"AE única (teste): {os.path.basename(caminho)}")

    def _selecionar_pasta_docs_ae(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta com os documentos (DOC_XXXX)")
        if not pasta:
            return
        self.pasta_docs_ae = pasta
        self.pasta_docs_ae_var.set(f"Pasta dos DOCs: {pasta}")

    def _selecionar_pasta_saida_ae(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta de saída (nova, separada)")
        if not pasta:
            return
        self.pasta_saida_ae = pasta
        self.pasta_saida_ae_var.set(f"Pasta de saída: {pasta}")

    def _escrever_resultado_ae(self, texto):
        self.resultado_ae_text.config(state="normal")
        self.resultado_ae_text.delete("1.0", "end")
        self.resultado_ae_text.insert("1.0", texto)
        self.resultado_ae_text.config(state="disabled")

    def _executar_anexacao_ae(self):
        if not self.pasta_ae or not self.pasta_docs_ae or not self.pasta_saida_ae:
            messagebox.showwarning(
                "Faltam pastas",
                "Selecione as três opções (AE(s), DOCs e saída) antes de processar.",
            )
            return

        if self.pasta_saida_ae in (self.pasta_ae, self.pasta_docs_ae):
            messagebox.showwarning(
                "Pasta de saída inválida",
                "A pasta de saída precisa ser diferente das pastas de AEs e DOCs, "
                "para nunca sobrescrever os originais.",
            )
            return

        try:
            if os.path.isfile(self.pasta_ae):
                # modo teste: só uma AE
                resultados = [processar_uma_ae(self.pasta_ae, self.pasta_docs_ae, self.pasta_saida_ae)]
            else:
                resultados = processar_lote_ae(self.pasta_ae, self.pasta_docs_ae, self.pasta_saida_ae)
        except Exception as e:
            messagebox.showerror("Erro ao processar", f"Não consegui processar:\n{e}")
            return

        if not resultados:
            self._escrever_resultado_ae("Nenhum arquivo AE_*.pdf encontrado na pasta selecionada.")
            return

        ok = [r for r in resultados if r["status"] == "ok"]
        revisao = [r for r in resultados if r["status"] == "revisao_manual"]
        erro = [r for r in resultados if r["status"] == "erro"]

        linhas = [
            f"Processadas {len(resultados)} AE(s): {len(ok)} anexadas, "
            f"{len(revisao)} precisam de revisão manual, {len(erro)} com erro.",
            "",
        ]

        if ok:
            linhas.append("===== ANEXADAS COM SUCESSO =====")
            for r in ok:
                linhas.append(
                    f"    {r['arquivo']} (ficha {r['ficha']}, empenho {r['empenho']}) "
                    f"→ {os.path.basename(r['arquivo_gerado'])} "
                    f"(AE original renomeada para {r['ae_marcada_como']})"
                )
            linhas.append("")

        if revisao:
            linhas.append("⚠ PRECISAM DE REVISÃO MANUAL:")
            for r in revisao:
                linhas.append(f"    {r['arquivo']} — {r['motivo']}")
                if "candidatos" in r:
                    for c in r["candidatos"]:
                        linhas.append(f"        candidato: {os.path.basename(c)}")
            linhas.append("")

        if erro:
            linhas.append("❌ ERROS:")
            for r in erro:
                linhas.append(f"    {r['arquivo']} — {r['motivo']}")

        self._escrever_resultado_ae("\n".join(linhas))

    def _selecionar_pasta_calculadora(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta com os PDFs escaneados")
        if not pasta:
            return
        self.pasta_calculadora = pasta
        self.pasta_calculadora_var.set(pasta)

    def _escrever_resultado(self, texto):
        self.resultado_text.config(state="normal")
        self.resultado_text.delete("1.0", "end")
        self.resultado_text.insert("1.0", texto)
        self.resultado_text.config(state="disabled")

    def _calcular_e_mostrar_divisao(self):
        if not self.pasta_calculadora:
            messagebox.showwarning("Escolha uma pasta", "Selecione a pasta com os PDFs primeiro.")
            return

        try:
            alvo = int(self.alvo_paginas_var.get().strip())
            if alvo <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "Alvo inválido", "Digite um número inteiro maior que zero para o alvo de folhas."
            )
            return

        try:
            grupos, erros, nao_reconhecidos = calcular_divisao_pastas_fisicas(
                self.pasta_calculadora, alvo
            )
        except Exception as e:
            messagebox.showerror("Erro", f"Não consegui ler a pasta:\n{e}")
            return

        if not grupos and not erros and not nao_reconhecidos:
            self._escrever_resultado("Nenhum PDF encontrado nessa pasta.")
            return

        linhas = []
        total_geral = 0
        for i, (arquivos, soma) in enumerate(grupos, start=1):
            diferenca = soma - alvo
            sinal = "+" if diferenca >= 0 else ""
            linhas.append(f"===== PASTA {i}  —  {soma} folhas ({sinal}{diferenca} do alvo) =====")
            for nome, paginas in arquivos:
                linhas.append(f"    {nome}   ({paginas} folhas)")
            linhas.append("")
            total_geral += soma

        linhas.append(f"Total geral: {total_geral} folhas em {len(grupos)} pasta(s).")

        if erros:
            linhas.append("")
            linhas.append("⚠ Arquivos que NÃO entraram no cálculo (erro ao ler):")
            for nome, msg in erros:
                linhas.append(f"    {nome} — {msg}")

        if nao_reconhecidos:
            linhas.append("")
            linhas.append(
                "⚠ Arquivos SEM número reconhecível no nome (provavelmente "
                "ainda não renomeados) - ficaram de FORA da ordenação "
                "automática, posicione-os manualmente:"
            )
            for nome in nao_reconhecidos:
                linhas.append(f"    {nome}")

        self._escrever_resultado("\n".join(linhas))