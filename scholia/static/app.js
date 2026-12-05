(() => {
"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => s.replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const J = (url, method, body) => fetch(url, {method, headers: {"Content-Type": "application/json"}, body: body ? JSON.stringify(body) : undefined})
  .then(async r => { if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); } return r.json(); });

/* ---- small, safe markdown renderer: everything is escaped first, so model output can never inject HTML ---- */
function inline(s) {
  s = esc(s).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>").replace(/(^|\W)_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>");
  // [S1], [S1][S2] and grouped forms like [S1, S4] or [S1; S2] all become clickable chips
  return s.replace(/\[(S\d+(?:\s*[,;]\s*S\d+)*)\]/g, (m, g) =>
    g.match(/S\d+/g).map(t => `<a class="cite" href="#src-${t.slice(1)}" data-n="${t.slice(1)}">${t}</a>`).join(" "));
}
function md(text) {
  const lines = text.replace(/\r/g, "").split("\n"); let out = "", i = 0, list = null;
  const close = () => { if (list) { out += `</${list}>`; list = null; } };
  while (i < lines.length) {
    const l = lines[i];
    let m;
    if (/^\s*\|.*\|\s*$/.test(l) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      close(); const row = x => x.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      out += "<table><thead><tr>" + row(l).map(c => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>"; i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { out += "<tr>" + row(lines[i]).map(c => `<td>${inline(c)}</td>`).join("") + "</tr>"; i++; }
      out += "</tbody></table>"; continue;
    }
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { close(); out += `<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`; }
    else if ((m = l.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); out += "<ul>"; list = "ul"; } out += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out += "<ol>"; list = "ol"; } out += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^>\s?(.*)/))) { close(); out += `<blockquote>${inline(m[1])}</blockquote>`; }
    else if (/^\s*---+\s*$/.test(l)) { close(); out += "<hr>"; }
    else if (!l.trim()) { close(); }
    else { close(); out += `<p>${inline(l)}</p>`; }
    i++;
  }
  close(); return out;
}
$$("[data-md]").forEach(el => { el.innerHTML = inline(el.textContent); });

/* ---- generic ---- */
document.addEventListener("submit", e => {
  const f = e.target, c = f.dataset.confirm;
  if (c && !confirm(c)) { e.preventDefault(); return; }
  const b = $("[data-busy]", f); if (b) { b.dataset.t = b.textContent; b.textContent = b.dataset.busy; setTimeout(() => b.disabled = true, 0); }
});
document.addEventListener("click", e => {
  const cp = e.target.closest("[data-copy]");
  if (cp) { const t = $(cp.dataset.copy).innerText; navigator.clipboard.writeText(t).then(() => { cp.textContent = "Copied"; setTimeout(() => cp.textContent = "Copy all", 1500); }); }
  const c = e.target.closest("a.cite");
  if (c) { const t = document.getElementById("src-" + c.dataset.n); if (t) { e.preventDefault(); t.scrollIntoView({block: "center"}); t.classList.add("hl"); setTimeout(() => t.classList.remove("hl"), 1600); } }
});
const sw = $("[data-switch]"); if (sw) sw.addEventListener("change", () => fetch(`/projects/${sw.value}/activate`, {method: "POST"}).then(() => location.href = "/"));
if (location.hash === "#project-settings") { const d = $("#project-settings"); if (d) d.open = true; }
const pill = $("#llm-pill");
if (pill) fetch("/api/ollama/status").then(r => r.json()).then(s => {
  const t = $(".txt", pill);
  if (!s.ok) { pill.classList.add("bad"); t.textContent = "Model offline: start Ollama"; }
  else if (!s.chat_ready) { pill.classList.add("bad"); t.innerHTML = `Chat model not installed. <a href="/settings">Choose one</a>`; }
  else { pill.classList.add("ok"); t.textContent = "Local model ready"; }
}).catch(() => { pill.classList.add("bad"); $(".txt", pill).textContent = "Model offline"; });

