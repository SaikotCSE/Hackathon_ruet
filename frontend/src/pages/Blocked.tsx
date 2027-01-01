import { Logo } from "../components/Welcome";
import { useSession, type Viewer } from "../session";

const TEXT = {
  waiting_for_approval: {
    title: "Waiting for approval",
    body: "The service administrator has to approve you first. This page opens by itself once they have.",
  },
  suspended: {
    title: "This portal is suspended",
    body: "The service administrator has closed your bank's portal. Your customers' cases are still being handled.",
  },
};

export function Blocked({ viewer, reason }: { viewer: Viewer; reason: keyof typeof TEXT }) {
  const { signOut } = useSession();
  return (
    <main className="welcome">
      <div className="welcome-intro">
        <Logo />
      </div>
      <section className="card welcome-form">
        <h1>{TEXT[reason].title}</h1>
        <p>{TEXT[reason].body}</p>
        <p className="muted">
          Signed in as {viewer.email}, {viewer.bank_name}.
        </p>
        <button onClick={signOut}>Sign out</button>
      </section>
    </main>
  );
}
