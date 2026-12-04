/**
 * Minimal markdown subset for assistant replies: paragraphs, line breaks, bullet and numbered
 * lists, and **bold**. Produces plain data (rendered as React text nodes), never HTML, so model
 * output cannot inject markup. Unclosed `**` while streaming is shown as-is.
 */
export interface Span {
  text: string;
  bold: boolean;
}
export type Block =
  | { kind: "p"; lines: Span[][] }
  | { kind: "ul" | "ol"; items: Span[][] };

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;

export function inline(text: string): Span[] {
  const out: Span[] = [];
  const re = /\*\*(.+?)\*\*/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) out.push({ text: text.slice(last, m.index), bold: false });
    out.push({ text: m[1], bold: true });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), bold: false });
  return out;
}

export function parseRichText(text: string): Block[] {
  const blocks: Block[] = [];
  const push = (kind: Block["kind"], content: Span[]) => {
    const prev = blocks[blocks.length - 1];
    if (prev && prev.kind === kind) {
      if (kind === "p") (prev as { lines: Span[][] }).lines.push(content);
      else (prev as { items: Span[][] }).items.push(content);
      return;
    }
    blocks.push(kind === "p" ? { kind, lines: [content] } : { kind, items: [content] });
  };
  let gap = false;
  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    if (!raw.trim()) {
      gap = true;
      continue;
    }
    const b = BULLET.exec(raw);
    const n = b ? null : NUMBERED.exec(raw);
    const kind: Block["kind"] = b ? "ul" : n ? "ol" : "p";
    if (gap && kind === "p" && blocks[blocks.length - 1]?.kind === "p") blocks.push({ kind: "p", lines: [] });
    gap = false;
    push(kind, inline(b ? b[1] : n ? n[1] : raw));
  }
  return blocks.filter((bl) => (bl.kind === "p" ? bl.lines.length : bl.items.length) > 0);
}
