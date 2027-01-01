import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { RunPicker } from "../../components/RunPicker";
import { Badge, Card, Empty, Figure, Loading, Problem } from "../../components/ui";
import { BANK_NAMES, useCases } from "../../data";
import { dollars, longTime, sentence, shortTime, taka } from "../../format";
import { useRun } from "../../run";

interface Service {
  commit: string;
  started_at: string;
  memory_mb: number;
  city: string;
  live_runs: string[];
  total_cost_usd: number;
}

interface Connection {
  name: string;
  works: boolean;
  detail: string;
}

interface RunReport {
  banks: {
    id: string;
    name: string;
    status: string;
    messages: number;
    answered: number;
    cases: number;
    closed: number;
    freezes: number;
    frozen: number;
    problems: number;
  }[];
  problems: {
    at: string;
    bank: string | null;
    case_id: number | null;
    city_case_id: string | null;
    what: string;
    why: string;
  }[];
  llm: { model: string; purpose: string; calls: number; answered: number; cost_usd: number; seconds: number | null }[];
  cost_usd: number;
}

export function Overview() {
  const { run } = useRun();
  const report = useQuery({
    queryKey: ["report", run?.id],
    queryFn: () => api<RunReport>(`/api/admin/runs/${run?.id}`),
    enabled: run !== null,
    refetchInterval: run?.status === "ended" ? false : 5_000,
  });
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Overview</h1>
          <p className="muted">What the service is doing for all five banks.</p>
        </div>
      </header>
      <ServiceCard />
      <div className="section-head">
        <h2>Activity in one run</h2>
        <RunPicker />
      </div>
      {!run && <Empty>No run has started yet.</Empty>}
      {run && report.isPending && <Loading what="activity" />}
      {report.error && <Problem error={report.error} />}
      {report.data && (
        <>
          <BankTable banks={report.data.banks} />
          <Problems problems={report.data.problems} />
          <Cost report={report.data} />
        </>
      )}
    </>
  );
}

function ServiceCard() {
  const service = useQuery({
    queryKey: ["service"],
    queryFn: () => api<Service>("/api/admin/service"),
    refetchInterval: 5_000,
  });
  const [asking, setAsking] = useState(false);
  const restart = useMutation({ mutationFn: () => api("/api/admin/restart", { method: "POST" }) });
  const check = useMutation({ mutationFn: () => api<Connection[]>("/api/admin/connection-check", { method: "POST" }) });
  if (service.isPending) return <Loading what="the service" />;
  const data = service.data;
  return (
    <Card
      title={
        <>
          Backend {service.error ? <Badge tone="bad">Not answering</Badge> : <Badge tone="good">Running</Badge>}
        </>
      }
      note={service.error ? "It may be restarting. This page keeps trying." : undefined}
      aside={
        asking ? (
          <div className="buttons">
            <button
              className="danger"
              onClick={() => {
                restart.mutate();
                setAsking(false);
              }}
            >
              Yes, restart now
            </button>
            <button onClick={() => setAsking(false)}>Cancel</button>
          </div>
        ) : (
          <div className="buttons">
            <button onClick={() => check.mutate()} disabled={check.isPending}>
              {check.isPending ? "Checking…" : "Check connections"}
            </button>
            <button onClick={() => setAsking(true)}>Restart backend</button>
          </div>
        )
      }
    >
      {asking && <p>Open cases continue by themselves after the restart. Events sent meanwhile are fetched again.</p>}
      {restart.error && <Problem error={restart.error} />}
      {data && (
        <div className="figures">
          <Figure label="Running since" value={longTime(data.started_at)} />
          <Figure label="Commit" value={<code>{data.commit.slice(0, 7)}</code>} />
          <Figure label="Connected to" value={data.city} note={data.live_runs.length ? `Live: ${data.live_runs.join(", ")}` : "No live run"} />
          <Figure label="Memory" value={`${data.memory_mb} MB`} />
          <Figure label="LLM cost, all runs" value={dollars(data.total_cost_usd)} />
        </div>
      )}
      {check.error && <Problem error={check.error} />}
      {check.data && (
        <div className="figures">
          {check.data.map((connection) => (
            <Figure
              key={connection.name}
              label={connection.name}
              value={<Badge tone={connection.works ? "good" : "bad"}>{connection.works ? "Works" : "Doesn't work"}</Badge>}
              note={connection.detail}
            />
          ))}
        </div>
      )}
    </Card>
  );
}

