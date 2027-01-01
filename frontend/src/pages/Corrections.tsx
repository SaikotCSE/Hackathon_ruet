import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Badge, Card, Empty, Loading, Problem } from "../components/ui";
import { longTime, sentence } from "../format";

interface Correction {
  id: number;
  case_id: number;
  city_case_id: string;
  run: string;
  should_be: string;
  why: string;
  at: string;
}

export function Corrections() {
  const queries = useQueryClient();
  const corrections = useQuery({
    queryKey: ["corrections"],
    queryFn: () => api<Correction[]>("/api/bank/corrections"),
  });
  const withdraw = useMutation({
    mutationFn: (id: number) => api(`/api/bank/corrections/${id}`, { method: "DELETE" }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["corrections"] }),
  });
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Corrections</h1>
          <p className="muted">
            What your bank taught the AI. In a similar case it looks again with your correction in mind, and says on the
            case page that it did. It still needs records that support a freeze.
          </p>
        </div>
      </header>
      {corrections.isPending && <Loading what="corrections" />}
      {(corrections.error ?? withdraw.error) && <Problem error={corrections.error ?? withdraw.error} />}
      {corrections.data?.length === 0 && (
        <Empty>No corrections yet. Open a case and choose “Mark as wrong” to add one.</Empty>
      )}
      {corrections.data?.map((correction) => (
        <Card
          key={correction.id}
          title={<Link to={`/cases/${correction.case_id}`}>Case {correction.city_case_id}</Link>}
          note={`${correction.run}, corrected on ${longTime(correction.at)}`}
          aside={
            <button className="danger" onClick={() => withdraw.mutate(correction.id)} disabled={withdraw.isPending}>
              Withdraw
            </button>
          }
        >
          <Badge tone="warn">Should be: {sentence(correction.should_be)}</Badge>
          <p>{correction.why}</p>
        </Card>
      ))}
    </>
  );
}
