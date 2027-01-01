import type { CaseDetail, JudgedPayment } from "../data";
import { Ids } from "./labels";
import { Badge, Card, type Tone } from "./ui";

const VERDICTS: Record<JudgedPayment["verdict"], [Tone, string]> = {
  theft: ["bad", "Treated as theft"],
  not_theft: ["good", "Not theft"],
  honest_receiver: ["warn", "Money is at an honest business"],
  open: ["info", "Not decided yet"],
};

const MARKS = {
  yes: { sign: "✓", label: "Yes" },
  no: { sign: "✕", label: "No" },
  unknown: { sign: "?", label: "Not known" },
};

/** The reasons behind what the AI did. Each line names the record that supports it. */
export function Decision({ data }: { data: CaseDetail }) {
  if (data.release) {
    return (
      <Card
        title="Why we decided this"
        aside={<Badge tone={data.release.release ? "good" : "neutral"}>{data.release.release ? "Release" : "Keep frozen"}</Badge>}
      >
        <ul className="facts">
          {data.release.facts.map((fact) => (
            <li key={fact}>{fact}</li>
          ))}
        </ul>
        {data.release.because && (
          <p>
            <strong>The caller's story against the records:</strong> {data.release.because}
          </p>
        )}
      </Card>
    );
  }
  if (data.payments.length > 0) {
    return (
      <Card title="Why we decided this" note="A freeze needs every line to hold. One sign alone proves nothing.">
        {data.payments.map((payment) => (
          <Checklist key={payment.ref} payment={payment} />
        ))}
      </Card>
    );
  }
  const decided = data.steps.filter((step) => step.kind === "decision").at(-1);
  return decided ? (
    <Card title="Why we decided this">
      <p>
        <strong>{decided.title}.</strong> {decided.detail}
      </p>
      <Ids label="Under" ids={decided.documents} rules />
    </Card>
  ) : null;
}

function Checklist({ payment }: { payment: JudgedPayment }) {
  const [tone, label] = VERDICTS[payment.verdict];
  return (
    <section className="checklist">
      <h3>
        Payment {payment.ref} <Badge tone={tone}>{label}</Badge>
      </h3>
      <ul>
        {payment.conditions.map((condition) => {
          const mark = MARKS[condition.holds === null ? "unknown" : condition.holds ? "yes" : "no"];
          return (
            <li key={condition.name}>
              <span className={`mark ${mark.label.toLowerCase().replace(" ", "-")}`} role="img" aria-label={mark.label}>
                {mark.sign}
              </span>
              <div>
                <strong>{condition.name}</strong>
                <p>{condition.reason}</p>
                <Ids label="Evidence" ids={condition.evidence} />
              </div>
            </li>
          );
        })}
      </ul>
      {payment.unsure && (
        <p className="flag warn">
          <strong>Unsure</strong> {payment.unsure}
        </p>
      )}
    </section>
  );
}
