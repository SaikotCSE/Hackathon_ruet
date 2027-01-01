import { BANK_NAMES, type Step } from "../data";
import { shortTime } from "../format";
import { Ids } from "./labels";
import { Card } from "./ui";

/** What each kind of step is called, and how loudly the dot beside it speaks. */
const KINDS: Record<string, [label: string, tone: string]> = {
  message: ["Customer", "customer"],
  answer: ["Customer", "customer"],
  reading: ["Understood", "work"],
  lookup: ["Records", "work"],
  trace: ["Trace", "work"],
  check: ["Check", "work"],
  asked: ["Question", "work"],
  decision: ["Decision", "decision"],
  action: ["Request", "action"],
  result: ["Bank's answer", "action"],
  rule_change: ["Rule change", "alert"],
  link: ["Link", "work"],
  lesson: ["Officer's correction", "decision"],
  reply: ["Reply", "customer"],
  problem: ["Problem", "alert"],
  closed: ["Closed", "decision"],
};

/** The checklist and the report have their own place on the page, so the timeline only repeats them on request. */
const ON_REQUEST: Record<string, string> = { decision: "Show the reasons", closed: "Show the report" };

function Detail({ step }: { step: Step }) {
  if (!step.detail) return null;
  const summary = ON_REQUEST[step.kind];
  if (!summary || !step.detail.includes("\n")) return <p className="pre">{step.detail}</p>;
  return (
    <details>
      <summary>{summary}</summary>
      <p className="pre">{step.detail}</p>
    </details>
  );
}

export function Timeline({ steps }: { steps: Step[] }) {
  return (
    <Card title="Step by step" note="Everything we learned, decided and did, in city time">
      <ol className="timeline">
        {steps.map((step) => {
          const [label, tone] = KINDS[step.kind] ?? [step.kind, "work"];
          return (
            <li key={step.id}>
              <time>{shortTime(step.at)}</time>
              <span className={`dot ${tone}`} aria-hidden="true" />
              <div>
                <p className="step-title">
                  <strong>{step.title}</strong>{" "}
                  <span className="muted small">
                    {label}
                    {step.bank ? `, ${BANK_NAMES[step.bank] ?? step.bank}` : ""}
                  </span>
                </p>
                <Detail step={step} />
                <Ids label="Evidence" ids={step.evidence} /> <Ids label="Under" ids={step.documents} />
                {step.unsure && (
                  <p className="flag warn">
                    <strong>Unsure</strong> {step.unsure}
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}
