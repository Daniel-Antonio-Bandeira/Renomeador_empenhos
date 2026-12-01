"use strict";

/* Renomeador de Empenhos - aba "Ferramentas" (dividir, juntar e girar PDF manualmente).
   Carregado depois do app.js: usa h(), api(), aviso(), tick(), S e renderizar() de lá. */

/* ---------- abas do topo ---------- */

function definirAba(aba) {
  S.aba = aba;
  for (const [nome, id] of [["monitor", "aba-monitor"], ["ferramentas", "aba-ferramentas"]]) {
    const botao = document.getElementById(id);
    botao.classList.toggle("ativo", nome === aba);
    botao.setAttribute("aria-pressed", String(nome === aba));
  }
  renderizar();
}

document.getElementById("aba-monitor").addEventListener("click", () => definirAba("monitor"));
document.getElementById("aba-ferramentas").addEventListener("click", () => definirAba("ferramentas"));

/* ---------- tela: ferramentas (dividir, juntar e girar) ---------- */

S.ferrModo = "dividir";   // sub-aba aberta
S.ferrLista = [];         // PDFs escolhidos para juntar (sobrevive à troca de aba)

function montarFerramentas() {
  const conteudo = h("div", {});
  const botoes = {};

  function abrir(modo) {
    S.ferrModo = modo;
    for (const [nome, botao] of Object.entries(botoes)) {
      botao.classList.toggle("ativo", nome === modo);
      botao.setAttribute("aria-pressed", String(nome === modo));
    }
    conteudo.replaceChildren();
    if (modo === "juntar") montarJuntar(conteudo);
    else if (modo === "girar") montarGirar(conteudo);
    else montarDividir(conteudo);
  }

  for (const [modo, rotulo] of [["dividir", "Dividir PDF"], ["juntar", "Juntar PDFs"], ["girar", "Girar páginas"]]) {
    botoes[modo] = h("button", { class: "btn btn-aba", type: "button", onclick: () => abrir(modo) }, rotulo);
  }

  app.append(h("div", { class: "ferr-abas" }, botoes.dividir, botoes.juntar, botoes.girar), conteudo);
  abrir(S.ferrModo);
}

/* ---------- escolher o PDF (usado por Dividir e Girar) ---------- */

// Cartão "Escolher PDF" + a área onde cada ferramenta mostra o resto da tela.
// `endpoint` confere o PDF; `aoCarregar(info)` roda quando ele abre sem erro.
function criarSeletor(titulo, subtitulo, endpoint, aoCarregar) {
  const pastaMonitorada = S.estado && S.estado.pasta;

  const campoCaminho = h("input", {
    id: "ferr-caminho", type: "text", class: "campo campo-mono", autocomplete: "off", spellcheck: "false",
    placeholder: "Ex: C:\\Scanner\\Empenhos\\lote.pdf",
  });
  const msgCarregar = h("p", { class: "erro-form", role: "alert" });
  const btnEscolher = h("button", { class: "btn btn-primario", type: "button" }, "Escolher PDF no computador…");
  const btnCarregar = h("button", { class: "btn", type: "submit" }, "Carregar");
  const area = h("div", { class: "ferr-area" });

  async function carregar() {
    msgCarregar.textContent = "";
    area.replaceChildren();
    btnCarregar.disabled = true;
    const r = await api(endpoint, { caminho: campoCaminho.value });
    btnCarregar.disabled = false;
    if (!r.ok) {
      msgCarregar.textContent = r.dados.erro || "Não consegui abrir esse PDF.";
      return;
    }
    campoCaminho.value = r.dados.caminho;
    aoCarregar(r.dados);
  }

  // Abre a janela de arquivos do Windows (quem abre é o programa, não o navegador).
  async function escolher() {
    msgCarregar.textContent = "";
    btnEscolher.disabled = true;
    btnEscolher.textContent = "Aguardando a janela de arquivos…";
    const r = await api("/api/ferramentas/escolher-pdf", {});
    btnEscolher.disabled = false;
    btnEscolher.textContent = "Escolher PDF no computador…";
    if (!r.ok) { msgCarregar.textContent = r.dados.erro || "Não consegui abrir a janela de arquivos."; return; }
    if (!r.dados.caminho) return;   // o usuário cancelou
    campoCaminho.value = r.dados.caminho;
    await carregar();
  }
  btnEscolher.addEventListener("click", escolher);

  const cartao = h(
    "form",
    { class: "cartao", onsubmit: (ev) => { ev.preventDefault(); carregar(); } },
    h("h2", {}, titulo),
    h("p", { class: "sub" }, subtitulo),
    h("div", { class: "acoes", style: "margin-top:0" }, btnEscolher),
    h("label", { class: "rotulo", for: "ferr-caminho" }, "Ou cole o caminho do PDF"),
    h("div", { class: "linha-campo" }, campoCaminho, btnCarregar),
    h("p", { class: "dica" },
      "No Explorer: Shift + botão direito no arquivo > Copiar como caminho." +
      (pastaMonitorada ? ` Pasta monitorada agora: ${pastaMonitorada}` : "")),
    msgCarregar
  );

  return {
    cartao,
    area,
    escolher,
    limpar() { campoCaminho.value = ""; area.replaceChildren(); },
    focar() { btnEscolher.focus(); },
  };
}

