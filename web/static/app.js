"use strict";

/* Renomeador de Empenhos - tela web.
   JavaScript puro, sem bibliotecas. Fala com o servidor (web/servidor.py)
   pela API /api/... e redesenha a tela a cada ~1,5 s. */

const app = document.getElementById("app");
const pill = document.getElementById("pill");
const pillTexto = document.getElementById("pill-texto");

const S = {
  estado: null,        // última resposta de /api/estado
  eventos: [],         // histórico acumulado (mais antigo primeiro)
  ultimo: 0,           // id do último evento recebido
  revisaoId: null,     // id do pendente aberto na revisão
  detalhe: null,       // dados do pendente aberto
  desconectado: false,
  vista: null,         // identifica a tela atual, pra só redesenhar quando muda
  refs: {},            // elementos da tela atual que são atualizados no lugar
  encerrado: false,
  aba: "monitor",      // aba do topo: "monitor" ou "ferramentas"
};

/* ---------- utilidades ---------- */

// Cria elementos sem usar innerHTML (nomes de arquivo nunca viram HTML).
function h(tag, props, ...filhos) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const f of filhos.flat()) {
    if (f == null || f === false) continue;
    el.append(f);
  }
  return el;
}

async function api(url, corpo) {
  const opcoes =
    corpo === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) };
  const r = await fetch(url, opcoes);
  let dados = {};
  try { dados = await r.json(); } catch (e) { /* resposta sem JSON */ }
  return { ok: r.ok, status: r.status, dados };
}

let timerToast = null;
function aviso(texto, tipo) {
  const t = document.getElementById("toast");
  t.textContent = texto;
  t.className = "toast visivel" + (tipo === "erro" ? " erro" : "");
  clearTimeout(timerToast);
  timerToast = setTimeout(() => { t.className = "toast"; }, 4000);
}

const ICONES = { ok: "✓", aviso: "⚠", erro: "✕", info: "•" };

/* ---------- atualização periódica ---------- */

async function tick() {
  if (S.encerrado) return;
  try {
    const r = await api(`/api/estado?desde=${S.ultimo}`);
    if (!r.ok) throw new Error("estado");
    S.desconectado = false;
    S.estado = r.dados;
    for (const e of r.dados.eventos) S.eventos.push(e);
    S.ultimo = r.dados.ultimo_evento;
    if (S.eventos.length > 500) S.eventos.splice(0, S.eventos.length - 500);
  } catch (e) {
    S.desconectado = true;
  }
  renderizar();
}

function atualizarTopo() {
  pill.className = "pill";
  if (S.desconectado) {
    pill.classList.add("pill-erro");
    pillTexto.textContent = "Sem conexão com o programa";
  } else if (S.estado && S.estado.monitorando) {
    pill.classList.add("pill-ativo");
    pillTexto.textContent = "Monitorando";
  } else {
    pillTexto.textContent = "Parado";
  }
}

function renderizar() {
  atualizarTopo();
  if (!S.estado) return;

  let vista;
  if (S.aba === "ferramentas") vista = "ferramentas";
  else if (!S.estado.monitorando) { vista = "config"; S.revisaoId = null; }
  else if (S.revisaoId) vista = `revisao:${S.revisaoId}:${S.detalhe ? 1 : 0}`;
  else vista = "painel";

  if (vista !== S.vista) {
    S.vista = vista;
    app.replaceChildren();
    S.refs = {};
    app.classList.toggle("larga", vista.startsWith("revisao") || vista === "ferramentas");
    if (vista === "config") montarConfig();
    else if (vista === "painel") montarPainel();
    else if (vista === "ferramentas") montarFerramentas();
    else montarRevisao();
  }
  if (vista === "painel") atualizarPainel();
}

/* ---------- tela: iniciar monitoramento ---------- */

