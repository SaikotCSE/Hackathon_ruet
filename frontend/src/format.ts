/** Byte City keeps Bangladesh time, whatever the reader's own clock says. */

const CITY = "Asia/Dhaka";
const clock = new Intl.DateTimeFormat("en-GB", { timeZone: CITY, hour: "2-digit", minute: "2-digit" });
const long = new Intl.DateTimeFormat("en-GB", {
  timeZone: CITY,
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const number = new Intl.NumberFormat("en-IN");

export const shortTime = (at: string) => clock.format(new Date(at));
export const longTime = (at: string) => long.format(new Date(at));
export const taka = (amount: number) => `${number.format(amount)} Tk`;
/** LLM costs are fractions of a cent, so four digits after the first non-zero place keep them readable. */
export const dollars = (amount: number) => `$${amount.toFixed(amount > 0 && amount < 0.1 ? 5 : 2)}`;
export const sentence = (words: string) => {
  const text = words.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
