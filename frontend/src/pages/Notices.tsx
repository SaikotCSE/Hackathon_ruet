import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api, isRefusal } from "../api";
import { Card, Empty, Field, Loading, Problem } from "../components/ui";
import { longTime } from "../format";

interface Notice {
  id: number;
  title: string;
  body: string;
  updated_at: string;
}

export function Notices() {
  const notices = useQuery({ queryKey: ["notices"], queryFn: () => api<Notice[]>("/api/bank/notices") });
  const [editing, setEditing] = useState<number | "new" | null>(null);

  if (notices.isPending) return <Loading what="your notices" />;
  if (!notices.data || isRefusal(notices.error)) return <Problem error={notices.error} />;
  return (
    <>
      {notices.error && <Problem error={notices.error} />}
      <header className="page-head">
        <div>
          <h1>Notices</h1>
          <p className="muted">
            The AI uses these from its very next answer to your customers. A notice can never allow a freeze: only
            your bank's documents can.
          </p>
        </div>
        <button className="primary" onClick={() => setEditing("new")} disabled={editing === "new"}>
          Add a notice
        </button>
      </header>
      {editing === "new" && <NoticeForm onDone={() => setEditing(null)} />}
      {notices.data.length === 0 && editing !== "new" && (
        <Empty>No notices yet. Add one when your opening hours change, for example.</Empty>
      )}
      {notices.data.map((notice) =>
        editing === notice.id ? (
          <NoticeForm key={notice.id} notice={notice} onDone={() => setEditing(null)} />
        ) : (
          <NoticeCard key={notice.id} notice={notice} onEdit={() => setEditing(notice.id)} />
        ),
      )}
    </>
  );
}

function NoticeCard({ notice, onEdit }: { notice: Notice; onEdit: () => void }) {
  const queries = useQueryClient();
  const remove = useMutation({
    mutationFn: () => api(`/api/bank/notices/${notice.id}`, { method: "DELETE" }),
    onSuccess: () => queries.invalidateQueries({ queryKey: ["notices"] }),
  });
  return (
    <Card
      title={notice.title}
      note={`Last changed ${longTime(notice.updated_at)}`}
      aside={
        <div className="buttons">
          <button onClick={onEdit}>Replace</button>
          <button className="danger" onClick={() => remove.mutate()} disabled={remove.isPending}>
            Remove
          </button>
        </div>
      }
    >
      <p className="pre">{notice.body}</p>
      {remove.error && <Problem error={remove.error} />}
    </Card>
  );
}

function NoticeForm({ notice, onDone }: { notice?: Notice; onDone: () => void }) {
  const queries = useQueryClient();
  const [title, setTitle] = useState(notice?.title ?? "");
  const [body, setBody] = useState(notice?.body ?? "");
  const save = useMutation({
    mutationFn: () =>
      api(notice ? `/api/bank/notices/${notice.id}` : "/api/bank/notices", {
        method: notice ? "PUT" : "POST",
        body: { title, body },
      }),
    onSuccess: async () => {
      await queries.invalidateQueries({ queryKey: ["notices"] });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <Card title={notice ? "Replace this notice" : "New notice"}>
      <form onSubmit={submit}>
        <Field label="Title">
          <input required maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
        </Field>
        <Field label="What customers should know">
          <textarea required maxLength={2000} rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </Field>
        {save.error && <Problem error={save.error} />}
        <div className="buttons">
          <button className="primary" disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save"}
          </button>
          <button type="button" onClick={onDone}>
            Cancel
          </button>
        </div>
      </form>
    </Card>
  );
}