function montarConfig() {
  const salvo = S.estado.salvo || {};
  const campoPasta = h("input", {
    id: "pasta", type: "text", class: "campo campo-mono", autocomplete: "off", spellcheck: "false",
    placeholder: "Ex: C:\\Scanner\\Empenhos", value: salvo.pasta || "",
  });
  const selecaoModo = h(
    "select", { id: "modo", class: "campo" },
    Object.entries(S.estado.modos).map(([chave, rotulo]) =>
      h("option", { value: chave, selected: (salvo.modo || "principal") === chave }, rotulo))
  );
  const marcaAuto = h("input", { type: "checkbox", id: "auto", checked: salvo.auto !== false });
  const msgErro = h("p", { class: "erro-form", role: "alert" });
  const botao = h("button", { class: "btn btn-primario", type: "submit" }, "Iniciar monitoramento");

  const form = h(
    "form",
    {
      class: "cartao",
      onsubmit: async (ev) => {
        ev.preventDefault();
        msgErro.textContent = "";
        botao.disabled = true;
        const r = await api("/api/iniciar", {
          pasta: campoPasta.value, modo: selecaoModo.value, auto: marcaAuto.checked,
        });
        botao.disabled = false;
        if (!r.ok) { msgErro.textContent = r.dados.erro || "Não consegui iniciar."; return; }
        S.eventos = []; S.ultimo = 0;
        await tick();
      },
    },
    h("h2", {}, "Monitorar uma pasta"),
    h("p", { class: "sub" }, "Os PDFs novos que o scanner colocar nessa pasta são separados (se for lote) e renomeados."),
    h("label", { class: "rotulo", for: "pasta" }, "Pasta do scanner"),
    campoPasta,
    h("p", { class: "dica" }, "Cole o caminho completo da pasta. Ele fica salvo para a próxima vez."),
    h("label", { class: "rotulo", for: "modo" }, "Tipo de lote que você vai escanear"),
    selecaoModo,
    h("label", { class: "opcao" }, marcaAuto, h("span", {},
      h("strong", {}, "Renomear sozinho quando estiver tudo certo"),
      h("br"),
      h("span", { class: "dica" }, "Se desmarcar, todo arquivo vai para a lista de revisão antes de ser renomeado."))),
    msgErro,
    h("div", { class: "acoes" }, botao)
  );
  app.append(h("div", { style: "max-width:640px;margin:0 auto" }, form));
  campoPasta.focus();
}

/* ---------- tela: painel ao vivo ---------- */

function montarPainel() {
  const R = S.refs;
  R.pasta = h("div", { class: "pasta-atual mono" });
  R.modo = h("span", { class: "etiqueta" });
  R.auto = h("span", { class: "etiqueta" });
  R.btnVerificar = h("button", {
    class: "btn btn-pequeno", type: "button",
    onclick: async () => {
      R.btnVerificar.disabled = true;
      const r = await api("/api/verificar", {});
      R.btnVerificar.disabled = false;
      aviso(r.ok ? `${r.dados.enviados} arquivo(s) enviado(s) para análise.` : "Não consegui verificar a pasta.", r.ok ? "" : "erro");
    },
  }, "Verificar arquivos parados na pasta");
  const btnParar = h("button", {
    class: "btn btn-pequeno btn-perigo", type: "button",
    onclick: async () => { await api("/api/parar", {}); await tick(); },
  }, "Parar monitoramento");

  function numero(classe, rotulo, chave) {
    R[chave] = h("div", { class: "numero-valor" }, "0");
    return h("div", { class: `numero ${classe}` }, R[chave], h("div", { class: "numero-rotulo" }, rotulo));
  }

  R.listaPendentes = h("ul", { class: "lista" });
  R.listaEventos = h("ul", { class: "lista", "aria-live": "polite" });

  app.append(
    h("div", { class: "cartao" },
      h("div", { class: "linha espalhada" },
        h("div", {},
          h("div", { class: "muted", style: "font-size:12px" }, "Pasta monitorada"),
          R.pasta,
          h("div", { class: "linha", style: "margin-top:8px;gap:8px" }, R.modo, R.auto)),
        h("div", { class: "linha" }, R.btnVerificar, btnParar))),
    h("div", { class: "numeros" },
      numero("ok", "Renomeados nesta sessão", "nRenomeados"),
      numero("aviso", "Precisam de revisão", "nRevisar"),
      numero("erro", "Erros", "nErros")),
    h("div", { class: "colunas" },
      h("section", { class: "cartao" },
        h("h2", {}, "Precisa revisar"),
        h("p", { class: "sub" }, "Arquivos que o programa não renomeou sozinho. Nada é renomeado sem estar certo."),
        R.listaPendentes),
      h("section", { class: "cartao" },
        h("h2", {}, "Histórico"),
        h("p", { class: "sub" }, "O que aconteceu, do mais recente para o mais antigo."),
        R.listaEventos))
  );
  R.assinaturaPendentes = null;
  R.eventosRenderizados = -1;
}