/* ---- settings ---- */
const sf = $("#settings-form");
if (sf) {
  const root = document.documentElement;
  sf.addEventListener("change", e => {          // live preview; nothing is saved until you press Save
    if (e.target.name === "theme") { if (e.target.value === "auto") root.removeAttribute("data-theme"); else root.dataset.theme = e.target.value; }
    if (e.target.name === "text_size") root.dataset.size = e.target.value;
  });
  sf.addEventListener("click", e => { const b = e.target.closest("[data-fill]"); if (b) $(b.dataset.fill).value = b.dataset.value; });
  const tm = $("#test-model"), out = $("#test-out");
  tm.addEventListener("click", async () => {
    tm.disabled = true; out.textContent = "Asking the model…";
    try { const r = await J("/api/ollama/test", "POST");
      out.textContent = r.ok ? `${r.model} answered in ${r.seconds}s: “${r.reply}”` : r.message; }
    catch (err) { out.textContent = err.message; } finally { tm.disabled = false; }
  });
}

/* ---- attach files: they join the library and are ticked for this conversation (shared by Workbench and Anonymise) ---- */
function initAttach(work, form, state, run) {
  const attach = $("#attach"), attached = $("#attached");
  const addToPicker = f => {
    let list = $(".picker ul", work);
    if (!list) {
      const pk = $(".picker", work); if (!pk) return;
      const none = $("p.muted", pk); if (none) none.remove();
      list = document.createElement("ul"); list.className = "plain"; pk.append(list);
    }
    let box = $(`input[name=doc][value="${f.id}"]`, work);
    if (!box) {
      const li = document.createElement("li"), lab = document.createElement("label"), span = document.createElement("span"), sm = document.createElement("small");
      box = document.createElement("input"); box.type = "checkbox"; box.name = "doc"; box.value = f.id;
      span.textContent = (f.title || f.name).slice(0, 70); sm.textContent = "just attached"; span.append(sm);
      lab.append(box, span); li.append(lab); list.prepend(li);
    }
    box.checked = true;
  };
  const upload = async files => {
    files = [...files]; if (!files.length || !attached) return;
    const fd = new FormData(); files.forEach(f => fd.append("files", f));
    state.textContent = `Reading ${files.length} file${files.length > 1 ? "s" : ""}…`; run.disabled = true;
    try {
      const r = await fetch("/api/work/attach", {method: "POST", body: fd});
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      for (const f of (await r.json()).files) {
        const li = document.createElement("li"), msg = document.createElement("span");
        if (f.error) { li.className = "bad"; msg.textContent = `✗ ${f.name}: ${f.error}`; li.append(msg); }
        else {
          addToPicker(f);
          msg.textContent = f.dup ? `✓ ${f.title || f.name} (already in your library, selected)` : `✓ ${f.title || f.name}: ${f.n_chunks} passages`;
          const a = document.createElement("a"); a.href = "/library/" + f.id; a.textContent = "check details"; a.target = "_blank";
          li.append(msg, a);
          if (!f.n_chunks && !f.dup) { const w = document.createElement("small"); w.textContent = f.note || "No text found."; li.append(w); }
        }
        attached.prepend(li);
      }
      state.textContent = "";
    } catch (err) { state.textContent = err.message; }
    finally { run.disabled = false; }
  };
  if (attach) {
    attach.addEventListener("change", () => { upload(attach.files); attach.value = ""; });
    ["dragenter", "dragover"].forEach(t => form.addEventListener(t, e => { e.preventDefault(); form.classList.add("drag"); }));
    ["dragleave", "drop"].forEach(t => form.addEventListener(t, e => { e.preventDefault(); form.classList.remove("drag"); }));
    form.addEventListener("drop", e => upload(e.dataTransfer.files));
  }
}

