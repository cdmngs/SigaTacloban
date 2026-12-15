import { WEATHER_CONDITIONS } from "../weather-conditions.js?v=2026-12-15-10-40";

const CONDITION_KEYS = Object.keys(WEATHER_CONDITIONS);
const MEASURE_FIELDS = Object.values(WEATHER_CONDITIONS).map(({ field }) => field);

function isValidDate(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function isFiniteMeasure(value) {
  return value !== null
    && value !== undefined
    && value !== ""
    && Number.isFinite(Number(value));
}

function isCompleteDay(day) {
  return isValidDate(day?.date)
    && MEASURE_FIELDS.every((field) => isFiniteMeasure(day[field]))
    && Array.isArray(day.conditions_met)
    && day.conditions_met.every((key) => CONDITION_KEYS.includes(key))
    && new Set(day.conditions_met).size === day.conditions_met.length;
}

function earlierDay(left, right) {
  return !right || left.date < right.date;
}

function selectExtreme(days, field, direction) {
  return days.reduce((selected, day) => {
    if (!selected) return day;
    const value = Number(day[field]);
    const selectedValue = Number(selected[field]);
    const isBetter = direction === "max" ? value > selectedValue : value < selectedValue;
    return isBetter || (value === selectedValue && earlierDay(day, selected)) ? day : selected;
  }, null);
}

export function computeWeatherScenarios(days) {
  const input = Array.isArray(days) ? days : [];
  const validDays = input.filter(isCompleteDay);
  const mostConditions = validDays.reduce((selected, day) => {
    if (!selected || day.conditions_met.length > selected.conditions_met.length) return day;
    if (day.conditions_met.length === selected.conditions_met.length && earlierDay(day, selected)) return day;
    return selected;
  }, null);
  const maximumConditions = mostConditions?.conditions_met.length ?? null;

  return {
    validDays,
    incompleteCount: input.length - validDays.length,
    maximumConditions,
    mostConditions: maximumConditions > 0 ? mostConditions : null,
    hottest: selectExtreme(validDays, "temp_max", "max"),
    driest: selectExtreme(validDays, "precipitation_sum", "min"),
    windiest: selectExtreme(validDays, "wind_max", "max"),
  };
}
