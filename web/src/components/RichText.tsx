import React from "react";
import type { HighlightTarget } from "../types";
import { type BoardLookup, sameTarget } from "../utils/boardRefs";

interface RichTextProps {
  text: string;
  lookup: BoardLookup;
  onHoverRef?: (target: HighlightTarget | null) => void;
  onPinRef?: (target: HighlightTarget) => void;
  pinnedTarget?: HighlightTarget | null;
  inlineOnly?: boolean;
}

const BOARD_REF_RE = /\b(?:(Vertex)\s+#?|V)(\d{1,2})\b|\b(?:(Edge)\s+#?|E)(\d{1,2})\b|\b(?:(Hex)\s+#?|H)(\d{1,2})\b/g;

function renderBoardRefChip(
  rawText: string,
  target: HighlightTarget,
  lookup: BoardLookup,
  key: string,
  onHoverRef?: (target: HighlightTarget | null) => void,
  onPinRef?: (target: HighlightTarget) => void,
  pinnedTarget?: HighlightTarget | null
): React.ReactNode {
  const isPinned = sameTarget(pinnedTarget, target);
  const kindClass = target.kind;
  return (
    <button
      key={key}
      type="button"
      className={`board-ref-chip ${kindClass} ${isPinned ? "pinned" : ""}`}
      title={`${lookup.refSummary(target)} — hover to highlight, click to pin`}
      onMouseEnter={() => onHoverRef?.(target)}
      onMouseLeave={() => onHoverRef?.(null)}
      onFocus={() => onHoverRef?.(target)}
      onBlur={() => onHoverRef?.(null)}
      onClick={(e) => {
        e.stopPropagation();
        onPinRef?.(target);
      }}
    >
      <span className={`board-ref-dot ${kindClass}`} aria-hidden="true" />
      <span>{rawText}</span>
    </button>
  );
}

function renderPlainWithRefs(
  text: string,
  lookup: BoardLookup,
  keyPrefix: string,
  onHoverRef?: (target: HighlightTarget | null) => void,
  onPinRef?: (target: HighlightTarget) => void,
  pinnedTarget?: HighlightTarget | null
): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  BOARD_REF_RE.lastIndex = 0;
  while ((match = BOARD_REF_RE.exec(text)) !== null) {
    const start = match.index;
    if (start > lastIndex) {
      nodes.push(text.slice(lastIndex, start));
    }
    let target: HighlightTarget | null = null;
    if (match[2] !== undefined) {
      target = lookup.resolveRef("vertex", Number(match[2]));
    } else if (match[4] !== undefined) {
      target = lookup.resolveRef("edge", Number(match[4]));
    } else if (match[6] !== undefined) {
      target = lookup.resolveRef("hex", Number(match[6]));
    }

    if (target) {
      nodes.push(
        renderBoardRefChip(
          match[0],
          target,
          lookup,
          `${keyPrefix}-ref-${start}`,
          onHoverRef,
          onPinRef,
          pinnedTarget
        )
      );
    } else {
      nodes.push(match[0]);
    }
    lastIndex = BOARD_REF_RE.lastIndex;
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

function renderInline(
  text: string,
  lookup: BoardLookup,
  keyPrefix: string,
  onHoverRef?: (target: HighlightTarget | null) => void,
  onPinRef?: (target: HighlightTarget) => void,
  pinnedTarget?: HighlightTarget | null
): React.ReactNode[] {
  const tokenRe = /(`[^`]+`|\*\*\*[^*]+\*\*\*|\*\*[^*]+\*\*|\*[^*\n]+\*)/g;
  const out: React.ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  let idx = 0;

  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) {
      out.push(
        ...renderPlainWithRefs(
          text.slice(last, m.index),
          lookup,
          `${keyPrefix}-p${idx++}`,
          onHoverRef,
          onPinRef,
          pinnedTarget
        )
      );
    }
    const tok = m[0];
    if (tok.startsWith("`") && tok.endsWith("`")) {
      const inner = tok.slice(1, -1).trim();
      const exactRef = inner.match(/^(?:V(\d{1,2})|E(\d{1,2})|H(\d{1,2}))$/i);
      let refTarget: HighlightTarget | null = null;
      if (exactRef) {
        if (exactRef[1]) refTarget = lookup.resolveRef("vertex", Number(exactRef[1]));
        else if (exactRef[2]) refTarget = lookup.resolveRef("edge", Number(exactRef[2]));
        else if (exactRef[3]) refTarget = lookup.resolveRef("hex", Number(exactRef[3]));
      }
      if (refTarget) {
        out.push(
          renderBoardRefChip(
            inner.toUpperCase(),
            refTarget,
            lookup,
            `${keyPrefix}-cr${idx++}`,
            onHoverRef,
            onPinRef,
            pinnedTarget
          )
        );
      } else {
        out.push(
          <code key={`${keyPrefix}-c${idx++}`} className="md-code">
            {tok.slice(1, -1)}
          </code>
        );
      }
    } else if (tok.startsWith("***") && tok.endsWith("***")) {
      out.push(
        <strong key={`${keyPrefix}-bi${idx++}`}>
          <em>
            {renderPlainWithRefs(
              tok.slice(3, -3),
              lookup,
              `${keyPrefix}-bi-in${idx}`,
              onHoverRef,
              onPinRef,
              pinnedTarget
            )}
          </em>
        </strong>
      );
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      out.push(
        <strong key={`${keyPrefix}-b${idx++}`}>
          {renderPlainWithRefs(
            tok.slice(2, -2),
            lookup,
            `${keyPrefix}-b-in${idx}`,
            onHoverRef,
            onPinRef,
            pinnedTarget
          )}
        </strong>
      );
    } else if (tok.startsWith("*") && tok.endsWith("*")) {
      out.push(
        <em key={`${keyPrefix}-i${idx++}`}>
          {renderPlainWithRefs(
            tok.slice(1, -1),
            lookup,
            `${keyPrefix}-i-in${idx}`,
            onHoverRef,
            onPinRef,
            pinnedTarget
          )}
        </em>
      );
    }
    last = tokenRe.lastIndex;
  }

  if (last < text.length) {
    out.push(
      ...renderPlainWithRefs(
        text.slice(last),
        lookup,
        `${keyPrefix}-tail`,
        onHoverRef,
        onPinRef,
        pinnedTarget
      )
    );
  }
  return out;
}

const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const HR_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;

function splitTableRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

const RichTextImpl: React.FC<RichTextProps> = ({
  text,
  lookup,
  onHoverRef,
  onPinRef,
  pinnedTarget,
  inlineOnly = false,
}) => {
  if (!text) return null;

  if (inlineOnly) {
    return (
      <>
        {renderInline(text, lookup, "inl", onHoverRef, onPinRef, pinnedTarget)}
      </>
    );
  }

  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trim().startsWith("```")) {
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push(
        <pre key={`pre-${i}`} className="md-pre">
          <code>{codeLines.join("\n")}</code>
        </pre>
      );
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // GFM pipe table: header row, separator row, then body rows
    if (TABLE_ROW_RE.test(line) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      const header = splitTableRow(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && TABLE_ROW_RE.test(lines[i])) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const startKey = i;
      blocks.push(
        <div key={`tbl-${startKey}`} className="md-table-wrap">
          <table className="md-table">
            <thead>
              <tr>
                {header.map((cell, ci) => (
                  <th key={ci}>
                    {renderInline(cell, lookup, `th-${startKey}-${ci}`, onHoverRef, onPinRef, pinnedTarget)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri}>
                  {header.map((_, ci) => (
                    <td key={ci}>
                      {renderInline(row[ci] ?? "", lookup, `td-${startKey}-${ri}-${ci}`, onHoverRef, onPinRef, pinnedTarget)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(line)) {
      blocks.push(<hr key={`hr-${i}`} className="md-hr" />);
      i += 1;
      continue;
    }

    // Heading
    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      blocks.push(
        <h4 key={`h-${i}`} className="md-h">
          {renderInline(headingMatch[2].trim(), lookup, `h-${i}`, onHoverRef, onPinRef, pinnedTarget)}
        </h4>
      );
      i += 1;
      continue;
    }

    // Blockquote
    if (line.trimStart().startsWith("> ")) {
      const qLines: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith("> ")) {
        qLines.push(lines[i].trimStart().slice(2));
        i += 1;
      }
      blocks.push(
        <blockquote key={`bq-${i}`} className="md-quote">
          {qLines.map((ql, qi) => (
            <React.Fragment key={qi}>
              {qi > 0 && <br />}
              {renderInline(ql, lookup, `bq-${i}-${qi}`, onHoverRef, onPinRef, pinnedTarget)}
            </React.Fragment>
          ))}
        </blockquote>
      );
      continue;
    }

    // Unordered list
    if (/^\s*[-*•]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*•]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="md-ul">
          {items.map((item, li) => (
            <li key={li}>
              {renderInline(item, lookup, `ul-${i}-${li}`, onHoverRef, onPinRef, pinnedTarget)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="md-ol">
          {items.map((item, li) => (
            <li key={li}>
              {renderInline(item, lookup, `ol-${i}-${li}`, onHoverRef, onPinRef, pinnedTarget)}
            </li>
          ))}
        </ol>
      );
      continue;
    }

    // Paragraph (preserve single line breaks inside paragraph)
    const pLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].trim().startsWith("```") &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !lines[i].trimStart().startsWith("> ") &&
      !/^\s*[-*•]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !HR_RE.test(lines[i]) &&
      !(TABLE_ROW_RE.test(lines[i]) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1]))
    ) {
      pLines.push(lines[i]);
      i += 1;
    }
    if (pLines.length === 0) {
      // Defensive: never stall on an unrecognized line
      pLines.push(lines[i]);
      i += 1;
    }
    blocks.push(
      <p key={`p-${i}`} className="md-p">
        {pLines.map((pl, pi) => (
          <React.Fragment key={pi}>
            {pi > 0 && <br />}
            {renderInline(pl, lookup, `p-${i}-${pi}`, onHoverRef, onPinRef, pinnedTarget)}
          </React.Fragment>
        ))}
      </p>
    );
  }

  return <div className="md-body">{blocks}</div>;
};

/** Memoized: chat feeds re-render on every streamed token and hover; unchanged messages skip re-parsing. */
export const RichText = React.memo(RichTextImpl);
