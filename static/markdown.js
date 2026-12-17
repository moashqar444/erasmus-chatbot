/* Tiny, safe Markdown renderer: escapes HTML first, then applies a small subset. */
"use strict";

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function renderInline(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
}

function renderMarkdown(source) {
  const lines = source.replace(/\r/g, "").split("\n");
  const out = [];
  let list = null; // "ul" | "ol" | null
  let paragraph = [];
  let table = []; // rows of cells

  const flushTable = () => {
    if (!table.length) return;
    const [head, ...body] = table;
    const cells = (row, tag) => row.map((c) => `<${tag}>${renderInline(c)}</${tag}>`).join("");
    out.push(
      `<div class="table-wrap"><table><thead><tr>${cells(head, "th")}</tr></thead>` +
        `<tbody>${body.map((row) => `<tr>${cells(row, "td")}</tr>`).join("")}</tbody></table></div>`,
    );
    table = [];
  };

  const flushParagraph = () => {
    if (paragraph.length) out.push(`<p>${paragraph.map(renderInline).join("<br>")}</p>`);
    paragraph = [];
  };
  const closeList = () => {
    if (list) out.push(`</${list}>`);
    list = null;
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);

    if (/^\s*\|.*\|\s*$/.test(line)) {
      flushParagraph(); closeList();
      if (!/^\s*\|[\s:|-]+\|\s*$/.test(line)) table.push(line.trim().slice(1, -1).split("|").map((c) => c.trim()));
      continue;
    }
    flushTable();
    const quote = line.match(/^\s*>\s?(.*)$/);
    if (quote) {
      flushParagraph(); closeList();
      out.push(`<blockquote>${renderInline(quote[1])}</blockquote>`);
      continue;
    }
    if (!line.trim()) { flushParagraph(); closeList(); continue; }
    if (/^\s*(---|\*\*\*)\s*$/.test(line)) { flushParagraph(); closeList(); out.push("<hr>"); continue; }
    if (heading) {
      flushParagraph(); closeList();
      out.push(`<h4>${renderInline(heading[2])}</h4>`);
    } else if (bullet || numbered) {
      flushParagraph();
      const type = bullet ? "ul" : "ol";
      if (list !== type) { closeList(); out.push(`<${type}>`); list = type; }
      out.push(`<li>${renderInline((bullet || numbered)[1])}</li>`);
    } else {
      closeList();
      paragraph.push(line);
    }
  }
  flushParagraph();
  closeList();
  flushTable();
  return out.join("");
}
