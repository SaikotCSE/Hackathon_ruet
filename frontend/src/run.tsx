import { useQuery } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext, useState } from "react";
import { api } from "./api";
import type { Run } from "./data";

interface Chosen {
  runs: Run[];
  run: Run | null;
  loading: boolean;
  choose: (id: number) => void;
}

const RunContext = createContext<Chosen | null>(null);
const KEY = "golden-hour-run";

/** Until someone picks a run, the portal follows the Evaluator's newest one, or else the newest of all. */
export function RunProvider({ children }: { children: ReactNode }) {
  const [picked, setPicked] = useState(() => Number(sessionStorage.getItem(KEY)));
  const query = useQuery({
    queryKey: ["runs"],
    queryFn: () => api<Run[]>("/api/runs"),
    refetchInterval: 6_000,
  });
  const runs = query.data ?? [];
  const run =
    runs.find((one) => one.id === picked) ?? runs.find((one) => one.server === "Evaluator") ?? runs[0] ?? null;
  const choose = (id: number) => {
    sessionStorage.setItem(KEY, String(id));
    setPicked(id);
  };
  return <RunContext.Provider value={{ runs, run, loading: query.isPending, choose }}>{children}</RunContext.Provider>;
}

export function useRun(): Chosen {
  const chosen = useContext(RunContext);
  if (!chosen) throw new Error("useRun needs a RunProvider above it");
  return chosen;
}
