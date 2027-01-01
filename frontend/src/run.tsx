import { useQuery } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext, useState } from "react";
import { api } from "./api";
import type { Run } from "./data";

interface Chosen {
  runs: Run[];
  run: Run | null;
  /** The run that we show when nobody has picked one. */
  newest: Run | null;
  loading: boolean;
  /** Null goes back to following the newest run. */
  choose: (id: number | null) => void;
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
  const newest = runs.find((one) => one.server === "Evaluator") ?? runs[0] ?? null;
  const run = runs.find((one) => one.id === picked) ?? newest;
  const choose = (id: number | null) => {
    sessionStorage.setItem(KEY, String(id ?? 0));
    setPicked(id ?? 0);
  };
  return (
    <RunContext.Provider value={{ runs, run, newest, loading: query.isPending, choose }}>{children}</RunContext.Provider>
  );
}

export function useRun(): Chosen {
  const chosen = useContext(RunContext);
  if (!chosen) throw new Error("useRun needs a RunProvider above it");
  return chosen;
}