/* ---- anonymise ---- */
function anonymise(work) {

  const $id = id => document.getElementById(id);
  const go = $id("anon-go"), stop = $id("anon-stop"), state = $id("anon-state"), review = $id("anon-review");
  const boxes = () => $$("input[name=doc]", work);
  const pre = work.dataset.pre; if (pre) boxes().forEach(b => b.checked = b.value === pre);
  const sa = $("[data-selectall]", work); if (sa) sa.addEventListener("click", () => { const all = boxes().every(b => b.checked); boxes().forEach(b => b.checked = !all); });
  initAttach(work, $id("anon-setup"), state, go);
  let ents = [], last = null, ctl = null, timer = null;
  const body = extra => Object.assign({doc_ids: boxes().filter(b => b.checked).map(b => +b.value), text: $id("anon-paste").value}, extra || {});
  const el = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props || {}); n.append(...kids); return n; };
  const msg = t => { $id("anon-msg").textContent = t; };

  const drawMarked = (text, cls) => {            // text contains \u0001 ... \u0002 around highlighted spans
    const out = document.createElement("div"); out.className = "anon-text";
    text.split("\u0001").forEach((chunk, i) => {
      if (i === 0) { out.append(chunk); return; }
      const [hit, rest] = chunk.split("\u0002");
      out.append(el("mark", {className: cls, textContent: hit}), rest || "");
    });
    return out;
  };
  const drawTable = () => {
    const tb = $id("anon-ents"); tb.textContent = "";
    ents.forEach((e, i) => {
      const inc = el("input", {type: "checkbox", checked: e.include, ariaLabel: "Hide " + e.text});
      const lab = el("input", {value: e.label, ariaLabel: "Label for " + e.text});
      const cs = el("input", {type: "checkbox", checked: !!e.match_case, ariaLabel: "Match capitalisation for " + e.text});
      inc.addEventListener("change", () => { e.include = inc.checked; queue(); });
      lab.addEventListener("input", () => { e.label = lab.value; queue(); });
      cs.addEventListener("change", () => { e.match_case = cs.checked; queue(); });
      const n = el("td", {className: "r", textContent: String(e.count || 0)}); e._n = n;
      tb.append(el("tr", {className: e.include ? "" : "off"}, el("td", {}, inc), el("td", {}, el("strong", {textContent: e.text}), el("small", {textContent: " " + e.type.toLowerCase()})), el("td", {}, lab), el("td", {}, cs), n));
    });
  };
  const drawMisses = misses => {
    const box = $id("anon-misses"); box.textContent = "";
    const known = new Set(ents.map(e => e.text.toLowerCase()));
    const list = misses.filter(m => !known.has(m.text.toLowerCase()));
    box.hidden = !list.length; if (!list.length) return;
    box.append(el("strong", {textContent: "Might still identify someone. "}), "Capitalised words the model did not flag. Click one to hide it: ");
    list.forEach(m => box.append(el("button", {type: "button", className: "btn sm chip", textContent: `${m.text} ×${m.count}`, onclick: () => addTerm(m.text)}), " "));
  };
  const drawOut = r => {
    const out = $id("anon-out"); out.textContent = "";
    r.docs.forEach(d => out.append(el("div", {className: "anon-doc"},
      el("h3", {textContent: d.name}),
      el("div", {className: "anon-cols"},
        el("div", {}, el("small", {className: "muted", textContent: "Original (what was found)"}), drawMarked(d.original, "orig")),
        el("div", {}, el("small", {className: "muted", textContent: "Anonymised"}), drawMarked(d.anonymised, "anon"))))));
  };
  const addTerm = t => {
    t = t.trim(); if (t.length < 2 || ents.some(e => e.text.toLowerCase() === t.toLowerCase())) return;
    ents.unshift({text: t, type: "TERM", include: true, match_case: false, label: "[Hidden " + (ents.filter(e => e.type === "TERM").length + 1) + "]", count: 0});
    drawTable(); queue(0);
  };
  const refresh = async () => {
    msg("Updating…");
    try {
      last = await J("/api/anonymise/apply", "POST", body({entities: ents}));
      last.counts.forEach((c, i) => { ents[i].count = c; if (ents[i]._n) ents[i]._n.textContent = String(c); });
      drawOut(last); drawMisses(last.misses); msg("");
      $$("#anon-ents tr").forEach((tr, i) => tr.classList.toggle("off", !ents[i].include));
    } catch (err) { msg(err.message); }
  };
  const queue = (ms = 450) => { clearTimeout(timer); timer = setTimeout(refresh, ms); };
  $id("anon-add").addEventListener("submit", e => { e.preventDefault(); const i = $id("anon-add-text"); addTerm(i.value); i.value = ""; });

  go.addEventListener("click", async () => {
    go.disabled = true; stop.hidden = false; state.textContent = "Starting…"; review.hidden = true; ctl = new AbortController();
    try {
      const r = await fetch("/api/anonymise/detect", {method: "POST", headers: {"Content-Type": "application/json"}, signal: ctl.signal,
        body: JSON.stringify(body({extra_terms: $id("anon-terms").value, strictness: $id("anon-strict").value}))});
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const {value, done} = await rd.read(); if (done) break;
        buf += dec.decode(value, {stream: true}); const parts = buf.split("\n"); buf = parts.pop();
        for (const line of parts) {
          if (!line.trim()) continue; const ev = JSON.parse(line);
          if (ev.type === "progress") state.textContent = ev.total ? `Reading section ${Math.min(ev.done + 1, ev.total)} of ${ev.total}…` : "";
          else if (ev.type === "entities") {
            ents = ev.items; review.hidden = false; drawTable(); await refresh();
            state.textContent = `Found ${ents.length} identifier${ents.length === 1 ? "" : "s"}.` + (ev.unreadable ? ` ${ev.unreadable} section(s) could not be read by the model, so check those carefully.` : "");
            review.scrollIntoView({behavior: "smooth", block: "start"});
          } else if (ev.type === "error") throw new Error(ev.message);
        }
      }
    } catch (err) { state.textContent = err.name === "AbortError" ? "Stopped." : err.message; }
    finally { go.disabled = false; stop.hidden = true; }
  });
  stop.addEventListener("click", () => ctl && ctl.abort());

  const post = (kind, payload) => {              // stateless download: the browser sends back what it already holds
    const f = el("form", {method: "POST", action: "/api/anonymise/download", hidden: true},
      el("input", {name: "kind", value: kind}), el("input", {name: "payload", value: JSON.stringify(payload)}));
    document.body.append(f); f.submit(); f.remove();
  };
  $id("anon-dl-text").addEventListener("click", () => last && post("text", last.docs.map(d => ({plain: d.plain}))));
  $id("anon-dl-key").addEventListener("click", () => last && post("mapping", last.mapping));
  $id("anon-copy").addEventListener("click", () => { if (!last) return; navigator.clipboard.writeText(last.docs.map(d => d.plain).join("\n\n")); msg("Copied."); });
  $id("anon-note").addEventListener("click", async () => {
    if (!last) return;
    await J("/api/notes", "POST", {title: "Anonymised transcript", body: last.docs.map(d => d.plain).join("\n\n"), kind: "anonymise"}); msg("Saved to notes (anonymised text only).");
  });
}

