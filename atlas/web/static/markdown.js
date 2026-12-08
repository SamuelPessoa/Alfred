/* Small Markdown renderer. Builds DOM nodes only: model output is never parsed as HTML. */
window.AtlasMarkdown = (() => {
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = name => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#i-${name}`);
    svg.appendChild(use);
    return svg;
  };
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); return true; }
    catch {
      // Plain-HTTP LAN access has no clipboard API.
      const area = el("textarea"); area.value = text; document.body.appendChild(area); area.select();
      const ok = document.execCommand("copy"); area.remove(); return ok;
    }
  }
  function copyButton(getText, label = "Copiar") {
    const button = el("button", "copy-button");
    button.type = "button";
    const caption = el("span", "", label);
    button.append(icon("copy"), caption);
    button.addEventListener("click", async () => {
      caption.textContent = (await copy(getText())) ? "Copiado" : "Falhou";
      setTimeout(() => { caption.textContent = label; }, 1500);
    });
    return button;
  }

  const INLINE = /(`[^`\n]+`)|(\*\*(?:[^*]|\*(?!\*))+\*\*)|(\*[^*\s][^*\n]*\*)|(\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;
  function link(url, label) {
    const a = el("a", "", label);
    a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
    return a;
  }
  function inline(parent, text) {
    let last = 0;
    for (const match of text.matchAll(INLINE)) {
      parent.append(text.slice(last, match.index));
      const [token, code, bold, italic, named, bare] = match;
      if (code) parent.append(el("code", "", code.slice(1, -1)));
      else if (bold) { const n = el("strong"); inline(n, bold.slice(2, -2)); parent.append(n); }
      else if (italic) { const n = el("em"); inline(n, italic.slice(1, -1)); parent.append(n); }
      else if (named) { const cut = named.indexOf("]("); parent.append(link(named.slice(cut + 2, -1), named.slice(1, cut))); }
      else if (bare) parent.append(link(bare, bare));
      last = match.index + token.length;
    }
    parent.append(text.slice(last));
  }

  const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
  const BLOCK = /^(```|#{1,6}\s|>|\s*([-*+]|\d+[.)])\s+|\s*(-{3,}|\*{3,})\s*$)/;
  const cells = line => line.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());

  function render(source) {
    const root = document.createDocumentFragment();
    const lines = String(source || "").replace(/\r/g, "").split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      let match;
      if (!line.trim()) { i++; continue; }
      if ((match = line.match(/^\s*```(.*)$/))) {
        const body = [];
        for (i++; i < lines.length && !/^\s*```\s*$/.test(lines[i]); i++) body.push(lines[i]);
        i++;
        const text = body.join("\n");
        const box = el("div", "code-block"), head = el("div", "code-head");
        head.append(el("span", "", match[1].trim() || "código"), copyButton(() => text));
        const pre = el("pre"); pre.appendChild(el("code", "", text));
        box.append(head, pre); root.append(box);
      } else if ((match = line.match(/^(#{1,6})\s+(.*)$/))) {
        const h = el(`h${Math.min(match[1].length + 2, 6)}`); inline(h, match[2]); root.append(h); i++;
      } else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { root.append(el("hr")); i++; }
      else if (line.startsWith(">")) {
        const quote = [];
        while (i < lines.length && lines[i].startsWith(">")) quote.push(lines[i++].replace(/^>\s?/, ""));
        const q = el("blockquote"); q.append(render(quote.join("\n"))); root.append(q);
      } else if (line.includes("|") && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] || "")) {
        const wrap = el("div", "table-wrap"), table = el("table"), head = table.createTHead().insertRow();
        cells(line).forEach(c => { const th = el("th"); inline(th, c); head.append(th); });
        const body = table.createTBody();
        for (i += 2; i < lines.length && lines[i].includes("|"); i++) {
          const row = body.insertRow();
          cells(lines[i]).forEach(c => inline(row.insertCell(), c));
        }
        wrap.append(table); root.append(wrap);
      } else if (LIST.test(line)) {
        const stack = [];
        while (i < lines.length && (match = lines[i].match(LIST))) {
          const depth = match[1].length, tag = /\d/.test(match[2]) ? "ol" : "ul";
          while (stack.length && depth < stack[stack.length - 1].depth) stack.pop();
          if (!stack.length || depth > stack[stack.length - 1].depth) {
            const list = el(tag);
            if (tag === "ol") list.start = parseInt(match[2], 10);
            const parent = stack.length ? stack[stack.length - 1].list.lastElementChild : root;
            parent.append(list); stack.push({depth, list});
          }
          const item = el("li"); inline(item, match[3]); stack[stack.length - 1].list.append(item); i++;
        }
      } else {
        const p = el("p");
        inline(p, line); i++;
        while (i < lines.length && lines[i].trim() && !BLOCK.test(lines[i])) { p.append(el("br")); inline(p, lines[i++]); }
        root.append(p);
      }
    }
    return root;
  }
  return {render, el, icon, copyButton};
})();
