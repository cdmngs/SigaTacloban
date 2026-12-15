const manilaDateParts = (date) => {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Manila",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  return Object.fromEntries(parts.filter((part) => part.type !== "literal").map(({ type, value }) => [type, value]));
};

export function formatDateInManila(date = new Date()) {
  const { year, month, day } = manilaDateParts(date);
  return `${year}-${month}-${day}`;
}

export function formatTimeInManila(date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Manila",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const values = Object.fromEntries(parts.filter((part) => part.type !== "literal").map(({ type, value }) => [type, value]));
  return `${values.hour}:${values.minute}`;
}

export function formatDisplayDate(date = new Date(), includeTime = false) {
  const value = date instanceof Date ? date : new Date(date);
  if (Number.isNaN(value.getTime())) return "";
  const options = {
    timeZone: "Asia/Manila",
    day: "numeric",
    month: "short",
    year: "numeric",
  };
  if (includeTime) Object.assign(options, { hour: "numeric", minute: "2-digit", hour12: true });
  return new Intl.DateTimeFormat("en-GB", options).format(value)
    .replace(/\bSept\b/, "Sep")
    .replace(/\b(am|pm)\b/i, (suffix) => suffix.toUpperCase());
}

export function addDaysInManila(date = new Date(), days = 0) {
  const parts = manilaDateParts(date);
  const shifted = new Date(Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day) + days));
  return formatDateInManila(shifted);
}

export function yearInManila(date = new Date()) {
  return Number(manilaDateParts(date).year);
}

export function yearMonthInManila(date = new Date()) {
  const { year, month } = manilaDateParts(date);
  return { year: Number(year), month: Number(month) };
}
