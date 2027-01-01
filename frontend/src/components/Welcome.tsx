import type { ReactNode } from "react";

/** The frame around sign-in and sign-up. */
export function Welcome({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <main className="welcome">
      <div className="welcome-intro">
        <Logo />
        <p>
          Stolen money crosses five banks in minutes. Golden Hour follows it, freezes it under each bank's own rules,
          and writes down why.
        </p>
      </div>
      <section className="card welcome-form">
        <h1>{title}</h1>
        <p className="muted">{note}</p>
        {children}
      </section>
    </main>
  );
}

export function Logo() {
  return (
    <span className="logo">
      <img src="/icon.svg" alt="" width="28" height="28" />
      Golden Hour
    </span>
  );
}
