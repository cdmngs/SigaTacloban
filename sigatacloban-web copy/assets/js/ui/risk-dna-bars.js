import { iconSvg } from "./icons.js?v=2026-12-15-10-40";

const defaultFactors = [
  ["Historical frequency", 82], ["Temperature", 69], ["Low humidity", 61],
  ["Low rainfall", 55], ["Wind speed", 44], ["Station distance", 37],
];

export function renderRiskDna(container, factors = defaultFactors) {
  const list = document.createElement("div");
  list.className = "dna-bars";
  for (const factor of factors) {
    const name = Array.isArray(factor) ? factor[0] : factor.label;
    const rawValue = Array.isArray(factor) ? factor[1] : factor.value;
    const value = Math.max(0, Math.min(100, Number(rawValue) || 0));
    const iconName = ({
      "Historical frequency": "flame",
      "Incident frequency": "flame",
      "Incident severity": "alert",
      "Recent activity": "clock",
      Temperature: "thermometer",
      "Low humidity": "droplet",
      "Low rainfall": "rain",
      "Wind speed": "wind",
      "Station distance": "pin",
    })[name] ?? "info";
    const row = document.createElement("div");
    row.className = "dna-row";
    const icon = document.createElement("span");
    icon.className = "dna-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.innerHTML = iconSvg(iconName, 14);
    const label = document.createElement("span");
    label.className = "dna-label";
    label.textContent = name;
    const track = document.createElement("span");
    track.className = "dna-track";
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", String(name || "Risk component"));
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(value));
    const fill = document.createElement("i");
    fill.style.width = `${value}%`;
    fill.setAttribute("aria-hidden", "true");
    track.append(fill);
    const percent = document.createElement("b");
    percent.textContent = `${Number(value.toFixed(1))}%`;
    row.append(icon, label, track, percent);
    list.append(row);
  }
  container.replaceChildren(list);
}