function BankTable({ banks }: { banks: RunReport["banks"] }) {
  return (
    <Card title="Banks">
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Bank</th>
              <th className="num">Messages answered</th>
              <th className="num">Cases closed</th>
              <th className="num">Live freezes</th>
              <th className="num">Money frozen</th>
              <th className="num">Problems</th>
            </tr>
          </thead>
          <tbody>
            {banks.map((bank) => (
              <tr key={bank.id}>
                <td>
                  {bank.name} {bank.status === "suspended" && <Badge tone="bad">Suspended</Badge>}
                </td>
                <td className="num">
                  {bank.answered} of {bank.messages}
                </td>
                <td className="num">
                  {bank.closed} of {bank.cases}
                </td>
                <td className="num">{bank.freezes}</td>
                <td className="num">{taka(bank.frozen)}</td>
                <td className="num">{bank.problems}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Problems({ problems }: { problems: RunReport["problems"] }) {
  return (
    <Card title="What failed" note="Banks that didn't answer, requests they refused, and work we couldn't finish">
      {problems.length === 0 && <p className="muted">Nothing failed in this run.</p>}
      {problems.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Case</th>
                <th>Bank</th>
                <th>What happened</th>
                <th>Why</th>
              </tr>
            </thead>
            <tbody>
              {problems.map((problem, index) => (
                <tr key={index}>
                  <td>{shortTime(problem.at)}</td>
                  <td>{problem.case_id && <Link to={`/cases/${problem.case_id}`}>{problem.city_case_id}</Link>}</td>
                  <td>{problem.bank ? BANK_NAMES[problem.bank] : ""}</td>
                  <td>{problem.what}</td>
                  <td>{problem.why}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Cost({ report }: { report: RunReport }) {
  const { run } = useRun();
  const cases = useCases(run);
  const inCases = cases.data?.reduce((sum, row) => sum + row.cost_usd, 0) ?? 0;
  return (
    <Card title="Language model cost" note="Estimated from the tokens of every call, at Google's list prices">
      <div className="figures">
        <Figure label="This run" value={dollars(report.cost_usd)} />
        <Figure
          label="Average per case"
          value={cases.data?.length ? dollars(inCases / cases.data.length) : "No cases"}
        />
        <Figure label="Questions and rule changes" value={dollars(Math.max(0, report.cost_usd - inCases))} />
      </div>
      <div className="two-tables">
        <table>
          <thead>
            <tr>
              <th>Case</th>
              <th className="num">Cost</th>
            </tr>
          </thead>
          <tbody>
            {cases.data?.map((row) => (
              <tr key={row.id}>
                <td>
                  <Link to={`/cases/${row.id}`}>{row.city_case_id}</Link> <span className="muted">{BANK_NAMES[row.bank]}</span>
                </td>
                <td className="num">{dollars(row.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Used for</th>
                <th>Model</th>
                <th className="num">Answered</th>
                <th className="num">Cost</th>
              </tr>
            </thead>
            <tbody>
              {report.llm.map((row) => (
                <tr key={row.model + row.purpose}>
                  <td>{sentence(row.purpose)}</td>
                  <td>{row.model.replace("gemini-", "")}</td>
                  <td className="num">
                    {row.answered} of {row.calls}
                  </td>
                  <td className="num">{dollars(row.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Card>
  );
}
