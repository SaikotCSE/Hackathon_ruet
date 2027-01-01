import { longTime } from "../format";
import { useRun } from "../run";
import { Badge } from "./ui";

export function RunPicker() {
  const { runs, run, newest, choose } = useRun();
  if (!run) return null;
  return (
    <div className="run-picker">
      <label>
        <span className="muted small">Run</span>
        <select value={run.id} onChange={(event) => choose(Number(event.target.value))}>
          {runs.map((one) => (
            <option key={one.id} value={one.id}>
              {one.server} {one.run_id}, received {longTime(one.received_at)}
            </option>
          ))}
        </select>
      </label>
      {run.status === "ended" ? (
        <Badge>Finished</Badge>
      ) : (
        <Badge tone="info">
          <span className="pulse" aria-hidden="true" /> Live
        </Badge>
      )}
      {newest && newest.id !== run.id && <button onClick={() => choose(null)}>Show the newest run</button>}
    </div>
  );
}
