import { useState } from "react";
import { BANK_NAMES, type MapAccount, type MapPayment, type Money } from "../data";
import { shortTime, taka } from "../format";
import { Card, Figure } from "./ui";

const BOX = { width: 184, height: 92 };
const GAP = { x: 104, y: 26 };

/** Draws where the stolen money went, from left to right, and what was frozen on the way. */
export function MoneyMap({ money }: { money: Money }) {
  const [chosen, setChosen] = useState<string | null>(null);
  const places = arrange(money);
  const columns = Math.max(...[...places.values()].map((place) => place.column)) + 1;
  const rows = Math.max(...[...places.values()].map((place) => place.row)) + 1;
  const width = columns * BOX.width + (columns - 1) * GAP.x + 4;
  const height = rows * BOX.height + (rows - 1) * GAP.y + 4;
  const account = money.accounts.find((one) => one.key === chosen);
  const frozen = money.accounts.reduce((sum, one) => sum + (one.frozen ?? 0), 0);

  return (
    <Card title="Money map" note="Select an account to see what we know about it">
      <div className="figures">
        {money.stolen !== null && <Figure label="Stolen" value={taka(money.stolen)} />}
        {/* Without the stolen sum this is the view of a bank on the way, which hears nothing of freezes elsewhere. */}
        <Figure label={money.stolen === null ? "Frozen at your bank" : "Frozen now"} value={taka(frozen)} />
        {money.cashed_out !== null && money.cashed_out > 0 && (
          <Figure label="Taken out in cash" value={taka(money.cashed_out)} />
        )}
        {money.out_of_sight !== null && money.out_of_sight > 0 && (
          <Figure label="Out of our sight" value={taka(money.out_of_sight)} />
        )}
      </div>
      <div className="map-scroll">
        <svg viewBox={`0 0 ${width} ${height}`} style={{ width: "100%", minWidth: width * 0.84, maxWidth: width }} role="group" aria-label="Money map">
          <defs>
            <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" markerHeight="8" orient="auto">
              <path d="M0 0 8 4 0 8z" fill="#8a8f9c" />
            </marker>
          </defs>
          {money.payments.map((payment) => (
            <Arrow key={payment.ref} payment={payment} places={places} />
          ))}
          {money.accounts.map((one) => (
            <Box
              key={one.key}
              account={one}
              place={places.get(one.key)!}
              chosen={one.key === chosen}
              onChoose={() => setChosen(one.key === chosen ? null : one.key)}
            />
          ))}
        </svg>
      </div>
      {account && <Details account={account} payments={money.payments} accounts={money.accounts} />}
      <details>
        <summary>Show the payments as a table</summary>
        <PaymentTable payments={money.payments} accounts={money.accounts} />
      </details>
    </Card>
  );
}

interface Place {
  column: number;
  row: number;
}

/** An account stands one column after the last account that paid it. */
function arrange(money: Money): Map<string, Place> {
  const column = new Map(money.accounts.map((account) => [account.key, 0]));
  for (let pass = 0; pass < money.accounts.length; pass++) {
    for (const payment of money.payments) {
      const next = column.get(payment.from)! + 1;
      if (next > column.get(payment.to)! && next < money.accounts.length) column.set(payment.to, next);
    }
  }
  const filled = new Map<number, number>();
  return new Map(
    money.accounts.map((account) => {
      const at = column.get(account.key)!;
      const row = filled.get(at) ?? 0;
      filled.set(at, row + 1);
      return [account.key, { column: at, row }];
    }),
  );
}

const left = (place: Place) => 2 + place.column * (BOX.width + GAP.x);
const top = (place: Place) => 2 + place.row * (BOX.height + GAP.y);

function Arrow({ payment, places }: { payment: MapPayment; places: Map<string, Place> }) {
  const from = places.get(payment.from)!;
  const to = places.get(payment.to)!;
  const x1 = left(from) + BOX.width;
  const x2 = left(to) - 2;
  const y1 = top(from) + BOX.height / 2;
  const y2 = top(to) + BOX.height / 2;
  const middle = (x1 + x2) / 2;
  const near = x1 + GAP.x / 2;
  // The label sits in the first gap, on the line, so it never hides behind a box further on.
  const labelY = x2 - x1 > GAP.x ? y1 + (y2 - y1) * 0.5 : (y1 + y2) / 2;
  return (
    <g>
      <path
        d={`M${x1} ${y1} C${middle} ${y1} ${middle} ${y2} ${x2} ${y2}`}
        fill="none"
        stroke="#8a8f9c"
        strokeWidth="2"
        markerEnd="url(#arrow)"
      />
      <g transform={`translate(${near} ${labelY})`}>
        <rect x="-37" y="-18" width="74" height="34" rx="6" fill="#ffffff" />
        <text textAnchor="middle" y="-4" className="map-amount">
          {taka(payment.stolen)}
        </text>
        <text textAnchor="middle" y="11" className="map-time">
          {shortTime(payment.at)}
        </text>
      </g>
      <title>{`${payment.ref}: ${taka(payment.stolen)} at ${shortTime(payment.at)}`}</title>
    </g>
  );
}

