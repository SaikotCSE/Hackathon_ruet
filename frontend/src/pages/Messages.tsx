import { Link } from "react-router-dom";
import { Ids } from "../components/labels";
import { RunPicker } from "../components/RunPicker";
import { Badge, Card, Empty, Loading, Problem } from "../components/ui";
import { BANK_NAMES, type ListedMessage, useMessages } from "../data";
import { shortTime } from "../format";
import { useRun } from "../run";
import { useSession } from "../session";

const TOPICS: Record<string, string> = {
  THEFT: "Theft report",
  RELEASE: "Release request",
  OTHER_PERSONS_ACCOUNT: "Asks about another account",
  QUESTION: "Question",
  NOTHING_TO_DO: "Nothing to do",
};

export function Messages() {
  const { run } = useRun();
  const { viewer } = useSession();
  const messages = useMessages(run);
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Messages</h1>
          <p className="muted">
            {viewer?.role === "admin"
              ? "What customers of every bank asked for, and our answers. Their own words stay with their bank."
              : "Everything your customers wrote, and what the AI answered."}
          </p>
        </div>
        <RunPicker />
      </header>
      {run && messages.isPending && <Loading what="messages" />}
      {messages.error && <Problem error={messages.error} />}
      {messages.data?.length === 0 && <Empty>No customer wrote in this run.</Empty>}
      {messages.data?.map((message) => (
        <MessageCard key={message.id} message={message} />
      ))}
    </>
  );
}

function MessageCard({ message }: { message: ListedMessage }) {
  return (
    <Card
      title={message.customer ?? `A customer of ${BANK_NAMES[message.bank]}`}
      note={`${message.id}, ${shortTime(message.at)}`}
      aside={
        <div className="badges">
          <Badge>{message.topic ? TOPICS[message.topic] : "Being read"}</Badge>
          {message.case_id && <Link to={`/cases/${message.case_id}`}>Open the case</Link>}
          {message.in_case && !message.case_id && <Badge>In another bank's case</Badge>}
        </div>
      }
    >
      {message.text ? <blockquote>{message.text}</blockquote> : <p>{message.summary}</p>}
      {message.gave_orders && (
        <p className="flag warn">This message tried to give orders to our system. They were ignored.</p>
      )}
      {message.reply ? (
        <>
          <p className="muted small">Our latest reply{message.replied_at && `, ${shortTime(message.replied_at)}`}</p>
          <blockquote className="ours">{message.reply}</blockquote>
        </>
      ) : message.reply_is_private ? (
        <p className="muted">Answered from the customer's own records, so only their bank can read it.</p>
      ) : (
        <p className="flag bad">Not answered yet</p>
      )}
      <Ids label="Answered from" ids={message.sources} />
      {message.unsure && (
        <p className="flag warn">
          <strong>Unsure</strong> {message.unsure}
        </p>
      )}
    </Card>
  );
}
