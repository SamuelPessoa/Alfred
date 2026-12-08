(() => {
  const {render: markdown, el, icon, copyButton} = window.AtlasMarkdown;
  const $ = id => document.getElementById(id);

  let token = new URLSearchParams(location.search).get("token") || localStorage.getItem("atlas_token") || "";
  const state = {
    conversations: [],
    activeId: null,        // null = conversa nova, ainda não salva
    view: "chat",          // "chat" | "skills"
    turns: [],
    busyId: null,          // conversa em que o agente está trabalhando
    busy: false,
    sending: false,
    loading: 0,
    queue: [],             // eventos recebidos enquanto a conversa carrega
    seqFloor: 0,
    files: [],
    contextTokens: 0,
    stick: true,
  };

  const TOOLS = {
    run_shell: ["Executar comando", "terminal"], run_python: ["Executar Python", "code"], run_tests: ["Rodar testes", "check"],
    read_file: ["Ler arquivo", "file"], write_file: ["Escrever arquivo", "edit"], append_file: ["Completar arquivo", "edit"],
    edit_file: ["Editar arquivo", "edit"], list_files: ["Listar arquivos", "folder"], search_files: ["Procurar nos arquivos", "search"],
    web_search: ["Pesquisar na web", "globe"], read_web_page: ["Ler página", "globe"], see_screen: ["Observar a tela", "monitor"],
    search_memory: ["Consultar memória", "memory"], remember_fact: ["Salvar na memória", "memory"],
    index_documents: ["Indexar documentos", "memory"], search_documents: ["Buscar documentos", "search"],
    register_skill: ["Salvar habilidade", "spark"], list_skills: ["Consultar habilidades", "spark"], get_skill: ["Ler habilidade", "spark"],
  };
  const OUTCOMES = {needs_input: "Aguardando você", blocked: "Bloqueado", cancelled: "Interrompido", timeout: "Tempo esgotado",
    step_limit: "Limite de passos", stalled: "Sem progresso", error: "Falha", interrupted: "Interrompido"};
  const RESUMABLE = ["interrupted", "cancelled", "timeout", "stalled", "error", "step_limit"];
  const FILE_TOOLS = ["write_file", "append_file", "edit_file", "read_file"];

  // ------------------------------------------------------------ rede
  const authed = path => `${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
  async function api(path, options = {}) {
    if (options.json !== undefined) {
      options = {method: options.method || "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(options.json)};
    }
    const response = await fetch(authed(path), options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.detail || data.error || `Erro ${response.status}`);
    return data;
  }

  // ------------------------------------------------------------ avisos e diálogos
  let toastTimer;
  function toast(message) {
    let box = document.querySelector(".toast");
    if (!box) { box = el("div", "toast"); box.setAttribute("role", "alert"); document.body.appendChild(box); }
    box.textContent = message;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.remove(), 5000);
  }
  const fail = error => toast(error.message || String(error));

  const dialog = $("dialog");
  let dialogQueue = Promise.resolve();
  let closeDialog = null;
  function ask(options) {
    const run = () => new Promise(resolve => {
      const {title, message, details = "", input = false, ok = "Confirmar", extra = "", danger = false} = options;
      $("dialog-title").textContent = title;
      $("dialog-message").textContent = message;
      $("dialog-details").textContent = details; $("dialog-details").hidden = !details;
      $("dialog-input").value = options.value || ""; $("dialog-input").hidden = !input;
      $("dialog-ok").textContent = ok; $("dialog-ok").classList.toggle("danger", danger);
      $("dialog-extra").textContent = extra; $("dialog-extra").hidden = !extra;
      const finish = value => { closeDialog = null; dialog.close(); resolve(value); };
      closeDialog = () => finish(null);
      $("dialog-ok").onclick = () => finish(input ? $("dialog-input").value.trim() : "ok");
      $("dialog-extra").onclick = () => finish("extra");
      $("dialog-cancel").onclick = () => finish(null);
      $("dialog-input").onkeydown = event => { if (event.key === "Enter") $("dialog-ok").click(); };
      dialog.oncancel = event => { event.preventDefault(); finish(null); };
      dialog.showModal();
      (input ? $("dialog-input") : $("dialog-cancel")).focus();
    });
    const result = dialogQueue.then(run);
    dialogQueue = result.catch(() => {});
    return result;
  }

  const viewer = $("viewer");
  function openViewer(node) { $("viewer-content").replaceChildren(node); if (!viewer.open) viewer.showModal(); }
  $("viewer-close").onclick = () => viewer.close();
  viewer.addEventListener("close", () => $("viewer-content").replaceChildren());
  function image(src, alt) { const img = el("img"); img.src = src; img.alt = alt; return img; }

  async function previewFile(path) {
    const url = authed(`/api/preview/${path.split("/").map(encodeURIComponent).join("/")}`);
    try {
      if (/\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(path)) return openViewer(image(url, path));
      if (/\.html?$/i.test(path)) { const frame = el("iframe"); frame.setAttribute("sandbox", ""); frame.src = url; return openViewer(frame); }
      const response = await fetch(url);
      if (!response.ok) throw new Error("Não foi possível abrir o arquivo (a pasta ativa pode ter mudado).");
      let text = await response.text();
      try { const data = JSON.parse(text); if (data.kind === "text") text = data.content; } catch { /* arquivo bruto */ }
      openViewer(el("pre", "", text));
    } catch (error) { fail(error); }
  }

  // ------------------------------------------------------------ modelo de um turno
  const newTurn = user => ({user, answer: "", stream: "", thinking: "", steps: [], plan: [], running: false, outcome: null, status: "", node: null, parts: null});

  function applyEvent(turn, event) {
    const note = (text, kind = "note") => { if (text) turn.steps.push({kind, text}); };
    switch (event.type) {
      case "task_started": turn.running = true; turn.outcome = null; turn.status = "Pensando"; break;
      case "stream_start": turn.stream = ""; turn.thinking = ""; turn.status = "Pensando"; break;
      case "delta": turn.stream += event.text; turn.status = ""; break;
      case "thinking_delta": turn.thinking += event.text; turn.status = "Raciocinando"; break;
      case "thought": note(event.content); turn.stream = ""; break;
      case "tool_call":
        turn.stream = "";
        turn.status = (TOOLS[event.name] || [event.name])[0];
        if (event.name !== "update_plan") turn.steps.push({kind: "tool", name: event.name, args: event.args || {}, state: "run"});
        break;
      case "tool_result": {
        const step = [...turn.steps].reverse().find(s => s.kind === "tool" && s.name === event.name && s.state === "run");
        if (step) {
          const r = event.result || {};
          step.result = r;
          step.state = (r.error || r.ok === false || r.passed === false || (r.exit_code || 0) !== 0) ? "fail" : "ok";
        }
        turn.status = "Pensando";
        break;
      }
      case "plan_updated": turn.plan = event.steps || []; break;
      case "compacting": turn.status = "Resumindo o contexto"; break;
      case "verification": turn.status = "Conferindo o resultado"; break;
      case "verification_result":
        if (event.status === "continue") { note(turn.stream); note(`Revisão: ${event.reason}`); turn.stream = ""; }
        break;
      case "retry": turn.stream = ""; note(event.message, "warn"); break;
      case "replanning": case "warning": note(event.message, "warn"); break;
      case "approval_requested": turn.status = "Aguardando sua permissão"; break;
      case "error": note(event.message, "warn"); break;
      case "final": turn.answer = event.content; turn.stream = ""; turn.outcome = event.outcome; turn.running = false; break;
      case "task_finished": turn.outcome = event.outcome; turn.running = false; break;
      case "worker_idle": turn.running = false; break;
      case "usage": showContext(event); break;
    }
  }

  // ------------------------------------------------------------ renderização
  const scroller = $("scroll");
  const thread = $("thread");
  scroller.addEventListener("scroll", () => {
    state.stick = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    $("to-bottom").hidden = state.stick;
  });
  const toBottom = () => { scroller.scrollTop = scroller.scrollHeight; };
  $("to-bottom").onclick = () => { state.stick = true; toBottom(); };

  function summary(step) {
    const a = step.args || {};
    return String(a.command || a.path || a.query || a.url || a.code || a.name || a.content || "").split("\n")[0].slice(0, 120);
  }
  function resultText(step) {
    const r = step.result;
    if (!r) return "";
    const text = [r.stdout, r.stderr, r.error, r.content, r.text].filter(v => typeof v === "string" && v).join("\n");
    return (text || JSON.stringify(r, null, 2)).slice(0, 6000);
  }

  function stepNode(step) {
    if (step.kind !== "tool") return el("div", `step-note ${step.kind}`, step.text);
    const [label, iconName] = TOOLS[step.name] || [step.name, "tool"];
    const details = el("details", `step ${step.state}`), head = el("summary");
    const mark = step.state === "run" ? el("span", "spinner") : icon(step.state === "ok" ? "check" : "alert");
    mark.classList.add("state-mark");
    head.append(icon(iconName), el("span", "step-label", label), el("code", "step-summary", summary(step)), mark);
    const body = el("div", "step-body");
    body.append(el("pre", "", JSON.stringify(step.args, null, 2).slice(0, 4000)));
    if (step.result) body.append(el("pre", "", resultText(step)));
    if (step.result && step.result.image_name) {
      const button = el("button", "chip", "Ver captura"); button.type = "button";
      button.onclick = () => openViewer(image(authed(`/api/screenshot-file/${encodeURIComponent(step.result.image_name)}`), "Captura de tela"));
      body.append(button);
    }
    if (FILE_TOOLS.includes(step.name) && step.state === "ok" && step.args.path) {
      const button = el("button", "chip", "Abrir arquivo"); button.type = "button";
      button.onclick = () => previewFile(step.args.path);
      body.append(button);
    }
    details.append(head, body);
    return details;
  }

  // Updates a turn in place so open <details> and text selection survive streaming.
  function paintTurn(turn) {
    if (!turn.node) return;
    const p = turn.parts;
    const planKey = JSON.stringify(turn.plan);
    if (p.planKey !== planKey) {
      p.planKey = planKey;
      p.plan.replaceChildren(...turn.plan.map(step => {
        const row = el("div", `plan-step ${step.status}`);
        row.append(icon(step.status === "completed" ? "check" : step.status === "in_progress" ? "chevron" : "circle"), el("span", "", step.description));
        return row;
      }));
      p.plan.hidden = !turn.plan.length;
    }
    turn.steps.forEach((step, index) => {
      const key = `${step.kind}:${step.state || ""}`;
      const current = p.steps.children[index];
      if (current && current.dataset.key === key) return;
      const node = stepNode(step); node.dataset.key = key;
      if (current) { node.open = current.open; current.replaceWith(node); } else p.steps.append(node);
    });
    p.thinking.hidden = !turn.thinking || !turn.running;
    p.thinkingText.textContent = turn.thinking;
    const text = turn.answer || turn.stream;
    if (p.text !== text) { p.text = text; p.answer.replaceChildren(markdown(text)); }
    p.status.hidden = !turn.running || !turn.status;
    p.statusText.textContent = turn.status;
    p.answer.classList.toggle("streaming", turn.running && Boolean(turn.stream));

    const footKey = `${turn.running}:${turn.outcome}:${Boolean(turn.answer)}:${turn === state.turns[state.turns.length - 1]}`;
    if (p.footKey !== footKey) {
      p.footKey = footKey;
      p.foot.replaceChildren();
      if (!turn.running) {
        if (turn.answer) p.foot.append(copyButton(() => turn.answer));
        if (OUTCOMES[turn.outcome]) p.foot.append(el("span", "badge", OUTCOMES[turn.outcome]));
        if (RESUMABLE.includes(turn.outcome) && turn === state.turns[state.turns.length - 1]) {
          const button = el("button", "chip", "Retomar tarefa"); button.type = "button";
          button.onclick = () => send("Retome o objetivo anterior a partir do histórico salvo. Confira o estado atual antes de repetir ações e continue de onde parou.");
          p.foot.append(button);
        }
      }
    }
  }

  function turnNode(turn) {
    const node = el("section", "turn");
    node.append(el("div", "user-message", turn.user));
    const assistant = el("div", "assistant-message");
    const plan = el("div", "plan"), steps = el("div", "steps"), answer = el("div", "answer markdown"), foot = el("div", "turn-foot");
    const thinking = el("details", "thinking"), thinkingText = el("div");
    thinking.append(el("summary", "", "Raciocínio"), thinkingText);
    const status = el("div", "status"), statusText = el("span");
    status.append(el("span", "spinner"), statusText);
    plan.hidden = thinking.hidden = status.hidden = true;
    assistant.append(plan, steps, thinking, answer, status, foot);
    node.append(assistant);
    turn.node = node;
    turn.parts = {plan, steps, answer, foot, thinking, thinkingText, status, statusText, planKey: "[]", text: "", footKey: ""};
    return node;
  }

  let paintPending = false;
  function schedulePaint(turn) {
    turn.dirty = true;
    if (paintPending) return;
    paintPending = true;
    setTimeout(() => {
      paintPending = false;
      state.turns.filter(t => t.dirty).forEach(t => { t.dirty = false; paintTurn(t); });
      if (state.stick) toBottom();
    }, 40);
  }

  function welcome() {
    const box = el("div", "welcome");
    box.append(icon("logo"), el("h1", "", "O que vamos construir?"), el("p", "", "O Atlas planeja, executa e confere o resultado, tudo no seu computador."));
    const list = el("div", "suggestions");
    [["folder", "Explorar um projeto", "Explore os arquivos da pasta ativa e me explique a estrutura do projeto."],
     ["terminal", "Resolver um problema", "Investigue os testes do projeto, corrija as falhas e verifique o resultado."],
     ["globe", "Pesquisar na web", "Pesquise as novidades sobre este assunto e mostre as fontes: "]].forEach(([name, label, prompt]) => {
      const button = el("button"); button.type = "button";
      button.append(icon(name), el("span", "", label));
      button.onclick = () => { $("input").value = prompt; resize(); $("input").focus(); };
      list.append(button);
    });
    box.append(list);
    return box;
  }

  function renderThread() {
    if (state.view !== "chat") return;
    if (!state.turns.length) thread.replaceChildren(welcome());
    else {
      thread.replaceChildren(...state.turns.map(turnNode));
      state.turns.forEach(paintTurn);
    }
    state.stick = true; toBottom();
    $("to-bottom").hidden = true;
  }

  function showContext(usage) {
    const meter = $("context-meter");
    if (!usage || !usage.context_tokens) { meter.hidden = true; return; }
    const used = usage.prompt_tokens + usage.completion_tokens;
    const percent = Math.min(100, Math.round(100 * used / usage.context_tokens));
    meter.textContent = `contexto ${percent}%`;
    meter.title = `${used.toLocaleString("pt-BR")} de ${usage.context_tokens.toLocaleString("pt-BR")} tokens`;
    meter.hidden = false;
  }

  // ------------------------------------------------------------ barra lateral
  const parseDate = value => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`);
  function groupName(value) {
    const start = new Date(); start.setHours(0, 0, 0, 0);
    const days = (start - parseDate(value || new Date().toISOString())) / 86400000;
    return days <= 0 ? "Hoje" : days <= 1 ? "Ontem" : days <= 7 ? "Últimos 7 dias" : "Anteriores";
  }

  let renaming = false;
  function renderSidebar() {
    if (renaming) return;
    const query = $("chat-search").value.trim().toLowerCase();
    const list = $("chat-list");
    const items = state.conversations.filter(c => !query || (c.title || "").toLowerCase().includes(query));
    const nodes = [];
    let group = "";
    items.forEach(conv => {
      const name = groupName(conv.updated_at);
      if (name !== group) { group = name; nodes.push(el("div", "group-label", name)); }
      const active = conv.id === state.activeId && state.view === "chat";
      const row = el("div", `chat-row${active ? " active" : ""}`);
      const open = el("button", "chat-open"); open.type = "button";
      if (state.busy && state.busyId === conv.id) open.append(el("span", "spinner"));
      const title = el("span", "", conv.title || "Nova conversa");
      open.append(title); open.title = conv.title || "";
      if (active) open.setAttribute("aria-current", "page");
      open.onclick = () => selectConversation(conv.id);
      open.ondblclick = () => rename(conv, row);
      const edit = el("button", "row-action"); edit.type = "button"; edit.title = "Renomear"; edit.setAttribute("aria-label", "Renomear conversa");
      edit.append(icon("edit")); edit.onclick = () => rename(conv, row);
      const remove = el("button", "row-action danger"); remove.type = "button"; remove.title = "Excluir"; remove.setAttribute("aria-label", "Excluir conversa");
      remove.append(icon("trash")); remove.onclick = () => removeConversation(conv);
      row.append(open, edit, remove);
      nodes.push(row);
    });
    if (!items.length) nodes.push(el("div", "list-empty", query ? "Nada encontrado." : "Suas conversas aparecem aqui."));
    list.replaceChildren(...nodes);
    $("nav-skills").classList.toggle("active", state.view === "skills");
    const current = state.conversations.find(c => c.id === state.activeId);
    $("chat-title").textContent = state.view === "skills" ? "Habilidades" : current ? current.title : "Nova conversa";
    document.title = current && state.view === "chat" ? `${current.title} · Atlas` : "Atlas";
  }

  function rename(conv, row) {
    renaming = true;
    const input = el("input", "rename-input");
    input.value = conv.title; input.setAttribute("aria-label", "Novo título");
    row.replaceChildren(input); input.focus(); input.select();
    let done = false;
    const finish = async save => {
      if (done) return;
      done = true; renaming = false;
      const title = input.value.trim();
      if (save && title && title !== conv.title) {
        try { await api(`/api/conversations/${conv.id}`, {method: "PATCH", json: {title}}); conv.title = title; }
        catch (error) { fail(error); }
      }
      renderSidebar();
    };
    input.onkeydown = event => {
      if (event.key === "Enter") finish(true);
      if (event.key === "Escape") { event.stopPropagation(); finish(false); }
    };
    input.onblur = () => finish(true);
  }

  async function removeConversation(conv) {
    if (!await ask({title: "Excluir conversa", message: `“${conv.title}” será apagada. Isso não pode ser desfeito.`, ok: "Excluir", danger: true})) return;
    try { await api(`/api/conversations/${conv.id}`, {method: "DELETE"}); }
    catch (error) { return fail(error); }
    state.conversations = state.conversations.filter(c => c.id !== conv.id);
    if (state.activeId === conv.id) newChat(); else renderSidebar();
  }

  async function refreshConversations() {
    try { state.conversations = (await api("/api/conversations")).conversations; renderSidebar(); return true; }
    catch { return false; }
  }

  const narrow = () => matchMedia("(max-width: 860px)").matches;
  function closeDrawers() {
    $("sidebar").classList.remove("open");
    if (narrow()) $("panel").hidden = true;
    $("scrim").hidden = true;
  }

  // A new chat opens instantly; it joins the list when the first message is sent.
  function newChat() {
    stopVoice();
    state.view = "chat"; state.activeId = null; state.turns = []; state.queue = []; state.loading++; state.pending = false;
    closeDrawers(); showContext(null); renderSidebar(); renderThread(); renderComposer();
    $("input").focus();
  }

  async function selectConversation(id) {
    stopVoice();
    const ticket = ++state.loading;
    state.view = "chat"; state.activeId = id; state.turns = []; state.queue = []; state.pending = true;
    closeDrawers(); renderSidebar(); renderComposer();
    thread.replaceChildren(el("div", "list-empty", "Carregando"));
    let messages, saved;
    try {
      [{messages}, saved] = await Promise.all([api(`/api/conversations/${id}/messages`), api(`/api/conversations/${id}/state`)]);
    } catch (error) {
      if (ticket === state.loading) { state.pending = false; thread.replaceChildren(); fail(error); }
      return;
    }
    if (ticket !== state.loading) return;

    const turns = [];
    for (const message of messages) {
      if (message.role === "user") turns.push(newTurn(message.content));
      else {
        if (!turns.length || turns[turns.length - 1].answer) turns.push(newTurn(""));
        turns[turns.length - 1].answer = message.content;
      }
    }
    // Stored events are grouped per task and matched to turns from the newest back.
    const groups = [];
    for (const event of saved.events || []) {
      if (event.type === "task_started") groups.push([]);
      if (groups.length) groups[groups.length - 1].push(event);
    }
    for (let g = groups.length - 1, t = turns.length - 1; g >= 0 && t >= 0; g--, t--) {
      groups[g].forEach(event => { if (!["usage", "error"].includes(event.type) || turns[t]) applyEvent(turns[t], event); });
    }
    const running = state.busy && state.busyId === id || Boolean(saved.live);
    turns.forEach(turn => { turn.running = false; turn.status = ""; });
    const last = turns[turns.length - 1];
    state.seqFloor = 0;
    if (last && running && !last.answer) {
      last.running = true; last.status = "Trabalhando";
      if (saved.live) {
        last.stream = saved.live.text; last.thinking = saved.live.thinking;
        state.seqFloor = Math.max(saved.live.seq, ...(groups[groups.length - 1] || []).map(e => e.seq || 0));
      }
    } else if (last && saved.outcome && saved.outcome !== "running") last.outcome = saved.outcome;
    state.turns = turns;
    state.pending = false;
    showContext(saved.usage);
    renderThread();
    state.queue.splice(0).forEach(handleConversationEvent);
    api("/api/ui-state", {json: {conversation_id: id}}).catch(() => {});
  }

  // ------------------------------------------------------------ composer e envio
  const input = $("input");
  function resize() { input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 220)}px`; renderComposer(); }
  function renderComposer() {
    const here = state.busy && state.busyId === state.activeId && state.view === "chat";
    $("stop").hidden = !here;
    $("send").hidden = here;
    $("send").disabled = state.busy || state.sending || (!input.value.trim() && !state.files.length);
    const notice = $("notice");
    notice.hidden = !(state.busy && !here);
    if (!notice.hidden && notice.dataset.id !== String(state.busyId)) {
      notice.dataset.id = String(state.busyId);
      const button = el("button", "chip", "Ver"); button.type = "button";
      button.onclick = () => state.busyId && selectConversation(state.busyId);
      notice.replaceChildren(el("span", "spinner"), el("span", "", "O Atlas está trabalhando em outra conversa."), button);
    }
  }
  function setBusy(busy, id = null) {
    state.busy = busy; state.busyId = busy ? id : null;
    renderSidebar(); renderComposer();
  }
  input.addEventListener("input", resize);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("composer").requestSubmit(); }
  });
  $("composer").addEventListener("submit", event => {
    event.preventDefault();
    send(input.value.trim());
  });

  async function send(text) {
    if (!token) return showTokenDialog();
    if (state.busy || state.sending || state.pending || (!text && !state.files.length)) return;
    stopVoice();
    state.sending = true;
    const files = state.files;
    const shown = text || "[mídia enviada]";
    state.files = []; renderAttachments();
    input.value = ""; resize();
    if (state.view !== "chat") { state.view = "chat"; state.activeId = null; state.turns = []; }
    const turn = newTurn(shown);
    turn.running = true; turn.status = "Enviando";
    state.turns.push(turn);
    if (state.turns.length === 1) renderThread();
    else { thread.append(turnNode(turn)); state.turns.forEach(paintTurn); state.stick = true; toBottom(); }
    try {
      if (state.activeId === null) {
        const {id} = await api("/api/conversations", {method: "POST"});
        state.conversations.unshift({id, title: text.replace(/\n/g, " ").slice(0, 60) || "Nova conversa", updated_at: new Date().toISOString()});
        // The user may have opened another chat while this one was being created.
        if (state.turns.includes(turn)) state.activeId = id;
        turn.conversationId = id;
        api("/api/ui-state", {json: {conversation_id: id}}).catch(() => {});
      }
      const id = turn.conversationId || state.activeId;
      state.seqFloor = 0;
      setBusy(true, id);
      const form = new FormData();
      form.append("task", text);
      form.append("conversation_id", String(id));
      files.forEach(file => form.append("files", file));
      await api("/api/task", {method: "POST", body: form});
      refreshConversations();
    } catch (error) {
      fail(error);
      state.turns = state.turns.filter(t => t !== turn);
      turn.node.remove();
      if (!state.turns.length && state.view === "chat") renderThread();
      input.value = text; state.files = files; renderAttachments(); resize();
      await syncStatus();
    } finally {
      state.sending = false; renderComposer();
    }
  }

  $("stop").onclick = async () => {
    try { await api("/api/task/cancel", {method: "POST"}); toast("Interrompendo a tarefa"); }
    catch (error) { fail(error); }
  };

  // ------------------------------------------------------------ anexos e voz
  function renderAttachments() {
    const box = $("attachments");
    box.replaceChildren(...state.files.map((file, index) => {
      const chip = el("div", "attachment");
      if (file.type.startsWith("image/")) { const img = image(URL.createObjectURL(file), ""); img.onload = () => URL.revokeObjectURL(img.src); chip.append(img); }
      const remove = el("button", "row-action"); remove.type = "button"; remove.setAttribute("aria-label", `Remover ${file.name}`);
      remove.append(icon("close"));
      remove.onclick = () => { state.files = state.files.filter((_, i) => i !== index); renderAttachments(); renderComposer(); };
      chip.append(el("span", "", file.name), remove);
      return chip;
    }));
    box.hidden = !state.files.length;
  }
  const addFiles = files => { state.files = [...state.files, ...files]; renderAttachments(); renderComposer(); };
  $("attach").onclick = () => $("file-input").click();
  $("file-input").onchange = () => { addFiles(Array.from($("file-input").files)); $("file-input").value = ""; };
  input.addEventListener("paste", event => {
    const files = Array.from(event.clipboardData.files).filter(f => f.type.startsWith("image/"));
    if (files.length) { event.preventDefault(); addFiles(files); }
  });
  document.addEventListener("dragover", event => event.preventDefault());
  document.addEventListener("drop", event => {
    event.preventDefault();
    addFiles(Array.from(event.dataTransfer.files).filter(f => /^(image|video)\//.test(f.type)));
  });

  async function micStream() {
    // Fora de localhost/HTTPS o navegador nem expõe o microfone.
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error(`O navegador bloqueia o microfone em ${location.host}. Abra http://localhost:${location.port}`);
    }
    try { return await navigator.mediaDevices.getUserMedia({audio: true}); }
    catch (error) {
      const reasons = {NotAllowedError: "Microfone bloqueado. Permita no ícone ao lado do endereço.",
        NotFoundError: "Nenhum microfone encontrado.", NotReadableError: "O microfone não respondeu. Reconecte o fone."};
      throw new Error(reasons[error.name] || `Não consegui acessar o microfone (${error.name}).`);
    }
  }

  let recorder = null;
  $("mic").onclick = async () => {
    if (recorder && recorder.state === "recording") return recorder.stop();
    try {
      const stream = await micStream();
      const chunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      recorder.onstop = async () => {
        $("mic").classList.remove("recording");
        stream.getTracks().forEach(track => track.stop());
        const blob = new Blob(chunks, {type: "audio/webm"});
        if (blob.size < 500) return;
        input.placeholder = "Transcrevendo";
        try {
          const form = new FormData(); form.append("audio", blob, "gravacao.webm");
          const {text} = await api("/api/transcribe", {method: "POST", body: form});
          if (text) { input.value = input.value ? `${input.value} ${text}` : text; resize(); input.focus(); }
        } catch (error) { toast(`Não consegui transcrever: ${error.message}`); }
        finally { input.placeholder = "Peça algo ao Atlas"; }
      };
      recorder.start();
      $("mic").classList.add("recording");
    } catch (error) { fail(error); }
  };

  // ------------------------------------------------------------ modo de voz
  // Ligou, já escuta. Dois segundos de silêncio depois da fala enviam; terminada a
  // resposta, volta a escutar. As falas aparecem na conversa aberta.
  const SILENCE_MS = 2000, NO_SPEECH_MS = 15000, MAX_TURN_MS = 60000, TICK_MS = 50;
  const voice = {stream: null, context: null, analyser: null, recorder: null, timer: null,
    audio: null, abort: null, turn: null, session: 0, phase: "idle"};
  const voiceBar = $("voice-bar");
  function voiceState(phase, status) {
    voice.phase = phase;
    $("voice-status").textContent = status;
    $("voice-talk").classList.toggle("listening", phase === "listening");
    $("voice-talk").style.setProperty("--level", 0);
    $("voice-talk").disabled = phase === "thinking";
    $("voice-icon").setAttribute("href", phase === "speaking" ? "#i-stop" : "#i-mic");
  }
  function stopRecording(send) {
    clearInterval(voice.timer);
    const recorder = voice.recorder;
    voice.recorder = null;
    if (!recorder || recorder.state !== "recording") return;
    recorder.discard = !send;
    recorder.stop();
  }
  function releaseMic() {
    stopRecording(false);
    voice.stream?.getTracks().forEach(track => track.stop());
    voice.context?.close();
    voice.stream = voice.context = voice.analyser = null;
  }
  function pauseVoice(status) { releaseMic(); voiceState("idle", status); }

  async function listen() {
    const session = voice.session;
    stopRecording(false);
    voice.audio?.pause();
    voiceState("starting", "Abrindo o microfone");
    try {
      if (!voice.stream) {
        const stream = await micStream();
        if (session !== voice.session) return stream.getTracks().forEach(track => track.stop());
        voice.stream = stream;
        voice.context = new AudioContext();
        voice.analyser = voice.context.createAnalyser();
        voice.analyser.fftSize = 2048;
        voice.context.createMediaStreamSource(stream).connect(voice.analyser);
      }
      await voice.context.resume();
    } catch (error) { if (session === voice.session) pauseVoice(error.message); return; }
    if (session !== voice.session) return;

    const chunks = [];
    const recorder = voice.recorder = new MediaRecorder(voice.stream);
    recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
    recorder.onstop = () => {
      if (!recorder.discard && session === voice.session) voiceSend(new Blob(chunks, {type: "audio/webm"}), session);
    };
    recorder.start();
    voiceState("listening", "Ouvindo");

    // O ruído de fundo é o menor volume dos últimos 3 s, então um ventilador
    // ligado não conta como fala. Fala = bem acima dele por alguns instantes.
    const samples = new Float32Array(voice.analyser.fftSize), recent = [];
    const started = Date.now();
    let loud = 0, spoke = false, lastVoice = 0;
    voice.timer = setInterval(() => {
      voice.analyser.getFloatTimeDomainData(samples);
      const level = Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length);
      recent.push(level);
      if (recent.length > 3000 / TICK_MS) recent.shift();
      const now = Date.now();
      if (level > Math.max(0.01, Math.min(...recent) * 3)) {
        loud++;
        if (loud >= 3) spoke = true;
        if (spoke) lastVoice = now;
      } else loud = 0;
      $("voice-talk").style.setProperty("--level", Math.min(1, level * 8));
      if (spoke && (now - lastVoice >= SILENCE_MS || now - started >= MAX_TURN_MS)) stopRecording(true);
      else if (!spoke && now - started >= NO_SPEECH_MS) pauseVoice("Não ouvi nada. Aperte para falar");
    }, TICK_MS);
  }

  function showVoiceTurn(text) {
    const turn = newTurn(text);
    turn.running = true; turn.status = "Pensando";
    state.turns.push(turn);
    if (state.turns.length === 1) renderThread();
    else thread.append(turnNode(turn));
    paintTurn(turn); state.stick = true; toBottom();
    return turn;
  }
  function finishVoiceTurn(answer) {
    const turn = voice.turn;
    voice.turn = null;
    if (!turn) return;
    turn.answer = answer; turn.running = false; turn.status = "";
    paintTurn(turn);
    if (state.stick) toBottom();
  }

  async function voiceSend(blob, session) {
    voiceState("thinking", "Transcrevendo");
    voice.abort = new AbortController();
    const signal = voice.abort.signal;
    try {
      const audio = new FormData();
      audio.append("audio", blob, "gravacao.webm");
      const {text} = await api("/api/transcribe", {method: "POST", body: audio, signal});
      if (session !== voice.session) return;
      if (!text) return listen();  // barulho sem palavras: continua ouvindo
      voice.turn = showVoiceTurn(text);  // a fala aparece antes da resposta
      voiceState("thinking", "Pensando");
      if (state.activeId === null) {
        const {id} = await api("/api/conversations", {method: "POST", signal});
        if (session !== voice.session) return;
        state.activeId = id;
        state.conversations.unshift({id, title: text.slice(0, 60), updated_at: new Date().toISOString()});
        renderSidebar();
        api("/api/ui-state", {json: {conversation_id: id}}).catch(() => {});
      }
      const form = new FormData();
      form.append("task", text);
      form.append("conversation_id", String(state.activeId));
      const data = await api("/api/voz", {method: "POST", body: form, signal});
      if (session !== voice.session) return;
      finishVoiceTurn(data.resposta);
      refreshConversations();
      voice.audio = new Audio(`data:audio/wav;base64,${data.audio}`);
      // Só volta a escutar depois de falar, para não ouvir a própria voz.
      voice.audio.onended = () => { if (session === voice.session) listen(); };
      voiceState("speaking", "Falando. Aperte para interromper");
      await voice.audio.play();
    } catch (error) {
      if (session !== voice.session || error.name === "AbortError") return;
      finishVoiceTurn(`Falha no modo de voz: ${error.message}`);
      pauseVoice(error.message);
    }
  }

  // Encerrar, mudar de conversa ou mandar texto desliga o modo de voz.
  function stopVoice() {
    voice.session++;
    releaseMic();
    voice.audio?.pause();
    voice.abort?.abort();
    finishVoiceTurn("Modo de voz encerrado antes da resposta.");
    voice.phase = "idle";
    voiceBar.hidden = true;
    $("voice").classList.remove("active");
  }

  // Ouvindo: envia já. Falando: interrompe e escuta. Parado: escuta.
  $("voice-talk").onclick = () => {
    if (voice.phase === "listening") stopRecording(true);
    else if (voice.phase !== "starting") listen();
  };
  $("voice").onclick = () => {
    if (!voiceBar.hidden) return stopVoice();
    if (!token) return showTokenDialog();
    if (state.busy || state.sending || state.pending) return toast("Aguarde a tarefa atual terminar.");
    if (state.view !== "chat") newChat();
    voiceBar.hidden = false;
    $("voice").classList.add("active");
    listen();
  };
  $("voice-close").onclick = stopVoice;

  $("see-screen").onclick = async () => {
    if (!await ask({title: "Ver sua tela", message: "Capturar e mostrar uma imagem da tela atual?"})) return;
    try {
      const {image_name} = await api("/api/screenshot");
      openViewer(image(authed(`/api/screenshot-file/${encodeURIComponent(image_name)}`), "Tela do computador"));
    } catch (error) { fail(error); }
  };

  // ------------------------------------------------------------ habilidades
  async function showSkills() {
    stopVoice();
    const ticket = ++state.loading;
    state.view = "skills"; state.pending = false;
    closeDrawers(); renderSidebar(); renderComposer();
    thread.replaceChildren(el("div", "list-empty", "Carregando"));
    try {
      const {skills} = await api("/api/skills");
      if (ticket !== state.loading) return;
      if (!skills.length) return thread.replaceChildren(el("div", "list-empty", "Nenhuma habilidade registrada ainda."));
      thread.replaceChildren(...skills.map(skill => {
        const card = el("div", "skill");
        const button = el("button", "chip", "Usar"); button.type = "button";
        button.onclick = () => { if (state.busy) return toast("Aguarde a tarefa atual terminar."); newChat(); send(`Executar skill: ${skill.name}`); };
        card.append(el("strong", "", skill.name), el("p", "", skill.description || ""), button);
        return card;
      }));
    } catch (error) { if (ticket === state.loading) thread.replaceChildren(el("div", "list-empty", error.message)); }
  }

  // ------------------------------------------------------------ painel de ambiente
  const panel = $("panel");
  function togglePanel(open = panel.hidden) {
    panel.hidden = !open;
    $("toggle-panel").setAttribute("aria-expanded", String(open));
    $("scrim").hidden = !(open && narrow());
    localStorage.setItem("atlas_panel", open ? "1" : "");
    if (open && token) { refreshFolders(); pollMetrics(); }
  }
  $("toggle-panel").onclick = () => togglePanel();
  $("close-panel").onclick = () => togglePanel(false);
  $("toggle-sidebar").onclick = () => {
    if (narrow()) { const open = $("sidebar").classList.toggle("open"); $("scrim").hidden = !open; }
    else document.body.classList.toggle("no-sidebar");
  };
  $("scrim").onclick = closeDrawers;

  async function refreshFolders(path = ".") {
    try {
      const folders = await api("/api/folders");
      $("folder-path").textContent = folders.active;
      const {entries} = await api(`/api/folders/files?path=${encodeURIComponent(path)}`);
      const nodes = entries.map(entry => {
        const button = el("button"); button.type = "button";
        button.append(icon(entry.directory ? "folder" : "file"), el("span", "", entry.name));
        button.onclick = () => entry.directory ? refreshFolders(entry.path) : previewFile(entry.path);
        return button;
      });
      if (path !== ".") {
        const back = el("button"); back.type = "button";
        back.append(icon("up"), el("span", "", "Voltar à raiz")); back.onclick = () => refreshFolders();
        nodes.unshift(back);
      }
      $("folder-files").replaceChildren(...nodes);
    } catch (error) { $("folder-path").textContent = error.message; }
  }
  $("choose-folder").onclick = async () => {
    if (state.busy) return toast("Interrompa a tarefa antes de trocar de pasta.");
    try {
      if (window.atlasDesktop) await window.atlasDesktop.selectFolder();
      else {
        const path = await ask({title: "Abrir pasta", message: "Digite o caminho da pasta. Ao confirmar, você permite a leitura nesta sessão. Alterações e comandos são confirmados separadamente.", input: true});
        if (!path) return;
        await api("/api/folders/select", {json: {path, confirmed: true}});
      }
      await refreshFolders();
    } catch (error) { fail(error); }
  };
  $("revoke-folder").onclick = async () => {
    try { await api("/api/folders/revoke", {json: {path: $("folder-path").textContent}}); await refreshFolders(); }
    catch (error) { fail(error); }
  };
  $("index-folder").onclick = async () => {
    if (state.busy) return toast("Aguarde a tarefa terminar.");
    const path = $("folder-path").textContent;
    if (!await ask({title: "Indexar documentos", message: "O Atlas lerá textos e código desta pasta e salvará trechos no banco local. Arquivos ocultos e credenciais conhecidas são ignorados.", details: path})) return;
    $("index-folder").disabled = true;
    try { const r = await api("/api/documents/index", {json: {confirmed: true}}); toast(`Indexados: ${r.indexed}. Sem mudanças: ${r.unchanged}. Erros: ${r.errors.length}.`); }
    catch (error) { fail(error); }
    finally { $("index-folder").disabled = false; }
  };
  $("reset-permissions").onclick = async () => {
    try { await api("/api/permissions/reset", {method: "POST"}); toast("Permissões redefinidas."); }
    catch (error) { fail(error); }
  };
  $("integrations").onclick = async () => {
    try {
      const info = await api("/api/integrations");
      openViewer(el("pre", "", [`Modelo: ${info.model}`, `Banco: ${info.database}`, `RAG: ${info.rag.backend}`,
        `Trechos indexados: ${info.documents.chunks}`, `REA: ${info.rea ? "instalado" : "ausente (npm ci --prefix integrations/rea)"}`, "",
        ...Object.entries(info.dependencies).map(([name, ok]) => `${name}: ${ok ? "instalado" : "dependência opcional ausente"}`),
        `OCR: ${info.ocr ? "instalado" : "Tesseract ausente"}`, `Vídeos: ${info.video ? "instalado" : "FFmpeg ausente"}`, "",
        `Ferramentas: ${info.tools.join(", ")}`, "", ...info.warnings].join("\n")));
    } catch (error) { fail(error); }
  };

  const gb = mb => (mb / 1024).toFixed(1);
  async function pollMetrics() {
    if (panel.hidden || !token) return;
    try {
      const data = await api("/api/metrics");
      const meter = (name, used, total) => {
        $(`m-${name}`).textContent = total ? `${gb(used)} de ${gb(total)} GB` : "indisponível";
        $(`b-${name}`).style.width = total ? `${Math.round(100 * used / total)}%` : "0";
      };
      meter("vram", data.vram.used_mb, data.vram.available ? data.vram.total_mb : 0);
      meter("ram", data.ram.total_mb - data.ram.available_mb, data.ram.total_mb);
      $("m-model").textContent = data.model ? `${data.model.gpu_percent}% (${gb(data.model.gpu_mb)} de ${gb(data.model.size_mb)} GB)` : "não carregado";
      $("m-tps").textContent = data.avg_tps ? `${data.avg_tps} tokens/s` : "—";
      $("m-net").textContent = data.internet ? "conectada" : "offline";
    } catch { /* o indicador de conexão já avisa */ }
  }

  // ------------------------------------------------------------ permissões
  const handledApprovals = new Set();
  let openApproval = null;
  async function pollApprovals() {
    if (!token) return;
    let requests;
    try { ({requests} = await api("/api/approvals")); } catch { return; }
    for (const request of requests) {
      if (handledApprovals.has(request.id)) continue;
      handledApprovals.add(request.id);
      openApproval = request.id;
      const conversationId = Number((request.scope || "").split(":", 1)[0]);
      const conv = state.conversations.find(c => c.id === conversationId);
      const choice = await ask({
        title: "Atlas precisa da sua permissão",
        message: `${conv ? `Conversa: ${conv.title}\n` : ""}Ação: ${(TOOLS[request.tool] || [request.tool])[0]}\n“Permitir objetivo” libera as próximas ações até esta tarefa terminar. Comandos e scripts aprovados podem acessar recursos fora da pasta ativa.`,
        details: JSON.stringify(request.arguments, null, 2),
        ok: request.scope ? "Permitir objetivo" : "Permitir",
        extra: request.scope ? "Permitir só esta ação" : "",
      });
      openApproval = null;
      try { await api(`/api/approvals/${request.id}`, {json: {approved: Boolean(choice), remember: choice === "ok"}}); }
      catch { /* expirou ou a tarefa foi interrompida */ }
    }
  }

  // ------------------------------------------------------------ eventos ao vivo
  function handleConversationEvent(event) {
    if (event.seq && event.seq <= state.seqFloor) return;
    let turn = state.turns[state.turns.length - 1];
    // A task started from another window has no local turn yet.
    if (event.type === "task_started" && (!turn || (!turn.running && turn.answer))) {
      turn = newTurn(event.task); turn.running = true; state.turns.push(turn);
      if (state.turns.length === 1) thread.replaceChildren(turnNode(turn)); else thread.append(turnNode(turn));
    }
    if (!turn) return;
    applyEvent(turn, event);
    schedulePaint(turn);
  }

  function onEvent(event) {
    const id = event.conversation_id;
    if (event.type === "approval_requested") pollApprovals();
    if (event.type === "approval_closed" && openApproval === event.id && closeDialog) closeDialog();
    if (event.type === "task_started") setBusy(true, id);
    if (event.type === "worker_idle") { setBusy(false); refreshConversations(); pollMetrics(); }
    if (id === state.activeId && state.view === "chat" && id !== null && id !== undefined) {
      if (state.pending) state.queue.push(event); else handleConversationEvent(event);
    }
  }

  let socket = null, retry = 1000;
  function connection(on, label) { $("conn-dot").classList.toggle("on", on); $("conn-label").textContent = label; }
  function connect() {
    if (socket) { socket.onclose = null; socket.close(); }
    connection(false, "conectando…");
    socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/events?token=${encodeURIComponent(token)}`);
    let reconnected = retry > 1000;
    socket.onopen = () => {
      connection(true, "conectado"); retry = 1000;
      syncStatus().then(() => { if (reconnected && state.activeId && state.view === "chat") selectConversation(state.activeId); });
    };
    socket.onmessage = message => { try { onEvent(JSON.parse(message.data)); } catch (error) { console.error(error); } };
    socket.onclose = event => {
      if (event.code === 1008) { localStorage.removeItem("atlas_token"); token = ""; connection(false, "token inválido"); return showTokenDialog(); }
      connection(false, "reconectando…");
      retry = Math.min(retry * 1.6, 15000);
      setTimeout(connect, retry);
    };
  }

  async function syncStatus() {
    if (!token) return;
    try {
      const status = await api("/api/status");
      const finishedHere = state.busy && !status.busy && state.busyId === state.activeId && !state.sending;
      if (!state.sending && (status.busy !== state.busy || status.conversation_id !== state.busyId)) setBusy(Boolean(status.busy), status.conversation_id);
      if (finishedHere && state.activeId && state.turns.some(t => t.running)) selectConversation(state.activeId);
      pollApprovals();
    } catch { /* a reconexão tenta novamente */ }
  }

  // ------------------------------------------------------------ início
  const tokenDialog = $("token-dialog");
  function showTokenDialog() { if (!tokenDialog.open) tokenDialog.showModal(); }
  tokenDialog.oncancel = event => event.preventDefault();
  $("token-form").addEventListener("submit", event => {
    event.preventDefault();
    const value = $("token-input").value.trim();
    if (!value) return;
    token = value; localStorage.setItem("atlas_token", token);
    tokenDialog.close();
    boot().catch(fail);
  });

  $("new-chat").onclick = newChat;
  $("nav-skills").onclick = showSkills;

  // ------------------------------------------------------------ configurações
  const settingsDialog = $("settings-dialog");
  const providerDialog = $("provider-dialog");
  let settingsData = null;
  let editingId = null;
  // Local DOM builder: mk(tag, {attrs}, ...children). The shared mk() only takes
  // (tag, className, text), so this one handles attributes and child nodes.
  const mk = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v;
      else if (k in n) n[k] = v; else n.setAttribute(k, v);
    }
    for (const c of kids) n.append(c);
    return n;
  };

  async function openSettings() {
    if (!token) return showTokenDialog();
    try {
      settingsData = await api("/api/settings");
      renderSettings();
      if (!settingsDialog.open) settingsDialog.showModal();
    } catch (e) { toast("Falha ao carregar configurações: " + e.message); }
  }

  function renderSettings() {
    const d = settingsData;
    const list = $("providers-list");
    list.innerHTML = "";
    d.providers.forEach(p => {
      const active = p.id === d.primary_id;
      const row = mk("div", {class: "provider-row" + (active ? " active" : "")});
      const left = mk("label", {class: "provider-pick"});
      const radio = mk("input", {type: "radio", name: "primary"});
      radio.checked = active;
      radio.onchange = () => setRoles({primary_id: p.id});
      left.append(radio, mk("div", {class: "provider-meta"},
        mk("strong", {}, p.name || "(sem nome)"),
        mk("span", {}, `${p.kind} · ${p.model || "sem modelo"}${p.has_key ? " · 🔑" : ""}${p.vision ? " · 👁" : ""}`)));
      const edit = mk("button", {class: "chip", type: "button"}, "Editar");
      edit.onclick = () => openProvider(p);
      row.append(left, edit);
      list.append(row);
    });
    $("team-mode").checked = !!d.team_mode;
    $("teammate-row").hidden = !d.team_mode;
    const sel = $("teammate-select");
    sel.innerHTML = "";
    d.providers.filter(p => p.id !== d.primary_id).forEach(p => {
      const o = mk("option", {value: p.id}, p.name);
      if (p.id === d.teammate_id) o.selected = true;
      sel.append(o);
    });
    if (!sel.children.length) sel.append(mk("option", {value: ""}, "nenhum outro provedor"));
    // ARTEX
    $("artex-enabled").checked = !!d.artex.enabled;
    $("artex-url").value = d.artex.base_url || "";
    $("artex-password").value = "";
    const h = d.artex_health || {};
    $("artex-status").textContent = h.ok ? "online" : (h.configured ? "offline" : "não configurado");
    $("artex-status").className = "settings-status " + (h.ok ? "ok" : "warn");
  }

  async function setRoles(patch) {
    try { settingsData = await api("/api/settings/roles", {json: patch}); renderSettings(); toast("Aplicado"); }
    catch (e) { toast("Falha: " + e.message); }
  }

  function openProvider(p) {
    editingId = p ? p.id : null;
    $("provider-title").textContent = p ? "Editar provedor" : "Novo provedor";
    const kindSel = $("pv-kind");
    kindSel.innerHTML = "";
    Object.entries(settingsData.kinds).forEach(([k, v]) => kindSel.append(mk("option", {value: k}, v.label)));
    kindSel.value = p ? p.kind : "anthropic";
    const applyKindDefaults = () => {
      const info = settingsData.kinds[kindSel.value] || {};
      if (!$("pv-base").value || !p) $("pv-base").value = info.base_url || "";
    };
    kindSel.onchange = () => { $("pv-base").value = (settingsData.kinds[kindSel.value] || {}).base_url || ""; };
    $("pv-name").value = p ? p.name : "";
    $("pv-base").value = p ? p.base_url : (settingsData.kinds[kindSel.value] || {}).base_url || "";
    $("pv-model").value = p ? p.model : "";
    $("pv-key").value = "";
    $("pv-key").placeholder = p && p.has_key ? "(mantida se em branco)" : "cole a API key";
    $("pv-vision").checked = p ? !!p.vision : false;
    $("pv-delete").style.display = p ? "" : "none";
    $("pv-status").textContent = "";
    if (!providerDialog.open) providerDialog.showModal();
  }

  function providerForm() {
    return {
      id: editingId || undefined,
      name: $("pv-name").value.trim(),
      kind: $("pv-kind").value,
      base_url: $("pv-base").value.trim(),
      model: $("pv-model").value.trim(),
      api_key: $("pv-key").value,
      vision: $("pv-vision").checked,
    };
  }

  $("add-provider").onclick = () => openProvider(null);
  $("pv-cancel").onclick = () => providerDialog.close();
  $("pv-save").onclick = async () => {
    try {
      await api("/api/settings/providers", {json: {...providerForm(), activate: editingId === null && settingsData.providers.length === 0}});
      providerDialog.close();
      settingsData = await api("/api/settings"); renderSettings();
      toast("Provedor salvo");
    } catch (e) { toast("Falha ao salvar: " + e.message); }
  };
  $("pv-delete").onclick = async () => {
    if (!editingId) return;
    try { await api(`/api/settings/providers/${editingId}`, {method: "DELETE"}); providerDialog.close();
      settingsData = await api("/api/settings"); renderSettings(); toast("Provedor excluído"); }
    catch (e) { toast("Falha: " + e.message); }
  };
  $("pv-test").onclick = async () => {
    $("pv-status").textContent = "testando…"; $("pv-status").className = "settings-status";
    try {
      const r = await api("/api/settings/provider-test", {json: providerForm()});
      $("pv-status").textContent = r.models && r.models.length ? `ok — ${r.models.length} modelos` : "conexão ok";
      $("pv-status").className = "settings-status ok";
    } catch (e) { $("pv-status").textContent = "falhou: " + e.message; $("pv-status").className = "settings-status warn"; }
  };

  $("team-mode").onchange = e => {
    const tid = $("teammate-select").value;
    setRoles({team_mode: e.target.checked, ...(tid ? {teammate_id: tid} : {})});
  };
  $("teammate-select").onchange = e => setRoles({teammate_id: e.target.value});

  $("artex-save").onclick = async () => {
    try {
      settingsData = (await api("/api/settings/artex", {json: {
        enabled: $("artex-enabled").checked, base_url: $("artex-url").value.trim(), password: $("artex-password").value,
      }}));
      settingsData = await api("/api/settings"); renderSettings(); toast("ARTEX salvo");
    } catch (e) { toast("Falha: " + e.message); }
  };
  $("artex-test").onclick = async () => {
    $("artex-status").textContent = "testando…"; $("artex-status").className = "settings-status";
    try {
      const r = await api("/api/settings/artex-test", {json: {base_url: $("artex-url").value.trim(), password: $("artex-password").value}});
      const msg = r.health && r.health.ok ? (r.login === false ? "online, mas senha inválida" : "online e autenticado") : "offline";
      $("artex-status").textContent = msg;
      $("artex-status").className = "settings-status " + (r.health && r.health.ok ? "ok" : "warn");
    } catch (e) { $("artex-status").textContent = "falhou: " + e.message; $("artex-status").className = "settings-status warn"; }
  };

  $("nav-settings").onclick = openSettings;
  $("settings-close").onclick = () => settingsDialog.close();

  $("chat-search").oninput = renderSidebar;
  document.addEventListener("keydown", event => {
    if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "o") { event.preventDefault(); newChat(); }
    if (event.key === "Escape" && !dialog.open && !viewer.open) closeDrawers();
  });

  let timers = [];
  async function boot() {
    connect();
    timers.forEach(clearInterval);
    timers = [setInterval(syncStatus, 4000), setInterval(pollMetrics, 5000)];
    api("/api/info").then(info => { $("model-name").textContent = info.model_served_name || ""; }).catch(() => {});
    if (localStorage.getItem("atlas_panel") && !narrow()) togglePanel(true);
    await syncStatus();
    if (!await refreshConversations()) return;
    const preferences = await api("/api/ui-state").catch(() => ({}));
    const saved = state.conversations.find(c => c.id === (state.busyId || preferences.conversation_id));
    if (saved) await selectConversation(saved.id); else newChat();
  }

  renderThread(); renderComposer();
  if (window.atlasDesktop) window.atlasDesktop.connection().then(c => { token = c.token; return boot(); }).catch(fail);
  else if (token) boot().catch(fail);
  else { connection(false, "sem token"); showTokenDialog(); }
})();
