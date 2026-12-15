import { readdir, readFile, writeFile } from "node:fs/promises";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ASSET_VERSION = "2026-12-15-10-40";
const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const checkOnly = process.argv.includes("--check");

async function listFiles(directory, extension) {
  const entries = await readdir(directory, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) files.push(...await listFiles(path, extension));
    else if (entry.isFile() && extname(entry.name) === extension) files.push(path);
  }
  return files;
}

function versionAssetUrl(url) {
  const [pathname, search = ""] = url.split("?", 2);
  const isJavaScript = pathname.endsWith(".js");
  const isStylesheet = pathname.endsWith(".css")
    || (pathname.startsWith("assets/css/") && pathname.includes("${"));
  if (!isJavaScript && !isStylesheet) return url;

  const parameters = new URLSearchParams(search);
  parameters.set("v", ASSET_VERSION);
  return `${pathname}?${parameters}`;
}

function updateHtml(source) {
  const updateTagAttribute = (tag, attribute) => tag.replace(
    new RegExp(`\\b${attribute}=(["'])([^"']+)\\1`, "i"),
    (_match, quote, url) => `${attribute}=${quote}${versionAssetUrl(url)}${quote}`,
  );
  return source
    .replace(/<link\b(?=[^>]*\brel=["']stylesheet["'])[^>]*>/gi, (tag) => updateTagAttribute(tag, "href"))
    .replace(/<script\b(?=[^>]*\bsrc=["'][^"']+["'])[^>]*>/gi, (tag) => updateTagAttribute(tag, "src"));
}

function updateJavaScript(source) {
  const versionedImports = source.replace(
    /(\b(?:from\s*|import\s*(?:\(\s*)?))(["'])([^"']+\.js(?:\?[^"']*)?)\2/g,
    (match, prefix, quote, specifier) => {
      if (!specifier.startsWith("./") && !specifier.startsWith("../") && !specifier.startsWith("/")) return match;
      return `${prefix}${quote}${versionAssetUrl(specifier)}${quote}`;
    },
  );
  const versionedAssets = versionedImports.replace(
    /(["'`])((?:assets\/css|assets\/vendor)\/[^"'`]+)\1/g,
    (_match, quote, url) => `${quote}${versionAssetUrl(url)}${quote}`,
  );
  return versionedAssets.replace(
    /const pageModuleVersion\s*=\s*[^;]+;/,
    `const pageModuleVersion = "${ASSET_VERSION}";`,
  );
}

const files = [
  ...(await readdir(webRoot, { withFileTypes: true }))
    .filter((entry) => entry.isFile() && extname(entry.name) === ".html")
    .map((entry) => join(webRoot, entry.name)),
  ...await listFiles(join(webRoot, "assets", "js"), ".js"),
];

const changedFiles = [];
for (const file of files) {
  const source = await readFile(file, "utf8");
  const updated = file.endsWith(".html") ? updateHtml(source) : updateJavaScript(source);
  if (updated !== source) {
    changedFiles.push(file);
    if (!checkOnly) await writeFile(file, updated, "utf8");
  }
}

if (checkOnly && changedFiles.length) {
  console.error(`Asset URLs are stale in ${changedFiles.length} file(s). Run npm run version-assets.`);
  process.exitCode = 1;
} else if (checkOnly) {
  console.log(`All HTML and JavaScript asset URLs use v=${ASSET_VERSION}.`);
} else {
  console.log(`Updated ${changedFiles.length} file(s) to v=${ASSET_VERSION}.`);
}
