// Live-page UI outline. Evaluate this whole file as one expression in the page
// (preview_evaluate, Playwright page.evaluate, DevTools console, CDP
// Runtime.evaluate); it returns a compact text outline of what is visible and
// operable. Edit the options object on the last line to narrow the result:
//   root: CSS selector to start from        interactive: true drops plain text
//   maxText: clip labels/text (chars)       maxLines: stop after N lines
//   viewport: true keeps only elements intersecting the current viewport
((opts) => {
  const o = Object.assign({ root: "body", maxText: 80, maxLines: 300, interactive: false, viewport: false }, opts);
  const rootEl = document.querySelector(o.root);
  if (!rootEl) return `no element matches ${o.root}`;
  const lines = [];
  let dropped = 0;
  const add = (d, s) => (lines.length < o.maxLines ? lines.push("  ".repeat(d) + s) : dropped++);
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const clip = (s) => (s.length > o.maxText ? s.slice(0, o.maxText - 1) + "…" : s);
  const q = (s) => (s ? `"${clip(clean(s)).replace(/"/g, "'")}"` : "");
  const nm = (s) => (clean(s) ? " " + q(s) : "");  // optional name with its leading space
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "SVG", "CANVAS", "HEAD"]);
  const LAND = new Set(["HEADER", "NAV", "MAIN", "ASIDE", "FOOTER", "FORM", "DIALOG", "SECTION", "ARTICLE", "FIELDSET", "DETAILS"]);
  const LAND_ROLES = new Set(["dialog", "alertdialog", "navigation", "main", "banner", "contentinfo", "form", "search",
    "tablist", "menu", "menubar", "listbox", "tree", "grid", "alert", "status", "region"]);
  const CTRL_ROLES = new Set(["button", "link", "checkbox", "radio", "switch", "tab", "menuitem", "menuitemcheckbox",
    "menuitemradio", "option", "combobox", "textbox", "searchbox", "slider", "spinbutton", "treeitem"]);
  const vw = innerWidth, vh = innerHeight;

  const visible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || cs.opacity === "0") return false;
    if (el.getAttribute("aria-hidden") === "true") return false;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0 && cs.display !== "contents") return false;
    if (o.viewport && (r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw)) return false;
    return true;
  };
  const id = (el) => {
    let s = el.id ? "#" + el.id : "";
    if (el.getAttribute("name")) s += ` name=${el.getAttribute("name")}`;
    if (el.dataset && el.dataset.testid) s += ` testid=${el.dataset.testid}`;
    return s;
  };
  const state = (el) => {
    const f = [];
    for (const k of ["disabled", "checked", "required", "readOnly", "multiple"]) if (el[k] === true) f.push(k);
    for (const k of ["expanded", "selected", "checked", "pressed", "current", "invalid"]) {
      const v = el.getAttribute("aria-" + k);
      if (v !== null) f.push(`${k}=${v}`);
    }
    if (document.activeElement === el) f.push("focused");
    return f.length ? ` [${f.join(", ")}]` : "";
  };
  const FORM = new Set(["INPUT", "SELECT", "TEXTAREA"]);
  // text of a <label> without the text of the control it wraps (a wrapped <select> would add its options)
  const labelText = (lab) => clean([...lab.childNodes].map((c) =>
    c.nodeType === 3 ? c.textContent : c.nodeType === 1 && !FORM.has(c.tagName) ? c.innerText : "").join(" "));
  const label = (el) => {
    const byId = el.getAttribute("aria-labelledby");
    const ref = byId && byId.split(/\s+/).map((i) => document.getElementById(i)?.innerText || "").join(" ");
    const lab = el.labels && el.labels[0] ? labelText(el.labels[0]) : "";
    const inner = FORM.has(el.tagName) ? "" : el.innerText;
    return clean(el.getAttribute("aria-label") || ref || lab || inner || el.title || el.alt || "");
  };
  const INTERACTIVE = "a,button,input,select,textarea,summary,label,img,iframe,[role],[onclick],[tabindex],[contenteditable],h1,h2,h3,h4,h5,h6";
  // inline element with nothing operable inside: its text joins the surrounding sentence
  const plainInline = (el) => getComputedStyle(el).display.startsWith("inline") && !el.matches(INTERACTIVE) &&
    !el.querySelector(INTERACTIVE) && getComputedStyle(el).cursor !== "pointer";
  const pos = (el) => {
    const r = el.getBoundingClientRect();
    return ` @(${Math.round(r.left + r.width / 2)},${Math.round(r.top + r.height / 2)})`;
  };

  const walk = (el, d) => {
    let buf = [];
    const flush = () => {
      const t = clean(buf.join(" "));
      buf = [];
      if (!o.interactive && t.length > 1) add(d, "· " + clip(t));
    };
    for (const c of el.childNodes) {
      if (c.nodeType === 3) buf.push(c.textContent);
      else if (c.nodeType === 1 && !SKIP.has(c.tagName.toUpperCase()) && visible(c)) {
        if (plainInline(c)) buf.push(c.innerText);
        else { flush(); node(c, d); }
      }
    }
    flush();
    if (el.shadowRoot) walk(el.shadowRoot, d);
  };
  const controlsOnly = (el, d) => { const keep = o.interactive; o.interactive = true; walk(el, d); o.interactive = keep; };

  const node = (el, d) => {
    const tag = el.tagName.toUpperCase(), role = el.getAttribute("role") || "";
    if (/^H[1-6]$/.test(tag) || role === "heading") return add(d, `${tag.toLowerCase()}${id(el)} ${q(el.innerText)}`);
    if (tag === "A" || role === "link") {
      const href = el.getAttribute("href");
      const h = href && !href.startsWith("javascript:") ? ` -> ${href.slice(0, 60)}` : "";
      return add(d, `link${id(el)}${nm(label(el))}${h}${state(el)}${pos(el)}`);
    }
    if (tag === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      if (t === "hidden") return;
      const v = ["checkbox", "radio", "password", "file"].includes(t) || !el.value ? "" : ` value=${q(el.value)}`;
      const ph = el.placeholder ? ` placeholder=${q(el.placeholder)}` : "";
      return add(d, `input[${t}]${id(el)}${nm(label(el))}${ph}${v}${state(el)}${pos(el)}`);
    }
    if (tag === "TEXTAREA") return add(d, `textarea${id(el)}${nm(label(el))}${el.placeholder ? ` placeholder=${q(el.placeholder)}` : ""} value=${q(el.value)}${state(el)}${pos(el)}`);
    if (tag === "SELECT") {
      const opts = [...el.options], shown = opts.slice(0, 6).map((x) => clip(clean(x.text)).slice(0, 20)).join(", ");
      const cur = el.selectedOptions[0];
      return add(d, `select${id(el)}${nm(label(el))} = ${q(cur ? cur.text : "")} (${opts.length} options: ${shown}${opts.length > 6 ? ", …" : ""})${state(el)}${pos(el)}`);
    }
    if (tag === "BUTTON" || tag === "SUMMARY" || CTRL_ROLES.has(role) || el.isContentEditable && el.contentEditable === "true") {
      const kind = tag === "BUTTON" ? "button" : tag === "SUMMARY" ? "summary" : role || "editable";
      return add(d, `${kind}${id(el)}${nm(label(el))}${state(el)}${pos(el)}`);
    }
    if (tag === "LABEL") {  // controls print their own label text
      if (el.querySelector("input,select,textarea")) return controlsOnly(el, d);
      return el.control || o.interactive ? undefined : add(d, `label ${q(el.innerText)}`);
    }
    if ((tag === "UL" || tag === "OL") && !o.interactive && !el.querySelector(INTERACTIVE)) {
      const items = [...el.children].filter((x) => x.tagName === "LI" && visible(x));
      if (items.length) return add(d, `list(${items.length}): ${items.slice(0, 8).map((x) => clean(x.innerText).slice(0, 40)).join(" | ")}${items.length > 8 ? ` | …(+${items.length - 8})` : ""}`);
    }
    if (tag === "IMG") return o.interactive || !el.alt ? undefined : add(d, `img ${q(el.alt)}`);
    if (tag === "IFRAME" || tag === "VIDEO" || tag === "AUDIO") return add(d, `${tag.toLowerCase()}${id(el)} ${q(el.title || el.src)}`);
    if (tag === "TABLE" && !o.interactive) {
      const rows = [...el.rows];
      add(d, `table${id(el)} rows=${rows.length}${el.caption ? " " + q(el.caption.innerText) : ""}`);
      rows.slice(0, 3).forEach((r) => add(d + 1, "| " + [...r.cells].map((c) => clean(c.innerText).slice(0, 30)).join(" | ")));
      if (rows.length > 3) add(d + 1, `… ${rows.length - 3} more rows`);
      const ctrls = el.querySelectorAll("a,button,input,select,textarea,[role=button],[role=link]");
      if (ctrls.length) add(d + 1, `(${ctrls.length} controls inside; narrow root to this table to list them)`);
      return;
    }
    if (LAND.has(tag) || LAND_ROLES.has(role)) {
      const name = el.getAttribute("aria-label") || el.title || "";
      add(d, `${role || tag.toLowerCase()}${id(el)}${name ? " " + q(name) : ""}${el.open ? " [open]" : ""}`);
      return walk(el, d + 1);
    }
    if (el.onclick || el.getAttribute("onclick") || el.getAttribute("tabindex") === "0" ||
        (getComputedStyle(el).cursor === "pointer" && !(el.parentElement && getComputedStyle(el.parentElement).cursor === "pointer")))
      return add(d, `clickable<${tag.toLowerCase()}>${id(el)}${nm(label(el))}${pos(el)}`);
    walk(el, d);
  };

  walk(rootEl, 0);
  const body = lines.join("\n");
  const head = `# ${location.href} title=${q(document.title)} viewport=${vw}x${vh} scrollY=${Math.round(scrollY)}/${document.documentElement.scrollHeight}`;
  return `${head}\n${body}${dropped ? `\n… ${dropped} more lines dropped (narrow root or raise maxLines)` : ""}`;
})({ root: "body" });
