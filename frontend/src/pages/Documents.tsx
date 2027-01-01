import { useEffect, useRef } from "react";
import { useLocation } from "react-router-dom";
import { RuleText } from "../components/RuleText";
import { RunPicker } from "../components/RunPicker";
import { Badge, Loading, Problem, type Tone } from "../components/ui";
import { type BankDocument, useDocuments } from "../data";
import { useRun } from "../run";

const TONES: Record<BankDocument["status"], Tone> = {
  "in force": "good",
  "changed in this run": "warn",
  "not in force yet": "info",
  replaced: "neutral",
};

export function Documents() {
  const { run } = useRun();
  const documents = useDocuments(run);
  // A rule's id on a case page leads here, straight to the text of that rule.
  const wanted = useLocation().hash.slice(1);
  const target = useRef<HTMLDetailsElement>(null);
  const loaded = documents.data !== undefined;
  useEffect(() => {
    // Nothing may be returned here: newer browsers answer with a promise, and React would call it as a cleanup.
    target.current?.scrollIntoView();
  }, [wanted, loaded]);
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Documents</h1>
          <p className="muted">
            Your bank's rules and the City Banking Office's. They can't be changed here. Where the AI took a rule from a
            document, you see how it understood it.
          </p>
        </div>
        <RunPicker />
      </header>
      {documents.isPending && <Loading what="documents" />}
      {documents.error && <Problem error={documents.error} />}
      {documents.data?.map((document) => (
        <details
          key={document.id}
          id={document.id}
          ref={document.id === wanted ? target : undefined}
          open={document.id === wanted}
          className={`card document ${document.status === "replaced" ? "faded" : ""} ${document.id === wanted ? "wanted" : ""}`}
        >
          <summary>
            <code>{document.id}</code> <strong>{document.title}</strong>{" "}
            <Badge tone={TONES[document.status]}>{document.status}</Badge>
            {document.used_for.length > 0 && (
              <ul className="facts">
                {document.used_for.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )}
          </summary>
          <p className="muted small">
            Issued {document.issued}, in force from {document.effective}
            {document.replaces && `, replaces ${document.replaces}`}
          </p>
          <RuleText text={document.text} />
        </details>
      ))}
    </>
  );
}
