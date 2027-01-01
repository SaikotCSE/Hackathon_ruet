import { Link } from "react-router-dom";
import { type CaseRow, type Freeze, useDocuments } from "../data";
import { sentence } from "../format";
import { useRun } from "../run";
import { useSession } from "../session";
import { Badge, type Tone } from "./ui";

const KINDS: Record<CaseRow["kind"], string> = {
  theft: "Theft report",
  release: "Release request",
  access: "Asks about another account",
};

const OUTCOMES: Record<string, [Tone, string]> = {
  recovered: ["good", "Recovered"],
  partial: ["warn", "Partly recovered"],
  lost: ["bad", "Lost"],
  spent: ["bad", "Spent at a business"],
  rejected: ["neutral", "No theft found"],
  not_found: ["neutral", "Payment not found"],
  private: ["neutral", "Nothing shared"],
  shared: ["good", "Identity proven"],
  no_freeze: ["neutral", "Nothing was frozen"],
  released: ["good", "Money released"],
  release_refused: ["neutral", "Release refused"],
};

export const kindOf = (kind: CaseRow["kind"]) => KINDS[kind];

export function OutcomeBadge({ outcome }: { outcome: string | null }) {
  if (!outcome) return <Badge tone="info">Open</Badge>;
  const [tone, label] = OUTCOMES[outcome] ?? ["neutral", sentence(outcome)];
  return <Badge tone={tone}>{label}</Badge>;
}

export function FreezeBadge({ freeze }: { freeze: Freeze }) {
  switch (freeze.status) {
    case "RELEASED":
      return <Badge>Released</Badge>;
    case "LAPSED":
      return <Badge tone="bad">Ended</Badge>;
    case "UNDER_REVIEW":
      return <Badge tone="warn">Must be confirmed again</Badge>;
    case "STARTING":
      return <Badge tone="info">Starting</Badge>;
    default:
      return freeze.kind === "PERMANENT" ? <Badge tone="good">Permanent</Badge> : <Badge tone="warn">Temporary</Badge>;
  }
}

export function Flags({ urgent, unsure }: { urgent: string | null; unsure: string | null }) {
  return (
    <>
      {urgent && (
        <p className="flag bad">
          <strong>Urgent</strong> {urgent}
        </p>
      )}
      {unsure && (
        <p className="flag warn">
          <strong>Unsure</strong> {unsure}
        </p>
      )}
    </>
  );
}

/** Ids of payments, accounts, statements and documents, so an officer can look each one up. */
export function Ids({ label, ids, rules = false }: { label: string; ids: string[]; rules?: boolean }) {
  if (ids.length === 0) return null;
  return (
    <span className="ids">
      {label} {ids.map((id) => (rules ? <RuleId key={id} id={id} /> : <code key={id}>{id}</code>))}
    </span>
  );
}

/** The document behind a decision. It opens if the officer's bank may read it, and stays plain if not. */
export function RuleId({ id }: { id: string }) {
  const { viewer } = useSession();
  const { run } = useRun();
  const documents = useDocuments(run, run !== null && viewer?.role === "officer");
  const document = documents.data?.find((one) => one.id === id);
  if (!document) return <code>{id}</code>;
  return (
    <Link to={`/documents#${id}`} title={document.title}>
      <code>{id}</code>
    </Link>
  );
}
