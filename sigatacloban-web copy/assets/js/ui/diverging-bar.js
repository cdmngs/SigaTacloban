import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";

export function divergingBarMarkup(
  value,
  maximum,
  {
    ariaLabel = "",
  } = {},
) {
  const number = Number(value);
  const max = Number(maximum);
  if (!Number.isFinite(number) || !Number.isFinite(max) || max <= 0) {
    return '<span class="ui-diverging-bar" aria-label="No value"></span>';
  }
  const percent = Math.round((Math.abs(number) / max) * 50);
  const direction = number >= 0 ? "positive" : "negative";
  const fillStyle = number >= 0
    ? `left:50%;width:${percent}%`
    : `right:50%;width:${percent}%`;
  return `<span class="ui-diverging-bar" aria-label="${escapeHtml(ariaLabel)}"><i class="ui-diverging-bar__zero"></i><i class="ui-diverging-bar__fill is-${direction}" style="${fillStyle}"></i></span>`;
}
