import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api";
import { Badge, Card, Loading, Problem, type Tone } from "../../components/ui";
import { longTime } from "../../format";

interface Officer {
  id: number;
  email: string;
  approved_at: string | null;
  signed_up_at: string;
}

interface Bank {
  id: string;
  name: string;
  status: "not_joined" | "pending" | "approved" | "suspended";
  status_changed_at: string;
  officers: Officer[];
}

const STATES: Record<Bank["status"], [Tone, string]> = {
  not_joined: ["neutral", "Hasn't signed up"],
  pending: ["warn", "Waiting for approval"],
  approved: ["good", "Approved"],
  suspended: ["bad", "Suspended"],
};

export function Banks() {
  const queries = useQueryClient();
  const banks = useQuery({
    queryKey: ["banks"],
    queryFn: () => api<Bank[]>("/api/admin/banks"),
    refetchInterval: 10_000,
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => api(path, { method: "PUT", body }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["banks"] }),
  });
  const setStatus = (bank: Bank, status: string) =>
    change.mutate({ path: `/api/admin/banks/${bank.id}/status`, body: { status } });

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Banks</h1>
          <p className="muted">
            Approval opens a bank's portal and suspension closes it at once. The AI handles every bank's cases either way.
          </p>
        </div>
      </header>
      {banks.isPending && <Loading what="banks" />}
      {(banks.error ?? change.error) && <Problem error={banks.error ?? change.error} />}
      {banks.data?.map((bank) => {
        const [tone, label] = STATES[bank.status];
        return (
          <Card
            key={bank.id}
            title={bank.name}
            note={bank.status === "not_joined" ? undefined : `Since ${longTime(bank.status_changed_at)}`}
            aside={
              <div className="badges">
                <Badge tone={tone}>{label}</Badge>
                {bank.status === "pending" && (
                  <button className="primary" disabled={change.isPending} onClick={() => setStatus(bank, "approved")}>
                    Approve
                  </button>
                )}
                {bank.status === "suspended" && (
                  <button className="primary" disabled={change.isPending} onClick={() => setStatus(bank, "approved")}>
                    Open again
                  </button>
                )}
                {bank.status === "approved" && (
                  <button className="danger" disabled={change.isPending} onClick={() => setStatus(bank, "suspended")}>
                    Suspend
                  </button>
                )}
              </div>
            }
          >
            {bank.officers.length === 0 && <p className="muted">No officer has signed up.</p>}
            {bank.officers.map((officer) => (
              <p key={officer.id} className="officer">
                {officer.email}{" "}
                {officer.approved_at ? (
                  <span className="muted small">approved {longTime(officer.approved_at)}</span>
                ) : (
                  <>
                    <span className="muted small">signed up {longTime(officer.signed_up_at)}</span>{" "}
                    {bank.status === "approved" && (
                      <button
                        disabled={change.isPending}
                        onClick={() => change.mutate({ path: `/api/admin/officers/${officer.id}/approval` })}
                      >
                        Approve officer
                      </button>
                    )}
                  </>
                )}
              </p>
            ))}
          </Card>
        );
      })}
    </>
  );
}
