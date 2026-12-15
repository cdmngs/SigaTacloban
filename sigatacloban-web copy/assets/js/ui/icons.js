const drawings = Object.freeze({
  dashboard: '<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
  calendarDays: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/><path d="M8 15h.01M12 15h.01M16 15h.01M8 18h.01M12 18h.01"/>',
  briefcaseMedical: '<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18"/><path d="M12 10v6m-3-3h6"/>',
  trendingUp: '<path d="m22 7-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/>',
  map: '<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3z"/><path d="M9 3v15m6-12v15"/>',
  wind: '<path d="M3 8h12a3 3 0 1 0-3-3"/><path d="M2 12h17a3 3 0 1 1-3 3"/><path d="M4 16h7"/>',
  cloudSun: '<path d="M12 2v2m7.07.93-1.42 1.42M22 12h-2M4 12H2m3.35-5.65L3.93 4.93"/><circle cx="12" cy="12" r="3"/><path d="M20 16.5a4.5 4.5 0 0 0-7.6-3.2 5.5 5.5 0 1 0-.3 8.7H18a3 3 0 0 0 2-5.5z"/>',
  chart: '<path d="M4 19V5m0 14h17"/><path d="M8 15v-4m5 4V7m5 8V4"/>',
  barChart: '<path d="M3 19V5"/><path d="M3 19h18"/><path d="M8 19v-5m5 5V9m5 10V4"/>',
  chartNoAxesColumn: '<path d="M5 21v-6m7 6V3m7 18V9"/>',
  sliders: '<path d="M4 21v-7m0-4V3m8 18v-9m0-4V3m8 18v-5m0-4V3"/><path d="M2 14h4m4-6h4m4 8h4"/>',
  slidersHorizontal: '<path d="M21 4h-7m-4 0H3m18 8h-9m-4 0H3m18 8h-5m-4 0H3"/><circle cx="14" cy="4" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="16" cy="20" r="2"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  radio: '<circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49m-8.48 0a6 6 0 0 1 0-8.49"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14m-14.14 0a10 10 0 0 1 0-14.14"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8m-8 4h8"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="10" cy="7" r="4"/><path d="M20 21v-2a4 4 0 0 0-3-3.87m-1-12.13a4 4 0 0 1 0 7.75"/>',
  sparkle: '<path d="m12 3 1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3z"/><path d="m19 14 1.2 2.8L23 18l-2.8 1.2L19 22l-1.2-2.8L15 18l2.8-1.2L19 14z"/>',
  shield: '<path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11z"/><path d="m9 12 2 2 4-4"/>',
  lock: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3"/><circle cx="12" cy="15" r="1"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  eyeOff: '<path d="m3 3 18 18"/><path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"/><path d="M9.9 5.2A10.5 10.5 0 0 1 12 5c6.4 0 10 7 10 7a17 17 0 0 1-3 3.9M6.2 6.2C3.5 8.1 2 12 2 12s3.6 7 10 7c1.2 0 2.3-.2 3.3-.6"/>',
  arrow: '<path d="M5 12h14m-7-7 7 7-7 7"/>',
  flame: '<path d="M8.5 14.5A4.5 4.5 0 0 0 13 19a4 4 0 0 0 4-4c0-4-5-6-4-12-2 2-4 4-4 7-1-1-2-2-2-4-3 3-5 6-5 9a7 7 0 0 0 7 7"/>',
  pin: '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0z"/><circle cx="12" cy="10" r="2.5"/>',
  layers: '<path d="m12 2 9 5-9 5-9-5 9-5z"/><path d="m3 12 9 5 9-5m-18 5 9 5 9-5"/>',
  thermometer: '<path d="M14 14.8V5a3 3 0 0 0-6 0v9.8a5 5 0 1 0 6 0z"/><path d="M11 11v7"/>',
  droplet: '<path d="M12 22a7 7 0 0 0 7-7c0-4-7-13-7-13S5 11 5 15a7 7 0 0 0 7 7z"/>',
  rain: '<path d="M20 16.2A4.5 4.5 0 0 0 18 7.5h-1.2A6 6 0 1 0 6 15"/><path d="m8 16-1 3m6-3-1 3m6-3-1 3"/>',
  cloud: '<path d="M20 16.2A4.5 4.5 0 0 0 18 7.5h-1.2A6 6 0 1 0 6 15"/>',
  fog: '<path d="M20 12.2A4.5 4.5 0 0 0 18 3.5h-1.2A6 6 0 1 0 6 11"/><path d="M3 16h18m-16 4h14"/>',
  snow: '<path d="M20 12.2A4.5 4.5 0 0 0 18 3.5h-1.2A6 6 0 1 0 6 11"/><path d="m8 16-1 1m1 3-1-1m6-2v3m5-4 1 1m-1 3 1-1"/>',
  thunderstorm: '<path d="M20 12.2A4.5 4.5 0 0 0 18 3.5h-1.2A6 6 0 1 0 6 11"/><path d="m13 14-3 5h4l-2 4 6-7h-4l2-2"/>',
  gauge: '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/><path d="M8 19h8"/>',
  droplets: '<path d="M7 16a5 5 0 0 0 10 0c0-2.8-5-9-5-9s-5 6.2-5 9Z"/><path d="M5 8S2 12 2 14a3 3 0 0 0 4 2.83"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
  route: '<circle cx="6" cy="19" r="3"/><path d="M9 19h5a4 4 0 0 0 0-8h-4a4 4 0 0 1 0-8h8"/><circle cx="18" cy="3" r="3"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
  minus: '<path d="M5 12h14"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  chevronLeft: '<path d="m15 18-6-6 6-6"/>',
  chevronRight: '<path d="m9 18 6-6-6-6"/>',
  close: '<path d="m18 6-12 12M6 6l12 12"/>',
  logOut: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5m5 5H9"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  refresh: '<path d="M20 7v5h-5"/><path d="M4 17v-5h5"/><path d="M5.6 9a7 7 0 0 1 11.55-2.6L20 12M4 12l2.85 5.6A7 7 0 0 0 18.4 15"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L8 18l-4 1 1-4Z"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  plus: '<path d="M12 5v14m-7-7h14"/>',
  trash: '<path d="M3 6h18m-2 0-.9 14H5.9L5 6m4 0V4h6v2m-5 4v7m4-7v7"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4m0-4h.01"/>',
  alert: '<path d="m10.3 3.9-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3.1l-8-14a2 2 0 0 0-3.4 0z"/><path d="M12 9v4m0 4h.01"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"/>',
});