// "3, 5-7" a partir de [3, 5, 6, 7]
function compactarPaginas(lista) {
  const ordenada = [...lista].sort((a, b) => a - b);
  const grupos = [];
  let ini = null, ant = null;
  for (const n of ordenada) {
    if (ini === null) { ini = ant = n; continue; }
    if (n === ant + 1) { ant = n; continue; }
    grupos.push(ini === ant ? `${ini}` : `${ini}-${ant}`);
    ini = ant = n;
  }
  if (ini !== null) grupos.push(ini === ant ? `${ini}` : `${ini}-${ant}`);
  return grupos.join(", ");
}

/* ---------- dividir ---------- */

function montarDividir(raiz) {
  const sel = criarSeletor(
    "Dividir PDF",
    "Escolha um PDF e defina quais páginas formam cada arquivo novo.",
    "/api/ferramentas/pdf-info",
    (info) => mostrarDivisao(info));

  function mostrarDivisao(info) {
    const total = info.paginas;
    // Cada intervalo: página inicial e final (null = campo vazio).
    const intervalos = [{ ini: 1, fim: total }];
    const refs = [];   // por intervalo: elementos que mudam durante a digitação

    const listaEl = h("div", { class: "intervalos" });
    const resumo = h("p", { class: "dica", "aria-live": "polite" });
    const marcaMover = h("input", { type: "checkbox", id: "ferr-mover", checked: true });
    const msg = h("p", { class: "erro-form", role: "alert" });
    const btnDividir = h("button", { class: "btn btn-primario", type: "submit" }, "Dividir PDF");
    const btnAdicionar = h("button", { class: "btn btn-add", type: "button" }, "+ Adicionar intervalo");

    function campoNumero(id, valor, aoMudar) {
      const el = h("input", {
        id, type: "number", min: "1", max: String(total), step: "1", inputmode: "numeric",
        class: "campo campo-mono", value: valor == null ? "" : String(valor),
      });
      el.addEventListener("input", () => {
        const texto = el.value.trim();
        aoMudar(texto === "" ? null : parseInt(texto, 10));
      });
      return el;
    }

    // Mesmas regras do servidor (o servidor continua sendo quem decide de verdade).
    function validar() {
      const erros = intervalos.map(() => "");
      intervalos.forEach((v, i) => {
        if (v.ini == null || v.fim == null || Number.isNaN(v.ini) || Number.isNaN(v.fim)) erros[i] = "Preencha as duas páginas.";
        else if (v.ini < 1 || v.fim < 1) erros[i] = "As páginas começam em 1.";
        else if (v.ini > v.fim) erros[i] = "A página inicial é maior que a final.";
        else if (v.fim > total) erros[i] = `O PDF só tem ${total} página(s).`;
      });
      for (let i = 0; i < intervalos.length; i++) {
        if (erros[i]) continue;
        for (let j = i + 1; j < intervalos.length; j++) {
          if (erros[j]) continue;
          const a = intervalos[i], b = intervalos[j];
          if (a.ini <= b.fim && b.ini <= a.fim) erros[j] = `Repete páginas do intervalo ${i + 1}.`;
        }
      }
      return erros;
    }

    function paginasLivres() {
      const usadas = new Set();
      for (const v of intervalos) for (let p = v.ini; p <= v.fim; p++) usadas.add(p);
      const grupos = [];
      let inicio = null;
      for (let p = 1; p <= total + 1; p++) {
        const livre = p <= total && !usadas.has(p);
        if (livre && inicio === null) inicio = p;
        if (!livre && inicio !== null) { grupos.push(inicio === p - 1 ? `${inicio}` : `${inicio}-${p - 1}`); inicio = null; }
      }
      return grupos.join(", ");
    }

    function atualizar() {
      const erros = validar();
      refs.forEach((r, i) => {
        r.erro.textContent = erros[i];
        r.caixa.classList.toggle("invalido", !!erros[i]);
      });
      const ok = erros.every((e) => !e);
      btnDividir.disabled = !ok;
      btnDividir.textContent = ok && intervalos.length > 1 ? `Dividir em ${intervalos.length} arquivos` : "Dividir PDF";
      if (!ok) resumo.textContent = "Corrija os intervalos destacados para continuar.";
      else {
        const livres = paginasLivres();
        resumo.textContent = livres
          ? `Páginas que ficam de fora dos arquivos novos: ${livres}.`
          : "Todas as páginas entram nos arquivos novos.";
      }
    }

    function desenhar(focarUltimo) {
      listaEl.replaceChildren();
      refs.length = 0;
      intervalos.forEach((v, i) => {
        const ini = campoNumero(`ferr-ini-${i}`, v.ini, (n) => { v.ini = n; atualizar(); });
        const fim = campoNumero(`ferr-fim-${i}`, v.fim, (n) => { v.fim = n; atualizar(); });
        const erro = h("p", { class: "intervalo-erro", role: "alert" });
        const remover = h("button", {
          class: "btn btn-pequeno btn-quieto", type: "button", title: "Remover este intervalo",
          "aria-label": `Remover intervalo ${i + 1}`, disabled: intervalos.length === 1,
          onclick: () => { intervalos.splice(i, 1); desenhar(false); },
        }, "✕");
        const caixa = h("div", { class: "intervalo" },
          h("div", { class: "intervalo-topo" }, h("strong", {}, `Intervalo ${i + 1}`), remover),
          h("div", { class: "intervalo-campos" },
            h("label", { class: "campo-num" }, h("span", {}, "a partir da página"), ini),
            h("label", { class: "campo-num" }, h("span", {}, "para"), fim)),
          erro);
        refs.push({ caixa, erro, ini });
        listaEl.append(caixa);
      });
      atualizar();
      if (focarUltimo) {
        listaEl.scrollTop = listaEl.scrollHeight;
        refs[refs.length - 1].ini.focus();
        refs[refs.length - 1].ini.select();
      }
    }

    btnAdicionar.addEventListener("click", () => {
      const ultimo = intervalos[intervalos.length - 1];
      const proximo = ultimo && Number.isInteger(ultimo.fim) ? Math.min(ultimo.fim + 1, total) : 1;
      intervalos.push({ ini: proximo, fim: total });
      desenhar(true);
    });

    const form = h(
      "form",
      {
        class: "cartao painel-form",
        onsubmit: async (ev) => {
          ev.preventDefault();
          if (btnDividir.disabled) return;
          msg.textContent = "";
          btnDividir.disabled = true;
          const r = await api("/api/ferramentas/dividir", {
            caminho: info.caminho,
            faixas: intervalos.map((v) => `${v.ini}-${v.fim}`).join(", "),
            mover_original: marcaMover.checked,
          });
          if (!r.ok) { msg.textContent = r.dados.erro || "Não consegui dividir o PDF."; atualizar(); return; }
          mostrarResultado(r.dados);
          tick();   // atualiza o Histórico do painel
        },
      },
      h("div", { class: "muted", style: "font-size:12px" }, "Arquivo"),
      h("div", { style: "font-weight:600;word-break:break-all" }, info.nome),
      h("div", { class: "muted", style: "font-size:13px" },
        total === 1 ? "1 página" : `${total} páginas`),
      h("h3", { class: "titulo-secao" }, "Intervalos de páginas"),
      h("p", { class: "dica", style: "margin-top:0" }, "Cada intervalo vira um PDF novo."),
      listaEl,
      btnAdicionar,
      resumo,
      h("label", { class: "opcao" }, marcaMover, h("span", {},
        h("strong", {}, "Guardar o PDF original na subpasta “_originais”"),
        h("br"),
        h("span", { class: "dica" }, "Recomendado: evita que o original fique na pasta monitorada. Nada é apagado."))),
      msg,
      h("div", { class: "acoes" }, btnDividir)
    );

    sel.area.replaceChildren(
      h("div", { class: "revisao" },
        h("iframe", {
          class: "pdf", title: "PDF a dividir",
          src: `/api/ferramentas/pdf?caminho=${encodeURIComponent(info.caminho)}#view=FitH`,
        }),
        form)
    );
    desenhar(false);
    refs[0].ini.focus();
  }

  function mostrarResultado(res) {
    const itens = res.arquivos.map((a) =>
      h("li", {},
        h("div", { class: "pendente-nome mono" }, a.nome),
        h("div", { class: "muted", style: "font-size:13px" }, a.paginas === 1 ? "1 página" : `${a.paginas} páginas`)));

    sel.area.replaceChildren(
      h("div", { class: "cartao" },
        h("h2", {}, res.arquivos.length === 1 ? "1 arquivo criado" : `${res.arquivos.length} arquivos criados`),
        res.nao_usadas
          ? h("p", { class: "alerta" }, `Páginas que ficaram fora dos arquivos: ${res.nao_usadas}.`)
          : null,
        res.aviso ? h("p", { class: "alerta" }, res.aviso) : null,
        res.original_movido
          ? h("p", { class: "sub" }, `O PDF original foi guardado em ${res.original_movido}.`)
          : null,
        h("ul", { class: "lista" }, itens),
        h("div", { class: "acoes" },
          h("button", {
            class: "btn btn-primario", type: "button",
            onclick: () => { sel.limpar(); sel.escolher(); },
          }, "Dividir outro PDF")))
    );
    aviso(res.arquivos.length === 1 ? "1 arquivo criado." : `${res.arquivos.length} arquivos criados.`);
  }

  raiz.append(sel.cartao, sel.area);
  sel.focar();
}

