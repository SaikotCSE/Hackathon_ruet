import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, isRefusal } from "../api";
import { Decision } from "../components/Decision";
import { Flags, FreezeBadge, Ids, kindOf, OutcomeBadge, RuleId } from "../components/labels";
import { MoneyMap } from "../components/MoneyMap";
import { Progress } from "../components/Progress";
import { Timeline } from "../components/Timeline";
import { Badge, Card, Empty, Field, Loading, Problem } from "../components/ui";
import { BANK_NAMES, type CaseDetail, useCase } from "../data";
import { dollars, sentence, shortTime, taka } from "../format";
import { useSession } from "../session";

export function CasePage() {
  const { id = "" } = useParams();
  const { viewer } = useSession();
  const query = useCase(id);
  if (query.isPending) return <Loading what="the case" />;
  if (!query.data || isRefusal(query.error)) return <Problem error={query.error} />;
  const data = query.data;

  return (
    <>
      {query.error && <Problem error={query.error} />}
      <p className="back">
        <Link to="/cases">All cases</Link>
      </p>
      <header className="page-head">
        <div>
          <h1>
            {data.city_case_id}: {kindOf(data.kind)} <OutcomeBadge outcome={data.outcome} />
          </h1>
          <p>{data.summary}</p>
          <p className="muted small">
            {BANK_NAMES[data.bank]}'s customer. Opened {shortTime(data.opened_at)}
            {data.closed_at ? `, closed ${shortTime(data.closed_at)}` : ", still open"}. {data.run.server}{" "}
            {data.run.run_id}.
          </p>
        </div>
        <div className="figure cost">
          <span className="figure-label">LLM cost of this case</span>
          <strong>{dollars(data.cost_usd)}</strong>
        </div>
      </header>
      <Flags urgent={data.urgent} unsure={data.unsure} />
      <Progress data={data} />
      <p className="privacy">{data.why_visible}</p>
      <div className="columns">
        <div>
          <Decision data={data} />
          {data.money && <MoneyMap money={data.money} />}
          <Timeline steps={data.steps} />
        </div>
        <div>
          <Freezes data={data} />
          <LinkedCases data={data} />
          <Conversation data={data} />
          {viewer?.role === "officer" && data.can_be_corrected && <Corrections data={data} />}
          {data.report_to_bank && <Report text={data.report_to_bank} />}
          {data.llm_calls && <ModelCalls calls={data.llm_calls} />}
        </div>
      </div>
    </>
  );
}

function Freezes({ data }: { data: CaseDetail }) {
  if (data.freezes.length === 0) return null;
  return (
    <Card title="Freezes">
      {data.freezes.map((freeze) => (
        <div key={freeze.freeze_id} className="entry">
          <p>
            <strong>{taka(freeze.amount)}</strong> in <code>{freeze.account_id}</code> <FreezeBadge freeze={freeze} />
          </p>
          <p className="muted small">
            {BANK_NAMES[freeze.bank]}, under <RuleId id={freeze.basis} />.{" "}
            {freeze.earlier_shift ? "From before this run." : `Placed ${shortTime(freeze.placed_at)}.`}
            {freeze.status === "ACTIVE" && freeze.ends_at && ` Ends ${shortTime(freeze.ends_at)} unless confirmed.`}
            {freeze.ended_at && ` Ended ${shortTime(freeze.ended_at)}.`}
          </p>
          <Ids label="Evidence" ids={freeze.evidence} />
        </div>
      ))}
    </Card>
  );
}

