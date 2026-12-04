import { Fragment } from "react";
import { parseRichText, type Span } from "@/lib/richtext";

function Spans({ spans }: { spans: Span[] }) {
  return (
    <>
      {spans.map((s, i) => (s.bold ? <strong key={i} className="font-semibold">{s.text}</strong> : <Fragment key={i}>{s.text}</Fragment>))}
    </>
  );
}

/** Assistant text with a safe markdown subset (see lib/richtext.ts). */
export function RichText({ text }: { text: string }) {
  return (
    <div className="space-y-2">
      {parseRichText(text).map((b, i) => {
        if (b.kind === "p") {
          return (
            <p key={i}>
              {b.lines.map((l, j) => (
                <Fragment key={j}>
                  {j > 0 && <br />}
                  <Spans spans={l} />
                </Fragment>
              ))}
            </p>
          );
        }
        const List = b.kind === "ul" ? "ul" : "ol";
        return (
          <List key={i} className={`space-y-0.5 pl-5 ${b.kind === "ul" ? "list-disc" : "list-decimal"}`}>
            {b.items.map((it, j) => (
              <li key={j}>
                <Spans spans={it} />
              </li>
            ))}
          </List>
        );
      })}
    </div>
  );
}
