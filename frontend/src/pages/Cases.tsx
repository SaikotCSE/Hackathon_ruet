import { useState } from "react";
import { Link } from "react-router-dom";
import { Flags, kindOf, OutcomeBadge } from "../components/labels";
import { RunPicker } from "../components/RunPicker";
import { Badge, Empty, Figure, Filters, Loading, Problem, type Tone } from "../components/ui";
import { BANK_NAMES, type CaseRow, type Freeze, useCases, useFreezes } from "../data";
import { dollars, shortTime, taka } from "../format";
import { useRun } from "../run";

const FILTERS: { name: string; tone?: Tone; keep: (row: CaseRow) => boolean }[] = [
  { name: "All", keep: () => true },
  { name: "Urgent", tone: "bad", keep: (row) => row.urgent !== null },
  { name: "Unsure", tone: "warn", keep: (row) => row.unsure !== null },
  { name: "Open", tone: "info", keep: (row) => row.closed_at === null },
];

/** What needs an officer comes first. Within each group, the newest stays on top. */
const rank = (row: CaseRow) => (row.urgent ? 0 : row.unsure ? 1 : 2);

export function Cases() {
  const { run, loading } = useRun();
  const cases = useCases(run);
  const freezes = useFreezes(run);
  const [filter, setFilter] = useState(0);
  const rows = cases.data?.filter(FILTERS[filter].keep).sort((one, other) => rank(one) - rank(other)) ?? [];

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Cases</h1>
          <p className="muted">The AI handles every case by itself. What is urgent or unsure comes first.</p>
        </div>
        <RunPicker />
      </header>
      {(loading || (run && cases.isPending)) && <Loading what="cases" />}
      {cases.error && <Problem error={cases.error} />}
      {!loading && !run && <Empty>No run has started yet. Cases appear here as soon as customers write.</Empty>}
      {cases.data && (
        <>
          {cases.data.length > 0 && freezes.data && <Totals cases={cases.data} freezes={freezes.data} />}
          <Filters
            choices={FILTERS.map(({ name, tone, keep }) => ({ name, tone, count: cases.data.filter(keep).length }))}
            chosen={filter}
            onChoose={setFilter}
          />
          {rows.map((row) => (
            <CaseLine key={row.id} row={row} />
          ))}
          {rows.length === 0 && <Empty>Nothing here in this run.</Empty>}
        </>
      )}
    </>
  );
}

const HOLDING: Freeze["status"][] = ["ACTIVE", "STARTING", "UNDER_REVIEW"];

/** The whole run in three numbers. Like the administrator's page, it leaves out freezes from before the run. */
function Totals({ cases, freezes }: { cases: CaseRow[]; freezes: Freeze[] }) {
  const holding = freezes.filter((freeze) => !freeze.earlier_shift && HOLDING.includes(freeze.status));
  return (
    <div className="card figures totals">
      <Figure label="Cases closed" value={`${cases.filter((row) => row.closed_at).length} of ${cases.length}`} />
      <Figure
        label="Money frozen"
        value={taka(holding.reduce((sum, freeze) => sum + freeze.amount, 0))}
        note={holding.length > 0 && `in ${holding.length} ${holding.length === 1 ? "freeze" : "freezes"}`}
      />
      <Figure label="LLM cost of these cases" value={dollars(cases.reduce((sum, row) => sum + row.cost_usd, 0))} />
    </div>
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