/* ---- workbench ---- */
const work = $("#work");
if (work && work.dataset.kind === "anonymise") anonymise(work);
else if (work) {
  const mode = work.dataset.mode, needs = work.dataset.needs, thread = $("#thread"), input = $("#work-input");
  const run = $("#run"), stop = $("#stop"), state = $("#state"), delBtn = $("#del-conv");
  let convId = +work.dataset.conv || null, ctl = null;
  const boxes = () => $$("input[name=doc]", work);
  const recent = () => $("#recent");
  const pre = work.dataset.pre; if (pre) boxes().forEach(b => b.checked = b.value === pre);
  initAttach(work, $("#work-form"), state, run);
  const sa = $("[data-selectall]", work); if (sa) sa.addEventListener("click", () => { const all = boxes().every(b => b.checked); boxes().forEach(b => b.checked = !all); });

  const setConv = id => {
    convId = id; delBtn.hidden = !id;
    try { window.history.replaceState(null, "", id ? `/work?mode=${mode}&conv=${id}` : `/work?mode=${mode}`); } catch (e) {}
  };
  const reset = () => { setConv(null); thread.innerHTML = ""; const r = recent(); if (r) r.hidden = false; };
  $("#clear").addEventListener("click", reset);
  delBtn.addEventListener("click", async () => {
    if (!convId || !confirm("Delete this conversation? This cannot be undone.")) return;
    await J("/api/conversations/" + convId, "DELETE"); reset();
  });
  stop.addEventListener("click", () => ctl && ctl.abort());

  const renderSources = (ul, items) => {
    ul.innerHTML = items.length ? "<li><strong>Sources used</strong></li>" + items.map(s =>
      `<li id="src-${s.n}"><a class="cite" href="#src-${s.n}">S${s.n}</a> <a href="/library/${s.doc_id}">${esc(s.title || "")}</a> <small>${esc(s.label)}${s.page ? ", p. " + s.page : ""}</small></li>`).join("") : "";
  };
  const verifyBox = v => {
    if (!v || !v.checked) return null;
    const issues = [];
    if (v.unknown_tags.length) issues.push(`It cites ${v.unknown_tags.map(n => "[S" + n + "]").join(", ")}, which ${v.unknown_tags.length > 1 ? "are" : "is"} not among the sources it was given.`);
    v.unverified_quotes.forEach(q => issues.push(`This quotation was not found in the sources: “${esc(q)}”`));
    if (v.uncited) issues.push("It cites no sources. Treat it as general knowledge, not as what your library says.");
    const box = document.createElement("div");
    box.className = "verify notice" + (issues.length ? " warn" : "");
    box.innerHTML = issues.length ? "<strong>Check this answer</strong><ul>" + issues.map(i => `<li>${i}</li>`).join("") + "</ul>"
      : `Citation check passed: ${v.tags} citation${v.tags === 1 ? "" : "s"} point to sources it was given and every quotation was found. This does not prove the claims are right.`;
    return box;
  };
  const addTools = (turn, text, full) => {
    const tools = document.createElement("div"); tools.className = "tools";
    tools.innerHTML = `<button class="btn sm" data-a="save">Save to notes</button><button class="btn sm" data-a="copy">Copy</button><small class="muted">Check claims against the cited source before relying on them.</small>`;
    tools.addEventListener("click", async ev => {
      const a = ev.target.dataset.a;
      if (a === "copy") { navigator.clipboard.writeText(full); ev.target.textContent = "Copied"; }
      if (a === "save") { await J("/api/notes", "POST", {title: (text || mode).slice(0, 80), body: full, kind: mode}); ev.target.textContent = "Saved ✓"; ev.target.disabled = true; }
    });
    turn.append(tools);
  };
  const renderTurn = t => {            // a saved exchange, drawn the same way as a live one
    const turn = document.createElement("div"); turn.className = "turn";
    if (t.input) turn.innerHTML = `<div class="turn user">${esc(t.input)}</div>`;
    const ans = document.createElement("div"); ans.className = "answer"; ans.innerHTML = md(t.answer);
    const srcs = document.createElement("ul"); srcs.className = "plain srcs"; renderSources(srcs, t.sources || []);
    turn.append(ans, srcs); const vb = verifyBox(t.verify); if (vb) turn.append(vb);
    addTools(turn, t.input, t.answer); thread.prepend(turn);
  };

  if (convId) {                         // reopening a saved conversation
    fetch("/api/conversations/" + convId).then(r => r.ok ? r.json() : Promise.reject()).then(c => {
      c.turns.forEach(renderTurn);
      const last = c.turns[c.turns.length - 1];
      if (last && last.doc_ids) boxes().forEach(b => b.checked = last.doc_ids.includes(+b.value));
    }).catch(() => { setConv(null); });
  }

  $("#work-form").addEventListener("submit", async e => {
    e.preventDefault();
    const text = input.value.trim(), ids = boxes().filter(b => b.checked).map(b => +b.value);
    if (needs !== "docs" && needs !== "library" && mode !== "meeting" && !text) return;
    const r0 = recent(); if (r0) r0.hidden = true;
    const turn = document.createElement("div"); turn.className = "turn";
    if (text) turn.innerHTML = `<div class="turn user">${esc(text)}</div>`;
    const ans = document.createElement("div"); ans.className = "answer"; ans.innerHTML = "<p class='muted'>Reading your sources…</p>";
    const srcs = document.createElement("ul"); srcs.className = "plain srcs";
    turn.append(ans, srcs); thread.prepend(turn);
    run.disabled = true; stop.hidden = false; state.textContent = ""; ctl = new AbortController();
    let full = "";
    const draw = () => { ans.innerHTML = md(full) || "<p class='muted'>Thinking…</p>"; };
    try {
      const r = await fetch("/api/work", {method: "POST", headers: {"Content-Type": "application/json"}, signal: ctl.signal,
        body: JSON.stringify({mode, input: text, doc_ids: ids, conversation_id: convId})});
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const {value, done} = await rd.read(); if (done) break;
        buf += dec.decode(value, {stream: true}); const parts = buf.split("\n"); buf = parts.pop();
        for (const line of parts) {
          if (!line.trim()) continue; const ev = JSON.parse(line);
          if (ev.type === "sources") { state.textContent = ev.mode ? `Search: ${ev.mode}` : ""; renderSources(srcs, ev.items); }
          else if (ev.type === "conversation") { setConv(ev.id); }
          else if (ev.type === "token") { full += ev.t; draw(); }
          else if (ev.type === "verify") { const vb = verifyBox(ev); if (vb) turn.append(vb); }
          else if (ev.type === "error") { throw new Error(ev.message); }
        }
      }
      draw(); addTools(turn, text, full);
      if (needs === "library" || mode === "rq" || mode === "chat") input.value = "";
    } catch (err) {
      if (err.name === "AbortError") { draw(); } else { ans.innerHTML = `<p class="notice warn">${esc(err.message)}</p>`; }
    } finally { run.disabled = false; stop.hidden = true; }
  });
  input.addEventListener("keydown", e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#work-form").requestSubmit(); });
}

