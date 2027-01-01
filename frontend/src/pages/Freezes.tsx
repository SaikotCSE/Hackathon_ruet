import { Link } from "react-router-dom";
import { FreezeBadge, RuleId } from "../components/labels";
import { RunPicker } from "../components/RunPicker";
import { Empty, Loading, Problem } from "../components/ui";
import { BANK_NAMES, type Freeze, useFreezes } from "../data";
import { shortTime, taka } from "../format";
import { useRun } from "../run";

export function Freezes() {
  const { run } = useRun();
  const freezes = useFreezes(run);
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Freezes</h1>
          <p className="muted">Every freeze in this run, with the document that allows it.</p>
        </div>
        <RunPicker />
      </header>
      {run && freezes.isPending && <Loading what="freezes" />}
      {freezes.error && <Problem error={freezes.error} />}
      {freezes.data?.length === 0 && <Empty>Nothing was frozen in this run.</Empty>}
      {freezes.data && freezes.data.length > 0 && (
        <div className="card table-scroll">
          <table>
            <thead>
              <tr>
                <th>Case</th>
                <th>Account</th>
                <th>Bank</th>
                <th className="num">Amount</th>
                <th>Under</th>
                <th>State</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {freezes.data.map((freeze) => (
                <Row key={`${freeze.case_id} ${freeze.freeze_id}`} freeze={freeze} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Row({ freeze }: { freeze: Freeze }) {
  return (
    <tr>
      <td>
        <Link to={`/cases/${freeze.case_id}`}>{freeze.city_case_id}</Link>
      </td>
      <td>
        <code>{freeze.account_id}</code>
      </td>
      <td>{BANK_NAMES[freeze.bank]}</td>
      <td className="num">{taka(freeze.amount)}</td>
      <td>
        <RuleId id={freeze.basis} />
      </td>
      <td>
        <FreezeBadge freeze={freeze} />
      </td>
      <td className="small">
        {freeze.earlier_shift ? "Before this run" : shortTime(freeze.placed_at)}
        {freeze.ended_at && ` to ${shortTime(freeze.ended_at)}`}
      </td>
    </tr>
  );
}
