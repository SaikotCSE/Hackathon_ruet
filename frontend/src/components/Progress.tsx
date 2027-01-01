import type { CaseDetail } from "../data";
import { shortTime } from "../format";

interface Moment {
  name: string;
  at: string | null;
  /** Stands in place of the time when there is none. */
  otherwise?: string;
}

const NEXT = "Next: ";

/** The case in one line: what happened when, what is still to come, and what it leaves to the bank. */
export function Progress({ data }: { data: CaseDetail }) {
  const report = data.report_to_bank?.split("\n") ?? [];
  const next = report.find((line) => line.startsWith(NEXT))?.slice(NEXT.length);
  return (
    <section className="card progress" aria-label="The case in short">
      <ol>
        {momentsOf(data).map(({ name, at, otherwise }, index) => (
          <li key={name} className={at ? "done" : ""}>
            <strong>{name}</strong>
            {at ? shortTime(at) : otherwise}{" "}
            {at && index > 0 && <span className="muted nowrap">{since(data.opened_at, at)}</span>}
          </li>
        ))}
      </ol>
      {next && (
        <p>
          <strong>Next for the bank:</strong> {next}
        </p>
      )}
    </section>
  );
}

function momentsOf(data: CaseDetail): Moment[] {
  const moments: Moment[] = [{ name: "Reported", at: data.opened_at }];
  const decided = data.steps.find((step) => step.kind === "decision")?.at ?? null;
  // A closed case without a decision had nothing to decide, for example because nobody found the payment.
  if (decided || !data.closed_at) moments.push({ name: "Decided", at: decided, otherwise: "Not yet" });
  if (data.kind === "theft") moments.push(firstFreeze(data));
  return [...moments, { name: "Closed", at: data.closed_at, otherwise: "Still open" }];
}

function firstFreeze(data: CaseDetail): Moment {
  const placed = data.freezes.filter((freeze) => !freeze.earlier_shift).map((freeze) => freeze.placed_at);
  // The bank that received the money sees only its own freezes, so the page must not speak for the others.
  const nothing = data.place === "money_bank" ? "Not at your bank" : "Nothing";
  return { name: "Money frozen", at: placed.sort()[0] ?? null, otherwise: data.closed_at ? nothing : "Not yet" };
}

/** Counted in the minutes that the page shows, so that a reader who subtracts the two times gets the same. */
function since(start: string, at: string): string {
  const minute = (time: string) => Math.floor(Date.parse(time) / 60_000);
  const passed = minute(at) - minute(start);
  return passed > 0 ? `after ${passed} min` : "at once";
}
