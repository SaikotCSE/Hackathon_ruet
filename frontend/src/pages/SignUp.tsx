import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Field, Problem } from "../components/ui";
import { Welcome } from "../components/Welcome";
import { useSession } from "../session";

export function SignUp() {
  const { signIn } = useSession();
  const banks = useQuery({
    queryKey: ["banks-to-choose"],
    queryFn: () => api<{ id: string; name: string }[]>("/api/auth/banks"),
  });
  const [bank, setBank] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/api/auth/sign-up", { method: "POST", body: { email, password, bank_id: bank } });
      await signIn(email, password);
    } catch (failure) {
      setError(failure);
      setBusy(false);
    }
  }

  return (
    <Welcome title="Sign up your bank" note="An administrator approves every officer before they can see a case.">
      <form onSubmit={submit}>
        <Field label="Bank">
          <select required value={bank} onChange={(e) => setBank(e.target.value)}>
            <option value="">Choose your bank</option>
            {banks.data?.map((choice) => (
              <option key={choice.id} value={choice.id}>
                {choice.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Work email">
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password" hint="At least 8 characters">
          <input
            type="password"
            autoComplete="new-password"
            minLength={8}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        {(error ?? banks.error) !== null && <Problem error={error ?? banks.error} />}
        <button className="primary wide" disabled={busy}>
          {busy ? "Signing up…" : "Sign up"}
        </button>
      </form>
      <p className="muted">
        Already approved? <Link to="/sign-in">Sign in</Link>
      </p>
    </Welcome>
  );
}
