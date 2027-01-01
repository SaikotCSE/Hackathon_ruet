import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Field, Problem, useSlow, WakingUp } from "../components/ui";
import { Welcome } from "../components/Welcome";
import { useSession } from "../session";

export function SignIn() {
  const { signIn } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // This wakes a sleeping server while the visitor is still typing.
  const greeting = useQuery({ queryKey: ["greeting"], queryFn: () => api("/healthz") });
  const slow = useSlow(greeting.isPending || busy);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(email, password);
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
  }

  return (
    <Welcome title="Sign in" note="For bank fraud officers and the service administrator.">
      <form onSubmit={submit}>
        <Field label="Email">
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password">
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        {error !== null && <Problem error={error} />}
        <button className="primary wide" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <div role="status">{slow && <WakingUp />}</div>
      </form>
      <p className="muted">
        Your bank is new here? <Link to="/sign-up">Sign up</Link>
      </p>
    </Welcome>
  );
}
