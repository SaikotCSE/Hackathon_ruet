import { useState } from "react";
import { BANK_NAMES, type Step } from "../data";
import { shortTime } from "../format";
import { Ids } from "./labels";
import { Card, Filters } from "./ui";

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

/** What the AI decided and did. The other steps are how it got there. */
const MAIN = new Set(["decision", "action", "result", "rule_change", "link", "lesson", "problem", "closed"]);

/** Up to this many steps, a reader sees them all at once and needs no filter. */
const FEW = 8;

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
  const [filter, setFilter] = useState(0);
  const main = steps.filter((step) => MAIN.has(step.kind) || step.unsure);
  const shown = filter === 0 ? steps : main;
  return (
    <Card title="Step by step" note="Everything we learned, decided and did, in city time">
      {steps.length > FEW && (
        <Filters
          choices={[
            { name: "Every step", count: steps.length },
            { name: "Decisions and actions", count: main.length },
          ]}
          chosen={filter}
          onChoose={setFilter}
        />
      )}
      <ol className="timeline">
        {shown.map((step) => {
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
                <Ids label="Evidence" ids={step.evidence} /> <Ids label="Under" ids={step.documents} rules />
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
