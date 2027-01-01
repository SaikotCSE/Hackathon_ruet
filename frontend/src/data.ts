/** The shapes the backend sends, and the hooks that fetch them. */

import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type BankId = "BCB" | "DOEL" | "NEON" | "OHB" | "SKY";

export const BANK_NAMES: Record<string, string> = {
  BCB: "Byte City Bank",
  DOEL: "Doel Wallet",
  NEON: "Neon Bank",
  OHB: "Old Harbour Bank",
  SKY: "Skyline Bank",
};

export interface Run {
  id: number;
  run_id: string;
  server: string;
  status: "joining" | "running" | "ended";
  starts_at: string;
  ends_at: string;
  received_at: string;
}

export interface CaseRow {
  id: number;
  city_case_id: string;
  kind: "theft" | "release" | "access";
  bank: string;
  place: "customers_bank" | "money_bank" | "asked_bank" | "operator";
  opened_at: string;
  closed_at: string | null;
  outcome: string | null;
  summary: string;
  urgent: string | null;
  unsure: string | null;
  linked: number;
  cost_usd: number;
}

export interface Condition {
  name: string;
  holds: boolean | null;
  reason: string;
  evidence: string[];
}

export interface JudgedPayment {
  ref: string;
  verdict: "theft" | "not_theft" | "honest_receiver" | "open";
  unsure: string | null;
  conditions: Condition[];
}

export interface Step {
  id: number;
  at: string;
  kind: string;
  title: string;
  detail: string;
  evidence: string[];
  documents: string[];
  unsure: string | null;
  bank: string | null;
}

export interface Freeze {
  freeze_id: string;
  case_id: number;
  city_case_id?: string;
  place?: CaseRow["place"];
  bank: string;
  account_id: string;
  amount: number;
  basis: string;
  kind: "TEMPORARY" | "PERMANENT";
  status: "STARTING" | "ACTIVE" | "UNDER_REVIEW" | "LAPSED" | "RELEASED";
  evidence: string[];
  placed_at: string;
  ends_at: string | null;
  ended_at: string | null;
  earlier_shift: boolean;
}

export interface MapAccount {
  key: string;
  label: string;
  bank: string | null;
  kind: "source" | "reached" | "cash" | "unseen";
  arrived: number | null;
  remaining: number | null;
  frozen: number | null;
  temporary: boolean;
  nature: string | null;
  signs: string[];
}

export interface MapPayment {
  ref: string;
  at: string;
  from: string;
  to: string;
  amount: number;
  stolen: number;
}

export interface Money {
  stolen: number | null;
  cashed_out: number | null;
  out_of_sight: number | null;
  accounts: MapAccount[];
  payments: MapPayment[];
}

export interface CustomerMessage {
  id: string;
  at: string;
  bank: string;
  customer: string | null;
  text: string | null;
  files: string[];
  topic: string | null;
  summary: string | null;
  for_someone_else: boolean;
  gave_orders: boolean;
  reply: string | null;
  replied_at: string | null;
}

export interface ListedMessage extends CustomerMessage {
  case_id: number | null;
  in_case: boolean;
  sources: string[];
  reply_is_private: boolean;
  unsure: string | null;
}

export interface CaseDetail extends CaseRow {
  run: { id: number; run_id: string; server: string; status: Run["status"] };
  why_visible: string;
  messages: CustomerMessage[];
  payments: JudgedPayment[];
  release: { release: boolean; facts: string[]; because: string; unsure: string | null } | null;
  can_be_corrected: boolean;
  money: Money | null;
  freezes: Freeze[];
  steps: Step[];
  message_to_caller: string | null;
  report_to_bank: string | null;
  llm_calls: { purpose: string; model: string; outcome: string; seconds: number; cost_usd: number }[] | null;
  linked_cases: {
    id: number | null;
    city_case_id: string;
    bank: string;
    shared_accounts: string[];
    outcome: string | null;
  }[];
  corrections: { id: number; should_be: string; why: string; at: string }[];
}

export interface BankDocument {
  id: string;
  issuer: string;
  title: string;
  issued: string;
  effective: string;
  replaces: string | null;
  status: "in force" | "changed in this run" | "not in force yet" | "replaced";
  text: string;
  used_for: string[];
}

/** A live run changes every few seconds. A finished one never does. */
const pace = (live: boolean) => (live ? 4_000 : (false as const));

export const useCases = (run: Run | null) =>
  useQuery({
    queryKey: ["cases", run?.id],
    queryFn: () => api<CaseRow[]>(`/api/cases?run=${run?.id}`),
    enabled: run !== null,
    refetchInterval: pace(run?.status !== "ended"),
  });

export const useFreezes = (run: Run | null) =>
  useQuery({
    queryKey: ["freezes", run?.id],
    queryFn: () => api<Freeze[]>(`/api/freezes?run=${run?.id}`),
    enabled: run !== null,
    refetchInterval: pace(run?.status !== "ended"),
  });

export const useMessages = (run: Run | null) =>
  useQuery({
    queryKey: ["messages", run?.id],
    queryFn: () => api<ListedMessage[]>(`/api/messages?run=${run?.id}`),
    enabled: run !== null,
    refetchInterval: pace(run?.status !== "ended"),
  });

/** The rules that an officer's bank may read. The administrator has no such list. */
export const useDocuments = (run: Run | null, enabled = true) =>
  useQuery({
    queryKey: ["documents", run?.id],
    queryFn: () => api<BankDocument[]>(`/api/bank/documents${run ? `?run=${run.id}` : ""}`),
    enabled,
  });

export const useCase = (id: string) =>
  useQuery({
    queryKey: ["case", id],
    queryFn: () => api<CaseDetail>(`/api/cases/${id}`),
    refetchInterval: (query) => pace(query.state.data?.run.status !== "ended"),
  });
