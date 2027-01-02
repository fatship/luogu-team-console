/* 轻量安全的 Markdown 渲染器：先整体转义 HTML，再解析常用语法。
 * 仅允许 http(s) 与站内相对路径链接，不执行脚本，不依赖外部 CDN。 */
(function (global) {
  "use strict";

  function escHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(u) {
    const t = String(u || "").trim();
    if (/^https?:\/\/[^\s<>"]+$/i.test(t)) return t;
    if (/^\/[^\s<>"]*$/.test(t)) return t;
    return null;
  }

  function renderInline(text) {
    const codes = [];
    let s = String(text || "");
    s = s.replace(/`([^`\n]+)`/g, (_, c) => {
      codes.push('<code class="md-inline-code">' + c + "</code>");
      return "\u0000I" + (codes.length - 1) + "\u0000";
    });
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
      const safe = safeUrl(url);
      if (!safe) return label;
      return '<a href="' + escHtml(safe) + '" target="_blank" rel="noopener noreferrer">' + label + "</a>";
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    s = s.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
    s = s.replace(/\u0000I(\d+)\u0000/g, (_, i) => codes[Number(i)] || "");
    return s;
  }

  function renderMarkdown(src) {
    const raw = String(src == null ? "" : src)
      .replace(/\u0000/g, "")
      .replace(/\r\n?/g, "\n");
    if (!raw.trim()) return "";
    const escaped = escHtml(raw);
    const fences = [];
    const s = escaped.replace(/```([a-zA-Z0-9_+#.-]*)\n([\s\S]*?)```/g, (_, lang, body) => {
      fences.push(
        '<pre class="md-code" data-lang="' + escHtml(lang || "text") + '"><code>' +
        body.replace(/\n$/, "") + "</code></pre>"
      );
      return "\n\u0000F" + (fences.length - 1) + "\u0000\n";
    });

    const lines = s.split("\n");
    const out = [];
    let i = 0;
    const blockStart = /^(?:\u0000F\d+\u0000|#{1,6}\s+|&gt;\s?|\s*[-*+]\s+|\s*\d+\.\s+|\s*(?:---|\*\*\*|___)\s*$)/;

    while (i < lines.length) {
      const line = lines[i];
      const fenceMatch = line.match(/^\u0000F(\d+)\u0000$/);
      if (fenceMatch) { out.push(fences[Number(fenceMatch[1])] || ""); i++; continue; }
      if (!line.trim()) { i++; continue; }

      let m = line.match(/^(#{1,6})\s+(.+)$/);
      if (m) {
        const lvl = m[1].length;
        out.push("<h" + lvl + ' class="md-h">' + renderInline(m[2]) + "</h" + lvl + ">");
        i++; continue;
      }
      if (/^\s*(?:---|\*\*\*|___)\s*$/.test(line)) {
        out.push('<hr class="md-hr">');
        i++; continue;
      }
      if (/^&gt;\s?/.test(line)) {
        const buf = [];
        while (i < lines.length && /^&gt;\s?/.test(lines[i])) {
          buf.push(lines[i].replace(/^&gt;\s?/, ""));
          i++;
        }
        out.push('<blockquote class="md-quote">' + renderInline(buf.join("<br>")) + "</blockquote>");
        continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push("<li>" + renderInline(lines[i].replace(/^\s*[-*+]\s+/, "")) + "</li>");
          i++;
        }
        out.push('<ul class="md-list">' + items.join("") + "</ul>");
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push("<li>" + renderInline(lines[i].replace(/^\s*\d+\.\s+/, "")) + "</li>");
          i++;
        }
        out.push('<ol class="md-list">' + items.join("") + "</ol>");
        continue;
      }
      const buf = [line];
      i++;
      while (i < lines.length && lines[i].trim() && !blockStart.test(lines[i])) {
        buf.push(lines[i]);
        i++;
      }
      out.push("<p>" + buf.map(renderInline).join("<br>") + "</p>");
    }
    return out.join("");
  }

  function plainPreview(src, maxLen) {
    const s = String(src == null ? "" : src)
      .replace(/```[\s\S]*?```/g, " [代码] ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      .replace(/^#{1,6}\s+/gm, "")
      .replace(/\*\*|~~|\*/g, "")
      .replace(/\s+/g, " ")
      .trim();
    const n = maxLen || 120;
    return s.length > n ? s.slice(0, n) + "…" : s;
  }

  global.renderMarkdown = renderMarkdown;
  global.plainPreview = plainPreview;
  global.escHtml = escHtml;
})(window);