function atualizarPainel() {
  const R = S.refs, e = S.estado;
  R.pasta.textContent = e.pasta || "";
  R.modo.textContent = e.modo_rotulo;
  R.auto.textContent = e.auto ? "Renomeia sozinho" : "Tudo vai para revisão";
  R.nRenomeados.textContent = e.contadores.renomeados;
  R.nRevisar.textContent = e.contadores.revisar;
  R.nErros.textContent = e.contadores.erros;

  const assinatura = JSON.stringify(e.pendentes);
  if (assinatura !== R.assinaturaPendentes) {
    R.assinaturaPendentes = assinatura;
    R.listaPendentes.replaceChildren();
    if (!e.pendentes.length) {
      R.listaPendentes.append(h("li", { class: "vazio" }, "Nenhum arquivo pendente no momento."));
    }
    for (const p of e.pendentes) {
      R.listaPendentes.append(
        h("li", {},
          h("div", { class: "pendente" },
            h("div", {},
              h("div", { class: "pendente-nome" }, p.nome),
              h("div", { class: "pendente-motivo" }, p.motivo)),
            h("button", { class: "btn btn-pequeno btn-primario", type: "button", onclick: () => abrirRevisao(p.id) }, "Revisar")))
      );
    }
  }

  if (S.eventos.length !== R.eventosRenderizados) {
    R.eventosRenderizados = S.eventos.length;
    R.listaEventos.replaceChildren();
    if (!S.eventos.length) R.listaEventos.append(h("li", { class: "vazio" }, "Aguardando novos arquivos…"));
    for (const ev of [...S.eventos].reverse().slice(0, 200)) {
      R.listaEventos.append(
        h("li", { class: `evento ${ev.nivel}` },
          h("span", { class: "evento-hora" }, ev.hora),
          h("span", { class: "evento-icone", "aria-hidden": "true" }, ICONES[ev.nivel] || "•"),
          h("span", { class: "evento-texto" }, ev.texto))
      );
    }
  }
}

/* ---------- tela: revisão com o PDF ao lado ---------- */

async function abrirRevisao(id) {
  S.revisaoId = id;
  S.detalhe = null;
  renderizar();
  const r = await api(`/api/pendentes/${id}`);
  if (!r.ok) {
    aviso(r.dados.erro || "Não consegui abrir esse arquivo.", "erro");
    S.revisaoId = null;
    await tick();
    return;
  }
  S.detalhe = r.dados;
  renderizar();
}

function voltarAoPainel() {
  S.revisaoId = null;
  S.detalhe = null;
  renderizar();
}

async function irParaProximo() {
  await tick();
  const proximo = S.estado.pendentes[0];
  if (proximo) abrirRevisao(proximo.id);
  else voltarAoPainel();
}