export function iconSvg(name, size = 16) {
  const drawing = drawings[name];
  if (!drawing) throw new TypeError(`Unknown icon: ${name}`);
  const dimension = Number.isFinite(size) ? Math.max(8, Math.min(64, Math.round(size))) : 16;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${dimension}" height="${dimension}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${drawing}</svg>`;
}

const weatherDrawings = Object.freeze({
  clear: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"/>',
  partlyCloudy: '<circle cx="7" cy="7" r="2.5"/><path d="M7 2v1m-4 0 .7.7M2 7h1m4 3v1"/><path d="M10 19h8.5a3.5 3.5 0 0 0 .5-7 5.5 5.5 0 0 0-10.4 2H8a2.5 2.5 0 0 0 2 5z"/>',
  overcast: '<path d="M19.5 17.5A4.5 4.5 0 0 0 18 8.6h-1.2A6 6 0 1 0 6 16h12a3 3 0 0 0 1.5 1.5z"/>',
  drizzle: '<path d="M19.5 14.5A4.5 4.5 0 0 0 18 5.6h-1.2A6 6 0 1 0 6 13h12a3 3 0 0 0 1.5 1.5z"/><path d="M8 17v2m4-2v2m4-2v2"/>',
  rain: '<path d="M19.5 14.5A4.5 4.5 0 0 0 18 5.6h-1.2A6 6 0 1 0 6 13h12a3 3 0 0 0 1.5 1.5z"/><path d="m8 17-1 3m6-3-1 3m6-3-1 3"/>',
  thunderstorm: '<path d="M19.5 13.5A4.5 4.5 0 0 0 18 4.6h-1.2A6 6 0 1 0 6 12h12a3 3 0 0 0 1.5 1.5z"/><path d="m13 14-3 5h4l-2 4 6-7h-4l1-2"/>',
  fog: '<path d="M19.5 12.5A4.5 4.5 0 0 0 18 3.6h-1.2A6 6 0 1 0 6 11h12a3 3 0 0 0 1.5 1.5z"/><path d="M3 17h18m-16 4h14"/>',
});

const weatherCodes = new Map([
  [0, "clear"],
  [1, "partlyCloudy"], [2, "partlyCloudy"],
  [3, "overcast"],
  [45, "fog"], [48, "fog"],
  [51, "drizzle"], [53, "drizzle"], [55, "drizzle"], [56, "drizzle"], [57, "drizzle"],
  [61, "rain"], [63, "rain"], [65, "rain"], [66, "rain"], [67, "rain"],
  [71, "overcast"], [73, "overcast"], [75, "overcast"], [77, "overcast"],
  [80, "rain"], [81, "rain"], [82, "rain"], [85, "overcast"], [86, "overcast"],
  [95, "thunderstorm"], [96, "thunderstorm"], [99, "thunderstorm"],
]);

const weatherLabels = Object.freeze({
  clear: "Clear",
  partlyCloudy: "Partly cloudy",
  overcast: "Overcast",
  drizzle: "Drizzle",
  rain: "Rain",
  thunderstorm: "Thunderstorm",
  fog: "Fog",
});

export function weatherIconSvg(weatherCode) {
  const code = weatherCode == null || String(weatherCode).trim() === "" ? Number.NaN : Number(weatherCode);
  const category = Number.isInteger(code) ? weatherCodes.get(code) : null;
  const icon = category || "overcast";
  const label = weatherLabels[category] || "Unknown weather";
  return `<svg xmlns="http://www.w3.org/2000/svg" class="weather-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="${label}" focusable="false"><title>${label}</title>${weatherDrawings[icon]}</svg>`;
}
