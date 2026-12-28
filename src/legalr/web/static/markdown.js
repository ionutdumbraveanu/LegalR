/**
 * Lightweight Markdown-to-HTML renderer with native Sanitizer API (setHTML)
 * and a strict DOM allowlist fallback for older browsers.
 */

const ALLOWED_ELEMENTS = [
  "p", "br", "hr",
  "h1", "h2", "h3", "h4", "h5", "h6",
  "strong", "b", "em", "i", "code", "pre", "span",
  "ul", "ol", "li", "blockquote",
  "table", "thead", "tbody", "tr", "th", "td",
  "div", "a",
];

const ALLOWED_ATTRIBUTES = ["class", "href", "target", "rel"];

function escapeHtml(str) {
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function isSafeUrl(url) {
  try {
    const parsed = new URL(url, window.location.origin);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function stripTrailingUrlPunctuation(rawUrl) {
  let url = rawUrl;
  let trailing = "";
  while (url.length > 0) {
    const last = url[url.length - 1];
    if (/[.,;:!?]/.test(last)) {
      trailing = last + trailing;
      url = url.slice(0, -1);
    } else if (last === ")" || last === "]") {
      const openChar = last === ")" ? "(" : "[";
      const opens = (url.match(new RegExp(`\\${openChar}`, "g")) || []).length;
      const closes = (url.match(new RegExp(`\\${last}`, "g")) || []).length;
      if (closes > opens) {
        trailing = last + trailing;
        url = url.slice(0, -1);
      } else {
        break;
      }
    } else {
      break;
    }
  }
  return { url, trailing };
}

function renderInline(raw) {
  let out = escapeHtml(raw);
  const slots = [];
  const stash = (html) => {
    const idx = slots.length;
    slots.push(html);
    return `\u0000SLOT${idx}\u0000`;
  };

  // 1. Inline code first so contents are never formatted
  out = out.replace(/`([^`]+)`/g, (_, code) => stash(`<code>${code}</code>`));

  // 2. Markdown links [text](url) — stashed so bare URLs & emphasis never corrupt hrefs
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    if (!isSafeUrl(url)) return label;
    const formattedLabel = label
      .replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");
    return stash(
      `<a href="${url}" target="_blank" rel="noopener noreferrer">${formattedLabel}</a>`
    );
  });

  // 3. Bare http(s) URLs — strip trailing sentence punctuation & stash
  out = out.replace(/(^|[\s(])(https?:\/\/[^\s<]+)/g, (_, prefix, rawUrl) => {
    const { url, trailing } = stripTrailingUrlPunctuation(rawUrl);
    if (!url || !isSafeUrl(url)) return `${prefix}${rawUrl}`;
    return `${prefix}${stash(
      `<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`
    )}${trailing}`;
  });

  // 4. Bold-italic, bold, italic
  out = out.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");

  // 5. Restore stashed inline code and links
  out = out.replace(/\u0000SLOT(\d+)\u0000/g, (_, idx) => slots[Number(idx)] ?? "");
  return out;
}

function renderCodeBlock(codeLines, lang) {
  const isDiff = lang.toLowerCase() === "diff";
  if (isDiff) {
    const highlighted = codeLines
      .map((line) => {
        const safe = escapeHtml(line);
        if (line.startsWith("+") && !line.startsWith("+++")) {
          return `<span class="diff-add">${safe}</span>`;
        }
        if (line.startsWith("-") && !line.startsWith("---")) {
          return `<span class="diff-del">${safe}</span>`;
        }
        return safe;
      })
      .join("\n");
    return `<pre><code>${highlighted}</code></pre>`;
  }
  return `<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`;
}

function isTableStart(lines, idx) {
  return (
    idx + 1 < lines.length &&
    lines[idx].includes("|") &&
    /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[idx + 1])
  );
}

function splitTableRow(row) {
  const trimmed = row.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "");
  const cells = [];
  let current = "";
  for (let i = 0; i < trimmed.length; i += 1) {
    if (trimmed[i] === "\\" && trimmed[i + 1] === "|") {
      current += "|";
      i += 1;
    } else if (trimmed[i] === "|") {
      cells.push(current.trim());
      current = "";
    } else {
      current += trimmed[i];
    }
  }
  cells.push(current.trim());
  return cells;
}

export function markdownToHtml(markdown) {
  const lines = String(markdown ?? "").replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Fenced code block (supports hyphenated/special language names)
    const fence = line.match(/^\s*```([^\s`]*)/);
    if (fence) {
      const lang = fence[1] || "";
      const codeLines = [];
      i += 1;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1; // skip closing fence if present
      blocks.push(renderCodeBlock(codeLines, lang));
      continue;
    }

    // Horizontal rule
    if (/^\s*---+\s*$/.test(line)) {
      blocks.push("<hr>");
      i += 1;
      continue;
    }

    // Heading (h1 - h6)
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const level = heading[1].length;
      blocks.push(`<h${level}>${renderInline(heading[2].trim())}</h${level}>`);
      i += 1;
      continue;
    }

    // Blockquote
    if (line.trimStart().startsWith(">")) {
      const quoteLines = [];
      while (i < lines.length && lines[i].trimStart().startsWith(">")) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      blocks.push(`<blockquote>${markdownToHtml(quoteLines.join("\n"))}</blockquote>`);
      continue;
    }

    // Markdown table
    if (isTableStart(lines, i)) {
      const headers = splitTableRow(line);
      i += 2; // skip header & separator
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const parsed = splitTableRow(lines[i]);
        while (parsed.length < headers.length) parsed.push("");
        rows.push(parsed.slice(0, headers.length));
        i += 1;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${rows
        .map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join("")}</tr>`)
        .join("")}</tbody>`;
      blocks.push(`<div class="table-scroll"><table>${thead}${tbody}</table></div>`);
      continue;
    }

    // Unordered list
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*]\s+/, ""))}</li>`);
        i += 1;
      }
      blocks.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`);
        i += 1;
      }
      blocks.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Paragraph
    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^\s*```/.test(lines[i]) &&
      !/^\s*---+\s*$/.test(lines[i]) &&
      !/^#{1,6}\s+/.test(lines[i]) &&
      !lines[i].trimStart().startsWith(">") &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !isTableStart(lines, i)
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push(`<p>${renderInline(paraLines.join(" "))}</p>`);
  }

  return blocks.join("\n");
}