/** Colour says only one thing here: what became of the money. The words next to it say the same. */
function stateOf(account: MapAccount): { className: string; words: string } {
  if (account.kind === "source") return { className: "source", words: "Money taken from here" };
  if (account.kind === "cash") return { className: "gone", words: "Gone" };
  if (account.kind === "unseen") return { className: "plain", words: "Not shown to us" };
  if (account.frozen) {
    return {
      className: account.temporary ? "loose" : "frozen",
      words: `${account.temporary ? "Frozen for now" : "Frozen"}: ${taka(account.frozen)}`,
    };
  }
  if (account.nature === "ordinary") return { className: "plain", words: "Honest, left alone" };
  if (account.remaining === null) return { className: "plain", words: "Another bank's account" };
  if (account.remaining < 1000) return { className: "plain", words: "Passed the money on" };
  return { className: "loose", words: `Can still move: ${taka(account.remaining)}` };
}

function Box({
  account,
  place,
  chosen,
  onChoose,
}: {
  account: MapAccount;
  place: Place;
  chosen: boolean;
  onChoose: () => void;
}) {
  const state = stateOf(account);
  const press = (event: React.KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onChoose();
    }
  };
  return (
    <g
      transform={`translate(${left(place)} ${top(place)})`}
      className={`map-box ${state.className} ${chosen ? "chosen" : ""}`}
      role="button"
      tabIndex={0}
      aria-pressed={chosen}
      aria-label={`${account.label}, ${account.bank ? BANK_NAMES[account.bank] : ""}, ${state.words}`}
      onClick={onChoose}
      onKeyDown={press}
    >
      <rect width={BOX.width} height={BOX.height} rx="10" className="map-frame" />
      <rect width="6" height={BOX.height - 20} x="0" y="10" rx="3" className="map-state" />
      <text x="18" y="25" className="map-bank">
        {account.bank ? (BANK_NAMES[account.bank] ?? account.bank) : " "}
      </text>
      <text x="18" y="47" className="map-label">
        {account.label}
      </text>
      <text x="18" y="74" className="map-words">
        {state.words}
      </text>
    </g>
  );
}

function Details({ account, payments, accounts }: { account: MapAccount; payments: MapPayment[]; accounts: MapAccount[] }) {
  const mine = payments.filter((payment) => payment.from === account.key || payment.to === account.key);
  return (
    <section className="map-details" aria-live="polite">
      <h3>
        {account.label}
        {account.bank ? `, ${BANK_NAMES[account.bank]}` : ""}
      </h3>
      {account.arrived !== null && (
        <p>
          {taka(account.arrived)} of the stolen money arrived. {taka(account.remaining ?? 0)} of it was still there when
          we last looked.
        </p>
      )}
      {account.signs.length > 0 && (
        <ul className="facts">
          {account.signs.map((sign) => (
            <li key={sign}>{sign}</li>
          ))}
        </ul>
      )}
      <PaymentTable payments={mine} accounts={accounts} />
    </section>
  );
}

function PaymentTable({ payments, accounts }: { payments: MapPayment[]; accounts: MapAccount[] }) {
  const name = (key: string) => accounts.find((account) => account.key === key)?.label;
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>Time</th>
            <th>Payment</th>
            <th>From</th>
            <th>To</th>
            <th className="num">Amount</th>
            <th className="num">Stolen part</th>
          </tr>
        </thead>
        <tbody>
          {payments.map((payment) => (
            <tr key={payment.ref}>
              <td>{shortTime(payment.at)}</td>
              <td>
                <code>{payment.ref}</code>
              </td>
              <td>{name(payment.from)}</td>
              <td>{name(payment.to)}</td>
              <td className="num">{taka(payment.amount)}</td>
              <td className="num">{taka(payment.stolen)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
