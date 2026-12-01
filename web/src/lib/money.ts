/** Money arrives as integer minor units. Formatting never goes through floating point. */

export interface Money {
  amount_minor: number;
  currency: string;
}

const exponents = new Map<string, number>();

/** Number of decimal places the currency uses (KES 2, JPY 0, KWD 3). */
export function exponentOf(currency: string): number {
  const cached = exponents.get(currency);
  if (cached !== undefined) return cached;
  let digits: number;
  try {
    digits =
      new Intl.NumberFormat("en", { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2;
  } catch {
    digits = 2;
  }
  exponents.set(currency, digits);
  return digits;
}

/** "KES 1,234.50". Exact for every value the API can send. */
export function formatMoney(money: Money, options: { signed?: boolean } = {}): string {
  const { amount_minor: minor, currency } = money;
  const places = exponentOf(currency);
  const negative = minor < 0;
  const digits = String(Math.abs(minor)).padStart(places + 1, "0");
  const whole = digits.slice(0, digits.length - places);
  const fraction = places > 0 ? digits.slice(digits.length - places) : "";
  const grouped = new Intl.NumberFormat("en", { useGrouping: true }).format(BigInt(whole));
  const body = fraction ? `${grouped}.${fraction}` : grouped;
  const sign = negative ? "-" : options.signed ? "+" : "";
  return `${sign}${currency} ${body}`;
}

/** Percentage from a 4-decimal share such as "0.8125" -> "81.25%". Exact: no floating point. */
export function formatShare(share: string): string {
  const negative = share.startsWith("-");
  const [whole = "0", fraction = ""] = share.replace("-", "").split(".");
  const padded = fraction.padEnd(4, "0").slice(0, 4);
  const integer = BigInt(`${whole}${padded.slice(0, 2)}`).toString();
  const decimals = padded.slice(2).replace(/0+$/, "");
  return `${negative ? "-" : ""}${integer}${decimals ? `.${decimals}` : ""}%`;
}