function montarRevisao() {
  const d = S.detalhe;
  const id = S.revisaoId;

  if (!d) {
    app.append(h("p", { class: "vazio" }, "Abrindo o arquivo…"));
    return;
  }

  const entradas = {};   // chave do campo -> <input>
  const msgErro = h("p", { class: "erro-form", role: "alert" });
  const valorNome = h("div", { class: "nome-final-valor mono" }, d.nome_sugerido);
  const caixaNome = h("div", { class: "nome-final" }, h("div", { class: "nome-final-rotulo" }, "Nome final do arquivo"), valorNome);

  function lerValores() {
    const v = {};
    for (const [chave, input] of Object.entries(entradas)) v[chave] = input.value;
    return v;
  }

  let timerPrevia = null;
  function agendarPrevia() {
    clearTimeout(timerPrevia);
    timerPrevia = setTimeout(async () => {
      const r = await api(`/api/pendentes/${id}/previa`, { valores: lerValores() });
      if (!r.ok || S.revisaoId !== id) return;
      valorNome.textContent = r.dados.nome;
      caixaNome.classList.toggle("invalido", r.dados.valido === false);
    }, 200);
  }

  const campos = d.campos.map((c) => {
    const input = h("input", {
      class: "campo campo-mono", type: "text", id: `campo-${c.chave}`, value: c.valor,
      autocomplete: "off", spellcheck: "false",
      "aria-invalid": !c.informativo && !c.valor ? "true" : "false",
    });
    input.addEventListener("input", () => {
      input.setAttribute("aria-invalid", !c.informativo && !input.value.trim() ? "true" : "false");
      agendarPrevia();
    });
    entradas[c.chave] = input;
    let marca = null;
    if (c.divergente) marca = h("span", { class: "marca-campo" }, "⚠ valores diferentes");
    else if (!c.valor && !c.informativo) marca = h("span", { class: "marca-campo" }, "⚠ não encontrado");
    else if (c.informativo) marca = h("span", { class: "marca-campo muted" }, "só informativo");
    return h("div", {}, h("label", { class: "rotulo", for: `campo-${c.chave}` }, c.rotulo, marca), input);
  });

  const btnConfirmar = h("button", { class: "btn btn-primario", type: "submit" }, "Confirmar e renomear");
  const btnDispensar = h("button", {
    class: "btn btn-quieto", type: "button",
    onclick: async () => {
      if (!confirm("Tirar este arquivo da lista? Ele continua na pasta, sem ser renomeado.")) return;
      await api(`/api/pendentes/${id}/dispensar`, {});
      await irParaProximo();
    },
  }, "Tirar da lista");

  async function confirmar(substituir) {
    msgErro.textContent = "";
    btnConfirmar.disabled = true;
    const r = await api(`/api/pendentes/${id}/confirmar`, { valores: lerValores(), substituir });
    btnConfirmar.disabled = false;
    if (r.status === 409) {
      if (confirm(`Já existe um arquivo chamado:\n${r.dados.nome}\n\nDeseja sobrescrever?`)) return confirmar(true);
      return;
    }
    if (!r.ok) { msgErro.textContent = r.dados.erro || "Não consegui renomear."; return; }
    aviso(`Renomeado para ${r.dados.nome}`);
    await irParaProximo();
  }

  const painelForm = d.tipo
    ? h("form", { class: "cartao painel-form", onsubmit: (ev) => { ev.preventDefault(); confirmar(false); } },
        h("div", { class: "muted", style: "font-size:12px" }, "Tipo detectado"),
        h("div", { style: "font-weight:600" }, d.tipo_rotulo),
        d.divergencias.length
          ? h("p", { class: "alerta", style: "margin-top:12px" }, "Encontrei valores diferentes para: " + d.divergencias.join(", ") + ". Confira com cuidado.")
          : null,
        campos,
        caixaNome,
        msgErro,
        h("div", { class: "acoes" }, btnConfirmar, btnDispensar))
    : h("div", { class: "cartao painel-form" },
        h("p", { class: "alerta erro" }, "Não consegui ler esse PDF: " + (d.erro || "erro desconhecido")),
        h("p", { class: "dica" }, "Confira o documento ao lado. Se estiver corrompido, escaneie de novo."),
        h("div", { class: "acoes" }, btnDispensar));

  app.append(
    h("div", { class: "revisao-topo" },
      h("button", { class: "btn btn-quieto", type: "button", onclick: voltarAoPainel }, "← Voltar ao painel"),
      h("div", { class: "revisao-arquivo" },
        h("strong", {}, d.nome),
        h("span", { class: "muted", style: "font-size:13px" }, d.motivo)),
      h("a", { class: "btn btn-quieto btn-pequeno", href: `/api/pendentes/${id}/pdf`, target: "_blank", rel: "noopener" },
        "Abrir PDF em outra aba")),
    h("div", { class: "revisao" },
      h("iframe", { class: "pdf", title: "Documento a conferir", src: `/api/pendentes/${id}/pdf#view=FitH` }),
      painelForm)
  );

  const primeiro = d.campos.find((c) => !c.informativo && !c.valor) || d.campos[0];
  if (primeiro && entradas[primeiro.chave]) entradas[primeiro.chave].focus();
}

/* ---------- encerrar ---------- */

document.getElementById("btn-encerrar").addEventListener("click", async () => {
  if (!confirm("Encerrar o programa? O monitoramento da pasta para.")) return;
  S.encerrado = true;
  try { await api("/api/encerrar", {}); } catch (e) { /* o servidor fecha antes de responder */ }
  pillTexto.textContent = "Encerrado";
  pill.className = "pill";
  app.replaceChildren(
    h("div", { class: "encerrado" },
      h("h2", {}, "Programa encerrado"),
      h("p", { class: "muted" }, "Você já pode fechar esta aba. Para usar de novo, abra o programa."))
  );
});

tick();
setInterval(tick, 1500);