function Conversation({ data }: { data: CaseDetail }) {
  if (data.messages.length === 0) return null;
  return (
    <Card title="Customer and reply">
      {data.messages.map((message) => (
        <div key={message.id} className="entry">
          <p className="muted small">
            {message.customer ?? `A customer of ${BANK_NAMES[message.bank]}`}, {shortTime(message.at)}
            {message.for_someone_else && ", writing for someone else"}
          </p>
          {message.text ? <blockquote>{message.text}</blockquote> : <p>{message.summary}</p>}
          {message.files.length > 0 && <Ids label="Files" ids={message.files} />}
          {message.gave_orders && (
            <p className="flag warn">This message tried to give orders to our system. They were ignored.</p>
          )}
          {message.reply && (
            <>
              <p className="muted small">Our latest reply</p>
              <blockquote className="ours">{message.reply}</blockquote>
            </>
          )}
        </div>
      ))}
    </Card>
  );
}

/** The server writes one line for each thing an officer needs to know, as "Label: text". */
function Report({ text }: { text: string }) {
  return (
    <Card title="Report to the bank">
      {text.split("\n").map((line) => {
        const [label, ...rest] = line.split(": ");
        return (
          <p key={line} className="report-line">
            <strong>{label}</strong> {rest.join(": ")}
          </p>
        );
      })}
    </Card>
  );
}

function LinkedCases({ data }: { data: CaseDetail }) {
  if (data.linked_cases.length === 0) return null;
  return (
    <Card title="Linked cases" note="Money from these thefts reached the same account">
      {data.linked_cases.map((other) => (
        <div key={`${other.bank} ${other.city_case_id}`} className="entry">
          <p>
            {other.id ? <Link to={`/cases/${other.id}`}>{other.city_case_id}</Link> : <strong>{other.city_case_id}</strong>}{" "}
            {BANK_NAMES[other.bank]} <OutcomeBadge outcome={other.outcome} />
          </p>
          <Ids label="Shared account" ids={other.shared_accounts} />
        </div>
      ))}
    </Card>
  );
}

function Corrections({ data }: { data: CaseDetail }) {
  const queries = useQueryClient();
  const [writing, setWriting] = useState(false);
  const [why, setWhy] = useState("");
  const send = useMutation({
    mutationFn: () => api(`/api/bank/cases/${data.id}/corrections`, { method: "POST", body: { why } }),
    onSuccess: async () => {
      setWriting(false);
      setWhy("");
      await queries.invalidateQueries({ queryKey: ["case", String(data.id)] });
    },
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    send.mutate();
  };
  return (
    <Card title="Was this decision wrong?" note="The AI uses your correction in later cases that look like this one.">
      {data.corrections.map((correction) => (
        <div key={correction.id} className="entry">
          <p>
            <Badge tone="warn">Should be: {sentence(correction.should_be)}</Badge>
          </p>
          <p>{correction.why}</p>
        </div>
      ))}
      {writing ? (
        <form onSubmit={submit}>
          <Field label="What did the AI get wrong, and how can you tell?">
            <textarea required minLength={10} maxLength={500} rows={4} value={why} onChange={(e) => setWhy(e.target.value)} />
          </Field>
          {send.error && <Problem error={send.error} />}
          <div className="buttons">
            <button className="primary" disabled={send.isPending}>
              Save the correction
            </button>
            <button type="button" onClick={() => setWriting(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <button onClick={() => setWriting(true)}>Mark as wrong</button>
      )}
    </Card>
  );
}

function ModelCalls({ calls }: { calls: NonNullable<CaseDetail["llm_calls"]> }) {
  if (calls.length === 0) return <Empty>No language model was needed.</Empty>;
  return (
    <Card title="Language model calls">
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>For</th>
              <th>Model</th>
              <th className="num">Seconds</th>
              <th className="num">Cost</th>
            </tr>
          </thead>
          <tbody>
            {calls.map((call, index) => (
              <tr key={index} className={call.outcome === "ok" ? "" : "faded"}>
                <td>{sentence(call.purpose)}</td>
                <td>
                  {call.model.replace("gemini-", "")}
                  {call.outcome !== "ok" && <span className="muted small"> ({call.outcome})</span>}
                </td>
                <td className="num">{call.seconds.toFixed(1)}</td>
                <td className="num">{dollars(call.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
