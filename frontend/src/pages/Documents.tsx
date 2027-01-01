import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { RunPicker } from "../components/RunPicker";
import { Badge, Loading, Problem, type Tone } from "../components/ui";
import { useRun } from "../run";

interface BankDocument {
  id: string;
  issuer: string;
  title: string;
  issued: string;
  effective: string;
  replaces: string | null;
  status: "in force" | "changed in this run" | "not in force yet" | "replaced";
  text: string;
  used_for: string[];
}

const TONES: Record<BankDocument["status"], Tone> = {
  "in force": "good",
  "changed in this run": "warn",
  "not in force yet": "info",
  replaced: "neutral",
};

export function Documents() {
  const { run } = useRun();
  const documents = useQuery({
    queryKey: ["documents", run?.id],
    queryFn: () => api<BankDocument[]>(`/api/bank/documents${run ? `?run=${run.id}` : ""}`),
  });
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
        <details key={document.id} className={`card document ${document.status === "replaced" ? "faded" : ""}`}>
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
          <div className="pre document-text">{document.text}</div>
        </details>
      ))}
    </>
  );
}
