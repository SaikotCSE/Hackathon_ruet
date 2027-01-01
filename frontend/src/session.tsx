import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext } from "react";
import { ApiError, api, token } from "./api";
import { Loading, Problem } from "./components/ui";

export interface Viewer {
  user_id: number;
  email: string;
  role: "admin" | "officer";
  bank_id: string | null;
  bank_name: string | null;
  blocked: "waiting_for_approval" | "suspended" | null;
}

interface Session {
  viewer: Viewer | null;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => void;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const queries = useQueryClient();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      if (!token.get()) return null;
      try {
        return await api<Viewer>("/api/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          token.clear();
          return null;
        }
        throw error;
      }
    },
    // An approval or a suspension shows up here without signing in again.
    refetchInterval: 15_000,
  });

  /** Forgets what the last person saw. "me" itself stays, because this page would not notice a new entry by that name. */
  const startOver = async (viewer: Viewer | null) => {
    // An answer that is still on its way belongs to the last person, and would bring them back.
    await queries.cancelQueries({ queryKey: ["me"] });
    queries.removeQueries({ predicate: (query) => query.queryKey[0] !== "me" });
    queries.setQueryData(["me"], viewer);
  };

  const session: Session = {
    viewer: me.data ?? null,
    signIn: async (email, password) => {
      const answer = await api<{ token: string; viewer: Viewer }>("/api/auth/sign-in", {
        method: "POST",
        body: { email, password },
      });
      token.set(answer.token);
      await startOver(answer.viewer);
    },
    signOut: () => {
      token.clear();
      void startOver(null);
    },
  };

  if (me.isPending) return <Loading what="Golden Hour" />;
  // A silent server is no reason to ask someone who is signed in for their password again.
  if (me.data === undefined) {
    return (
      <main className="centred">
        <Problem error={me.error} />
        <p className="muted">You are still signed in. This page opens by itself as soon as the service answers.</p>
      </main>
    );
  }
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs a SessionProvider above it");
  return session;
}