/* ---- matrix ---- */
const mx = $(".matrix");
if (mx) {
  const fields = $$("th", mx).slice(1, -1).length, st = $("#matrix-state");
  const fill = async tr => {
    const cells = $$(".cell", tr); cells.forEach(c => c.classList.add("busy")); const b = $(".fill", tr); b.disabled = true;
    try { const row = await J("/api/matrix/" + tr.dataset.doc, "POST"); cells.forEach(c => c.textContent = row[c.dataset.k] || ""); b.textContent = "Redo"; }
    catch (e) { st.textContent = "Error: " + e.message; throw e; }
    finally { cells.forEach(c => c.classList.remove("busy")); b.disabled = false; }
  };
  mx.addEventListener("click", e => { const b = e.target.closest(".fill"); if (b) fill(b.closest("tr")).catch(() => {}); });
  mx.addEventListener("focusout", e => { const c = e.target.closest(".cell"); if (c) J("/api/matrix/" + c.closest("tr").dataset.doc, "PATCH", {[c.dataset.k]: c.textContent.trim()}); });
  $("#fill-all").addEventListener("click", async () => {
    const todo = $$("tbody tr", mx).filter(tr => $$(".cell", tr).every(c => !c.textContent.trim()));
    for (let i = 0; i < todo.length; i++) { st.textContent = `Reading source ${i + 1} of ${todo.length}…`; try { await fill(todo[i]); } catch (e) { return; } }
    st.textContent = todo.length ? "Done. Please check every cell against the paper." : "Nothing to fill.";
  });
}