/* ---------- girar páginas ---------- */

function montarGirar(raiz) {
  const sel = criarSeletor(
    "Girar páginas",
    "Escolha um PDF, gire as páginas que estão de lado ou de cabeça para baixo e salve.",
    "/api/ferramentas/girar-info",
    (info) => mostrarGiro(info));

  const ROTULO = { 0: "", 90: "↻ 90°", 180: "180°", 270: "↺ 90°" };

  function mostrarGiro(info) {
    const paginas = info.paginas;
    const giro = {};      // número da página -> 0 | 90 | 180 | 270 (quanto girar a partir de como está)
    const visual = {};    // ângulo acumulado só para o desenho (evita o ícone "voltar girando")
    const refs = {};      // número -> { cartao, forma, rotulo }
    for (const p of paginas) { giro[p.numero] = 0; visual[p.numero] = 0; }

    const infoDeitadas = h("p", { class: "dica", "aria-live": "polite" });
    const resumo = h("p", { class: "dica", "aria-live": "polite" });
    const marcaGuardar = h("input", { type: "checkbox", id: "girar-guardar", checked: true });
    const msg = h("p", { class: "erro-form", role: "alert" });
    const btnSalvar = h("button", { class: "btn btn-primario", type: "submit", disabled: true }, "Salvar PDF corrigido");
    const grade = h("div", { class: "grade-paginas" });

    function deitadaAgora(p) {
      const troca = giro[p.numero] === 90 || giro[p.numero] === 270;
      return troca ? p.altura > p.largura : p.largura > p.altura;
    }

    function atualizarCartao(numero) {
      const r = refs[numero];
      r.forma.style.transform = `rotate(${visual[numero]}deg)`;
      r.rotulo.textContent = ROTULO[giro[numero]];
      r.cartao.classList.toggle("girada", giro[numero] !== 0);
    }

    function atualizarResumo() {
      const deitadas = paginas.filter(deitadaAgora).map((p) => p.numero);
      infoDeitadas.textContent = deitadas.length
        ? `Páginas deitadas agora (mais largas que altas): ${compactarPaginas(deitadas)}.`
        : "Nenhuma página deitada (mais larga que alta).";
      const giradas = Object.keys(giro).map(Number).filter((n) => giro[n] !== 0);
      resumo.textContent = giradas.length
        ? `Páginas que serão giradas: ${compactarPaginas(giradas)}.`
        : "Nenhum giro marcado ainda. Use ↺ e ↻ nas páginas ou os atalhos acima.";
      btnSalvar.disabled = !giradas.length;
      btnSalvar.textContent = giradas.length
        ? `Salvar PDF com ${giradas.length} página(s) girada(s)`
        : "Salvar PDF corrigido";
    }

    function girar(numero, delta) {
      giro[numero] = (giro[numero] + delta) % 360;
      visual[numero] += delta === 270 ? -90 : delta;
      atualizarCartao(numero);
      atualizarResumo();
    }

    function girarVarias(filtro, delta) {
      for (const p of paginas) if (filtro(p)) girar(p.numero, delta);
    }

    function desfazer() {
      for (const p of paginas) { giro[p.numero] = 0; visual[p.numero] = 0; atualizarCartao(p.numero); }
      atualizarResumo();
    }

    function criarCartao(p) {
      const maior = Math.max(p.largura, p.altura) || 1;
      const forma = h("div", {
        class: "pg-forma",
        style: `width:${Math.max(8, Math.round(34 * p.largura / maior))}px;height:${Math.max(8, Math.round(34 * p.altura / maior))}px`,
      }, h("span", { class: "pg-topo" }));
      const rotulo = h("div", { class: "pg-rotulo" });
      const cartao = h("div", { class: "pg-cartao" },
        h("div", { class: "pg-caixa" }, forma),
        h("div", { class: "pg-numero" }, `Página ${p.numero}`),
        rotulo,
        h("div", { class: "pg-botoes" },
          h("button", {
            class: "btn btn-pequeno", type: "button", title: "Girar para a esquerda",
            "aria-label": `Girar a página ${p.numero} para a esquerda`, onclick: () => girar(p.numero, 270),
          }, "↺"),
          h("button", {
            class: "btn btn-pequeno", type: "button", title: "Girar para a direita",
            "aria-label": `Girar a página ${p.numero} para a direita`, onclick: () => girar(p.numero, 90),
          }, "↻")));
      refs[p.numero] = { cartao, forma, rotulo };
      return cartao;
    }

    function mostrarResultado(res) {
      sel.area.replaceChildren(
        h("div", { class: "revisao" },
          h("iframe", {
            class: "pdf", title: "PDF corrigido",
            src: `/api/ferramentas/pdf?caminho=${encodeURIComponent(res.caminho)}&t=${Date.now()}#view=FitH`,
          }),
          h("div", { class: "cartao painel-form" },
            h("h2", {}, "PDF corrigido"),
            h("div", { class: "pendente-nome mono" }, res.nome),
            h("p", { class: "sub" }, `${res.paginas_giradas} página(s) girada(s). Confira o resultado ao lado.`),
            res.original_movido
              ? h("p", { class: "sub" }, `O original foi guardado em ${res.original_movido}.`)
              : null,
            res.aviso ? h("p", { class: "alerta" }, res.aviso) : null,
            h("div", { class: "acoes" },
              h("button", {
                class: "btn btn-primario", type: "button",
                onclick: () => { sel.limpar(); sel.escolher(); },
              }, "Girar outro PDF"))))
      );
      aviso("PDF corrigido: " + res.nome);
    }

    for (const p of paginas) grade.append(criarCartao(p));

    const form = h(
      "form",
      {
        class: "cartao painel-form",
        onsubmit: async (ev) => {
          ev.preventDefault();
          if (btnSalvar.disabled) return;
          msg.textContent = "";
          btnSalvar.disabled = true;
          const giros = {};
          for (const [n, g] of Object.entries(giro)) if (g) giros[n] = g;
          const r = await api("/api/ferramentas/girar", {
            caminho: info.caminho, giros, guardar_original: marcaGuardar.checked,
          });
          if (!r.ok) { msg.textContent = r.dados.erro || "Não consegui girar o PDF."; atualizarResumo(); return; }
          mostrarResultado(r.dados);
          tick();   // atualiza o Histórico do painel
        },
      },
      h("div", { class: "muted", style: "font-size:12px" }, "Arquivo"),
      h("div", { style: "font-weight:600;word-break:break-all" }, info.nome),
      h("div", { class: "muted", style: "font-size:13px" }, info.total === 1 ? "1 página" : `${info.total} páginas`),
      h("h3", { class: "titulo-secao" }, "Atalhos"),
      infoDeitadas,
      h("div", { class: "atalhos-giro" },
        h("button", { class: "btn btn-pequeno", type: "button", onclick: () => girarVarias(deitadaAgora, 90) }, "Girar as deitadas ↻"),
        h("button", { class: "btn btn-pequeno", type: "button", onclick: () => girarVarias(deitadaAgora, 270) }, "Girar as deitadas ↺"),
        h("button", { class: "btn btn-pequeno", type: "button", onclick: () => girarVarias(() => true, 90) }, "Girar todas ↻"),
        h("button", { class: "btn btn-pequeno", type: "button", onclick: () => girarVarias(() => true, 270) }, "Girar todas ↺"),
        h("button", { class: "btn btn-pequeno btn-quieto", type: "button", onclick: desfazer }, "Desfazer giros")),
      h("h3", { class: "titulo-secao" }, "Páginas"),
      h("p", { class: "dica", style: "margin-top:0" },
        "O desenho mostra o formato e o lado de cima (▼) de cada página. Confira o conteúdo no PDF ao lado. ↻ gira para a direita e ↺ para a esquerda."),
      grade,
      resumo,
      h("label", { class: "opcao" }, marcaGuardar, h("span", {},
        h("strong", {}, "Guardar o original na subpasta “_originais”"),
        h("br"),
        h("span", { class: "dica" },
          "O PDF corrigido fica com o nome original. Desmarcando, o original não é mexido e o corrigido recebe o final “_girado”."))),
      msg,
      h("div", { class: "acoes" }, btnSalvar)
    );

    sel.area.replaceChildren(
      h("div", { class: "revisao" },
        h("iframe", {
          class: "pdf", title: "PDF a girar",
          src: `/api/ferramentas/pdf?caminho=${encodeURIComponent(info.caminho)}#view=FitH`,
        }),
        form)
    );
    atualizarResumo();
  }

  raiz.append(sel.cartao, sel.area);
  sel.focar();
}

