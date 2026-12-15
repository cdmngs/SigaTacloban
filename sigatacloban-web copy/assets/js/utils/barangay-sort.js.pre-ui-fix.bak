const collator = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

function normalize(value) {
  return String(value ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/\b(?:barangay|brgy|brg|bgy)\b\.?/g, " ")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim()
    .replace(/\s+/g, " ");
}

function isUnknown(item) {
  const name = normalize(item?.name);
  return name === "unknown" || name === "unknown not recorded" || name === "not recorded";
}

function numberedName(value) {
  const firstNamePart = normalize(String(value ?? "").split(",")[0]);
  const match = firstNamePart.match(/^(\d+)\s*([a-z]*)$/i);
  return match ? { number: Number(match[1]), suffix: match[2].toLowerCase() } : null;
}

function compareNames(left, right) {
  if (isUnknown(left) !== isUnknown(right)) return isUnknown(left) ? 1 : -1;

  const leftNumber = numberedName(left.name);
  const rightNumber = numberedName(right.name);
  if (leftNumber && rightNumber) {
    return leftNumber.number - rightNumber.number
      || collator.compare(leftNumber.suffix, rightNumber.suffix);
  }
  if (leftNumber !== null || rightNumber !== null) return leftNumber ? -1 : 1;
  return collator.compare(left.name, right.name);
}

function matchRank(item, query) {
  const name = normalize(item.name);
  const namePart = name.split(",")[0].trim();
  const numbered = numberedName(item.name);
  if (namePart === query || (numbered && String(numbered.number) + numbered.suffix === query)) return 0;
  if (namePart.startsWith(query) || (numbered && `${numbered.number}${numbered.suffix}`.startsWith(query))) return 1;
  if (name.split(" ").some((word) => word.startsWith(query))) return 2;
  if (name.includes(query)) return 3;
  return -1;
}

export function sortBarangays(items) {
  return [...items].sort(compareNames);
}

export function searchBarangays(items, query, { limit = Infinity, includeUnknown = false } = {}) {
  const term = normalize(query);
  const candidates = !term || includeUnknown
    ? items
    : items.filter((item) => !isUnknown(item));
  if (!term) return sortBarangays(candidates).slice(0, limit);
  return candidates
    .map((item) => ({ item, rank: matchRank(item, term) }))
    .filter(({ rank }) => rank >= 0)
    .sort((left, right) => left.rank - right.rank || compareNames(left.item, right.item))
    .slice(0, limit)
    .map(({ item }) => item);
}
