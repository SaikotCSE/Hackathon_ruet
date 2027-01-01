import { type ReactNode, useEffect, useState } from "react";

export type Tone = "neutral" | "good" | "bad" | "warn" | "info";

export function Badge({ tone = "neutral", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge ${tone}`} title={title}>
      {children}
    </span>
  );
}

export function Card({
  title,
  note,
  aside,
  children,
}: {
  title?: ReactNode;
  note?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="card">
      {title && (
        <header className="card-head">
          <div>
            <h2>{title}</h2>
            {note && <p className="muted">{note}</p>}
          </div>
          {aside}
        </header>
      )}
      {children}
    </section>
  );
}

/** True once something has taken longer than a visitor expects. */
export function useSlow(waiting: boolean): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setSlow(false);
    if (!waiting) return;
    const timer = setTimeout(() => setSlow(true), 4_000);
    return () => clearTimeout(timer);
  }, [waiting]);
  return slow;
}

/** The free server sleeps without visitors. Someone who knows that waits, and someone who doesn't leaves. */
export function WakingUp() {
  return <p className="muted">The service may be waking up after a quiet time. That takes up to a minute.</p>;
}

export function Loading({ what }: { what: string }) {
  const slow = useSlow(true);
  return (
    <div className="muted centred" role="status">
      <p>Loading {what}…</p>
      {slow && <WakingUp />}
    </div>
  );
}

export function Problem({ error }: { error: unknown }) {
  return (
    <p className="problem" role="alert">
      {error instanceof Error ? error.message : "Something went wrong."}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

/** Buttons that narrow a list, each with the number of lines that it leaves. */
export function Filters({
  choices,
  chosen,
  onChoose,
}: {
  choices: { name: string; count: number; tone?: Tone }[];
  chosen: number;
  onChoose: (index: number) => void;
}) {
  return (
    <div className="filters" role="group" aria-label="Show">
      {choices.map(({ name, count, tone = "neutral" }, index) => (
        <button
          key={name}
          className={index === chosen ? "on" : ""}
          aria-pressed={index === chosen}
          onClick={() => onChoose(index)}
        >
          {name} <span className={`count ${count > 0 ? tone : ""}`}>{count}</span>
        </button>
      ))}
    </div>
  );
}

export function Figure({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="figure">
      <span className="figure-label">{label}</span>
      <strong>{value}</strong>
      {note && <span className="muted small">{note}</span>}
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}