/* ---- notes ---- */
const nn = $("#note-new");
if (nn) nn.addEventListener("submit", async e => { e.preventDefault(); await J("/api/notes", "POST", {title: nn.title.value, body: nn.body.value}); location.reload(); });
$$(".note").forEach(n => {
  const st = $(".st", n);
  $(".save", n).addEventListener("click", async () => { await J("/api/notes/" + n.dataset.id, "PATCH", {title: $(".nt", n).value, body: $(".nb", n).value}); st.textContent = "Saved"; });
  $(".del", n).addEventListener("click", async () => { if (confirm("Delete this note?")) { await J("/api/notes/" + n.dataset.id, "DELETE"); n.remove(); } });
});

/* ---- plan ---- */
const ms = $("#ms");
if (ms) {
  ms.addEventListener("change", e => { const r = e.target.closest(".msrow"); if (r) J("/api/milestones/" + r.dataset.id, "PATCH", {title: $(".mt", r).value, due: $(".md", r).value, status: $(".mst", r).value}); });
  ms.addEventListener("click", async e => { const b = e.target.closest(".del"); if (b) { const r = b.closest(".msrow"); await J("/api/milestones/" + r.dataset.id, "DELETE"); r.remove(); } });
  $("#ms-new").addEventListener("submit", async e => { e.preventDefault(); await J("/api/milestones", "POST", {title: e.target.title.value}); location.reload(); });
}
})();
