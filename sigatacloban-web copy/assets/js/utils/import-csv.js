export function validateCsvFile(file, maxUploadBytes) {
  if (!file) return { valid: false, message: "Choose a CSV file." };
  if (file.size === 0) return { valid: false, message: "The selected CSV file is empty." };
  if (!String(file.name || "").toLowerCase().endsWith(".csv")
    || (file.type && !["text/csv", "application/vnd.ms-excel", "application/csv"].includes(file.type))) {
    return { valid: false, message: "Choose a CSV file." };
  }
  if (!Number.isFinite(Number(maxUploadBytes)) || Number(maxUploadBytes) <= 0) {
    return { valid: false, message: "The upload limit could not be loaded." };
  }
  if (file.size > Number(maxUploadBytes)) {
    const megabytes = (Number(maxUploadBytes) / (1024 * 1024)).toFixed(0);
    return { valid: false, message: `File must be ${megabytes} MB or smaller.` };
  }
  return { valid: true, message: "" };
}

export function formatFileSize(bytes) {
  const size = Number(bytes);
  if (!Number.isFinite(size) || size < 0) return "0 B";
  if (size >= 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(2)} MB`;
  if (size >= 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${size} B`;
}
