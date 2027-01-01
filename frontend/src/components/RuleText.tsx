import type { ReactNode } from "react";

type Kind = "heading" | "table" | "divider" | "plain";

/** A bank's document with its headings, tables and bold words. Every other line stays as the bank wrote it. */
export function RuleText({ text }: { text: string }) {
  return (
    <div className="document-text">
      {blocksOf(text).map(({ kind, lines }, index) => {
        if (kind === "heading") return <h3 key={index}>{withBold(lines[0].replace(/^#+ /, ""))}</h3>;
        if (kind === "table") return <Table key={index} lines={lines} />;
        if (kind === "divider") return <hr key={index} />;
        const words = lines.join("\n").replace(/^\n+|\n+$/g, "");
        return words && <p key={index} className="pre">{withBold(words)}</p>;
      })}
    </div>
  );
}

function kindOf(line: string): Kind {
  if (/^#{1,3} /.test(line)) return "heading";
  if (line.startsWith("|")) return "table";
  return /^-{3,}$/.test(line) ? "divider" : "plain";
}

/** Lines of one table or one stretch of text belong together. A heading stands alone. */
function blocksOf(text: string): { kind: Kind; lines: string[] }[] {
  const blocks: { kind: Kind; lines: string[] }[] = [];
  for (const line of text.split("\n")) {
    const kind = kindOf(line);
    const last = blocks.at(-1);
    if (last?.kind === kind && (kind === "table" || kind === "plain")) last.lines.push(line);
    else blocks.push({ kind, lines: [line] });
  }
  return blocks;
}

function Table({ lines }: { lines: string[] }) {
  const isRuler = (line: string) => /^[|\s:-]+$/.test(line);
  const rows = lines
    .filter((line) => !isRuler(line))
    .map((line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim()));
  const [head, body] = lines.length > 1 && isRuler(lines[1]) ? [rows[0], rows.slice(1)] : [null, rows];
  return (
    <div className="table-scroll">
      <table>
        {head && (
          <thead>
            <tr>{head.map((cell, index) => <th key={index}>{withBold(cell)}</th>)}</tr>
          </thead>
        )}
        <tbody>
          {body.map((row, index) => (
            <tr key={index}>{row.map((cell, column) => <td key={column}>{withBold(cell)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const withBold = (words: string): ReactNode[] =>
  words.split(/\*\*([^*\n]+)\*\*/).map((part, index) => (index % 2 ? <strong key={index}>{part}</strong> : part));