function sanitizeNodeTree(root) {
  const allowedTags = new Set(ALLOWED_ELEMENTS);
  const allowedAttrs = new Set(ALLOWED_ATTRIBUTES);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  const toRemove = [];

  let node = walker.nextNode();
  while (node) {
    const tag = node.tagName.toLowerCase();
    if (!allowedTags.has(tag)) {
      toRemove.push(node);
    } else {
      for (const attr of Array.from(node.attributes)) {
        const name = attr.name.toLowerCase();
        if (!allowedAttrs.has(name)) {
          node.removeAttribute(attr.name);
        } else if (name === "href" && !isSafeUrl(attr.value)) {
          node.removeAttribute(attr.name);
        }
      }
    }
    node = walker.nextNode();
  }

  for (const bad of toRemove) {
    bad.remove();
  }
}

function enhanceCodeBlocks(root) {
  for (const pre of Array.from(root.querySelectorAll("pre"))) {
    const wrapper = document.createElement("div");
    wrapper.className = "code-block-wrap";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "code-copy-btn";
    copyBtn.textContent = "Copy";
    copyBtn.setAttribute("aria-label", "Copy code block");
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(pre.textContent || "");
        copyBtn.textContent = "Copied";
        setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1600);
      } catch {
        copyBtn.textContent = "Failed";
      }
    });

    pre.replaceWith(wrapper);
    wrapper.append(copyBtn, pre);
  }
}

/**
 * Safely render Markdown into `element` using native Element.prototype.setHTML()
 * when available, falling back to strict DOMParser sanitization.
 */
export function renderSafeMarkdown(element, markdown) {
  const html = markdownToHtml(markdown);
  let usedNative = false;
  if ("setHTML" in Element.prototype) {
    try {
      element.setHTML(html, {
        sanitizer: {
          elements: ALLOWED_ELEMENTS,
          attributes: ALLOWED_ATTRIBUTES,
        },
      });
      usedNative = true;
    } catch {
      usedNative = false;
    }
  }
  if (!usedNative) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    sanitizeNodeTree(doc.body);
    element.replaceChildren(...doc.body.childNodes);
  }
  enhanceCodeBlocks(element);
}
