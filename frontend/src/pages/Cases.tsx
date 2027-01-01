import { useState } from "react";
import { Link } from "react-router-dom";
import { Flags, kindOf, OutcomeBadge } from "../components/labels";
import { RunPicker } from "../components/RunPicker";
import { Badge, Empty, Loading, Problem } from "../components/ui";
import { BANK_NAMES, type CaseRow, useCases } from "../data";
import { dollars, shortTime } from "../format";
import { useRun } from "../run";

const FILTERS: [name: string, keep: (row: CaseRow) => boolean][] = [
  ["All", () => true],
  ["Urgent", (row) => row.urgent !== null],
  ["Unsure", (row) => row.unsure !== null],
  ["Open", (row) => row.closed_at === null],
];

export function Cases() {
  const { run, loading } = useRun();
  const cases = useCases(run);
  const [filter, setFilter] = useState(0);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Cases</h1>
          <p className="muted">The AI opens, investigates and closes every case by itself. Open one to see why.</p>
        </div>
        <RunPicker />
      </header>
      {(loading || (run && cases.isPending)) && <Loading what="cases" />}
      {cases.error && <Problem error={cases.error} />}
      {!loading && !run && <Empty>No run has started yet. Cases appear here as soon as customers write.</Empty>}
      {cases.data && (
        <>
          <div className="filters" role="group" aria-label="Show">
            {FILTERS.map(([name, keep], index) => (
              <button key={name} className={index === filter ? "on" : ""} onClick={() => setFilter(index)}>
                {name} <span className="count">{cases.data.filter(keep).length}</span>
              </button>
            ))}
          </div>
          {cases.data.filter(FILTERS[filter][1]).map((row) => (
            <CaseLine key={row.id} row={row} />
          ))}
          {cases.data.filter(FILTERS[filter][1]).length === 0 && <Empty>Nothing here in this run.</Empty>}
        </>
      )}
    </>
  );
}

function CaseLine({ row }: { row: CaseRow }) {
  return (
    <Link to={`/cases/${row.id}`} className="case-line">
      <div className="case-line-head">
        <strong>{row.city_case_id}</strong>
        <span>{kindOf(row.kind)}</span>
        <OutcomeBadge outcome={row.outcome} />
        {row.place === "money_bank" && <Badge tone="info">Money reached your bank</Badge>}
        {row.place === "asked_bank" && <Badge tone="info">About an account at your bank</Badge>}
        {row.linked > 0 && <Badge tone="info">Linked with {row.linked} more</Badge>}
        <span className="spacer" />
        <span className="muted small">
          {BANK_NAMES[row.bank]}, {shortTime(row.opened_at)}
          {row.closed_at ? ` to ${shortTime(row.closed_at)}` : ""}, LLM {dollars(row.cost_usd)}
        </span>
      </div>
      <p>{row.summary}</p>
      <Flags urgent={row.urgent} unsure={row.unsure} />
    </Link>
  );
}
