import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext } from "react";
import { ApiError, api, token } from "./api";
import { Loading } from "./components/ui";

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

  const session: Session = {
    viewer: me.data ?? null,
    signIn: async (email, password) => {
      const answer = await api<{ token: string; viewer: Viewer }>("/api/auth/sign-in", {
        method: "POST",
        body: { email, password },
      });
      token.set(answer.token);
      queries.clear();
      queries.setQueryData(["me"], answer.viewer);
    },
    signOut: () => {
      token.clear();
      queries.clear();
      queries.setQueryData(["me"], null);
    },
  };

  if (me.isPending) return <Loading what="Golden Hour" />;
  return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs a SessionProvider above it");
  return session;
}