/* ---------- juntar ---------- */

function montarJuntar(raiz) {
  const pastaMonitorada = S.estado && S.estado.pasta;

  const campoCaminhos = h("textarea", {
    id: "juntar-caminhos", class: "campo campo-mono", rows: "3", spellcheck: "false",
    placeholder: "Um caminho por linha. Ex:\nC:\\Scanner\\Empenhos\\parte1.pdf\nC:\\Scanner\\Empenhos\\parte2.pdf",
  });
  const campoPasta = h("input", {
    id: "juntar-pasta", type: "text", class: "campo campo-mono", autocomplete: "off", spellcheck: "false",
    placeholder: "Ex: C:\\Scanner\\Empenhos", value: pastaMonitorada || "",
  });
  const msgAdicionar = h("p", { class: "erro-form", role: "alert" });
  const btnEscolher = h("button", { class: "btn btn-primario", type: "button" }, "Escolher PDFs no computador…");
  const btnAdicionar = h("button", { class: "btn", type: "button" }, "Adicionar à lista");
  const btnPasta = h("button", { class: "btn", type: "button" }, "Adicionar todos os PDFs da pasta");

  const listaEl = h("ul", { class: "lista lista-juntar" });
  const resumo = h("p", { class: "sub" });
  const campoNome = h("input", {
    id: "juntar-nome", type: "text", class: "campo campo-mono", autocomplete: "off", spellcheck: "false",
    placeholder: "Deixe em branco para usar o nome do primeiro + _unido",
  });
  const marcaMover = h("input", { type: "checkbox", id: "juntar-mover" });
  const msgJuntar = h("p", { class: "erro-form", role: "alert" });
  const btnJuntar = h("button", { class: "btn btn-primario", type: "submit" }, "Juntar PDFs");
  const btnLimpar = h("button", { class: "btn btn-quieto", type: "button" }, "Limpar lista");
  const areaResultado = h("div", { class: "ferr-area" });

  function chave(caminho) { return caminho.toLowerCase(); }

  function mover(i, delta) {
    const j = i + delta;
    if (j < 0 || j >= S.ferrLista.length) return;
    [S.ferrLista[i], S.ferrLista[j]] = [S.ferrLista[j], S.ferrLista[i]];
    desenhar();
  }

  function desenhar() {
    const lista = S.ferrLista;
    listaEl.replaceChildren();
    if (!lista.length) {
      listaEl.append(h("li", { class: "vazio" }, "Nenhum PDF na lista ainda."));
    }
    lista.forEach((a, i) => {
      listaEl.append(
        h("li", { class: "item-juntar" },
          h("span", { class: "item-ordem" }, String(i + 1)),
          h("div", { class: "item-info" },
            h("div", { class: "pendente-nome mono" }, a.nome),
            h("div", { class: "muted", style: "font-size:12px;word-break:break-all" },
              `${a.paginas === 1 ? "1 página" : a.paginas + " páginas"} · ${a.caminho}`)),
          h("div", { class: "item-acoes" },
            h("button", {
              class: "btn btn-pequeno", type: "button", title: "Subir", "aria-label": `Subir ${a.nome}`,
              disabled: i === 0, onclick: () => mover(i, -1),
            }, "↑"),
            h("button", {
              class: "btn btn-pequeno", type: "button", title: "Descer", "aria-label": `Descer ${a.nome}`,
              disabled: i === lista.length - 1, onclick: () => mover(i, 1),
            }, "↓"),
            h("a", {
              class: "btn btn-pequeno btn-quieto", target: "_blank", rel: "noopener",
              href: `/api/ferramentas/pdf?caminho=${encodeURIComponent(a.caminho)}`,
            }, "Ver"),
            h("button", {
              class: "btn btn-pequeno btn-perigo", type: "button", title: "Tirar da lista",
              "aria-label": `Tirar ${a.nome} da lista`,
              onclick: () => { S.ferrLista.splice(i, 1); desenhar(); },
            }, "✕")))
      );
    });

    const total = lista.reduce((soma, a) => soma + a.paginas, 0);
    resumo.textContent = lista.length
      ? `${lista.length} arquivo(s), ${total} página(s) no total. A ordem da lista é a ordem das páginas no PDF final.`
      : "Adicione os PDFs na ordem em que devem ficar. Depois você pode reorganizar com as setas.";
    btnJuntar.disabled = lista.length < 2;
    btnJuntar.textContent = lista.length >= 2 ? `Juntar ${lista.length} PDFs` : "Juntar PDFs";
    btnLimpar.disabled = !lista.length;
  }

  function incorporar(arquivos, erros) {
    const existentes = new Set(S.ferrLista.map((a) => chave(a.caminho)));
    let repetidos = 0;
    for (const a of arquivos) {
      if (existentes.has(chave(a.caminho))) { repetidos++; continue; }
      existentes.add(chave(a.caminho));
      S.ferrLista.push(a);
    }
    const avisos = [...erros];
    if (repetidos) avisos.push(`${repetidos} arquivo(s) já estavam na lista e foram ignorados.`);
    msgAdicionar.textContent = avisos.join(" ");
    desenhar();
  }

  // Abre a janela de arquivos do Windows (quem abre é o programa, não o navegador).
  btnEscolher.addEventListener("click", async () => {
    msgAdicionar.textContent = "";
    btnEscolher.disabled = true;
    btnEscolher.textContent = "Aguardando a janela de arquivos…";
    const r = await api("/api/ferramentas/escolher-pdfs", {});
    btnEscolher.disabled = false;
    btnEscolher.textContent = "Escolher PDFs no computador…";
    if (!r.ok) { msgAdicionar.textContent = r.dados.erro || "Não consegui abrir a janela de arquivos."; return; }
    if (!r.dados.caminhos.length) return;   // o usuário cancelou
    const info = await api("/api/ferramentas/juntar-info", { caminhos: r.dados.caminhos });
    if (!info.ok) { msgAdicionar.textContent = info.dados.erro || "Não consegui conferir os arquivos."; return; }
    incorporar(info.dados.arquivos, info.dados.erros);
  });

  btnAdicionar.addEventListener("click", async () => {
    msgAdicionar.textContent = "";
    const caminhos = campoCaminhos.value.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    if (!caminhos.length) { msgAdicionar.textContent = "Cole pelo menos um caminho."; return; }
    btnAdicionar.disabled = true;
    const r = await api("/api/ferramentas/juntar-info", { caminhos });
    btnAdicionar.disabled = false;
    if (!r.ok) { msgAdicionar.textContent = r.dados.erro || "Não consegui conferir os arquivos."; return; }
    incorporar(r.dados.arquivos, r.dados.erros);
    if (!r.dados.erros.length) campoCaminhos.value = "";
  });

  btnPasta.addEventListener("click", async () => {
    msgAdicionar.textContent = "";
    btnPasta.disabled = true;
    const r = await api("/api/ferramentas/listar-pasta", { pasta: campoPasta.value });
    btnPasta.disabled = false;
    if (!r.ok) { msgAdicionar.textContent = r.dados.erro || "Não consegui ler a pasta."; return; }
    incorporar(r.dados.arquivos, r.dados.erros);
  });

  btnLimpar.addEventListener("click", () => {
    if (!confirm("Tirar todos os arquivos da lista? Os PDFs não são apagados.")) return;
    S.ferrLista = [];
    msgJuntar.textContent = "";
    desenhar();
  });

  async function juntar(ev) {
    ev.preventDefault();
    msgJuntar.textContent = "";
    btnJuntar.disabled = true;
    const r = await api("/api/ferramentas/juntar", {
      caminhos: S.ferrLista.map((a) => a.caminho),
      nome: campoNome.value,
      mover_originais: marcaMover.checked,
    });
    if (!r.ok) {
      msgJuntar.textContent = r.dados.erro || "Não consegui juntar os PDFs.";
      desenhar();
      return;
    }
    S.ferrLista = [];
    campoNome.value = "";
    desenhar();
    mostrarResultado(r.dados);
    tick();   // atualiza o Histórico do painel
  }

  function mostrarResultado(res) {
    areaResultado.replaceChildren(
      h("div", { class: "cartao" },
        h("h2", {}, "PDF criado"),
        h("div", { class: "pendente-nome mono" }, res.nome),
        h("p", { class: "sub" }, `${res.paginas} páginas, salvo em ${res.pasta}`),
        res.originais_movidos
          ? h("p", { class: "sub" }, `${res.originais_movidos} original(is) guardado(s) na subpasta “_originais”.`)
          : null,
        res.aviso ? h("p", { class: "alerta" }, res.aviso) : null,
        h("div", { class: "acoes" },
          h("a", {
            class: "btn btn-primario", target: "_blank", rel: "noopener",
            href: `/api/ferramentas/pdf?caminho=${encodeURIComponent(res.pasta + (res.pasta.includes("\\") ? "\\" : "/") + res.nome)}`,
          }, "Abrir o PDF criado")))
    );
    aviso("PDF criado: " + res.nome);
  }

  const adicionar = h(
    "section", { class: "cartao" },
    h("h2", {}, "Juntar PDFs"),
    h("p", { class: "sub" }, "Escolha os arquivos, arrume a ordem e junte tudo em um PDF só."),
    h("div", { class: "acoes", style: "margin-top:0" }, btnEscolher),
    h("p", { class: "dica" }, "Na janela, segure Ctrl ou Shift para marcar vários arquivos. Depois você arruma a ordem com as setas."),
    h("label", { class: "rotulo", for: "juntar-caminhos" }, "Ou colar caminhos de PDFs"),
    campoCaminhos,
    h("p", { class: "dica" },
      "No Explorer, selecione vários arquivos e use Shift + botão direito > Copiar como caminho. Depois cole aqui."),
    h("div", { class: "acoes", style: "margin-top:10px" }, btnAdicionar),
    h("label", { class: "rotulo", for: "juntar-pasta" }, "Ou adicionar todos os PDFs de uma pasta"),
    campoPasta,
    h("p", { class: "dica" }, "Entram em ordem alfabética do nome. Depois você reorganiza com as setas."),
    h("div", { class: "acoes", style: "margin-top:10px" }, btnPasta),
    msgAdicionar
  );

  const ordem = h(
    "form", { class: "cartao", onsubmit: juntar },
    h("h2", {}, "Ordem dos arquivos"),
    resumo,
    listaEl,
    h("label", { class: "rotulo", for: "juntar-nome" }, "Nome do PDF novo (opcional)"),
    campoNome,
    h("p", { class: "dica" }, "O arquivo é salvo na pasta do primeiro PDF da lista. Se o nome já existir, ele não é sobrescrito."),
    h("label", { class: "opcao" }, marcaMover, h("span", {},
      h("strong", {}, "Guardar os PDFs originais na subpasta “_originais”"),
      h("br"),
      h("span", { class: "dica" }, "Deixe desmarcado para manter os originais onde estão. Nada é apagado."))),
    msgJuntar,
    h("div", { class: "acoes" }, btnJuntar, btnLimpar)
  );

  raiz.append(h("div", { class: "juntar-grade" }, adicionar, ordem), areaResultado);
  desenhar();
  btnEscolher.focus();
}