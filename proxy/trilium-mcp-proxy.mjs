#!/usr/bin/env node
// trilium-mcp-proxy.mjs
//
// Verbindet ein MCP-Programm, das Server nur über stdio einbinden kann, mit dem
// eingebauten MCP-Server von TriliumNext (Streamable HTTP unter /mcp).
//
// Das Programm (z. B. Claude Code oder Codex) schreibt JSON-RPC-Nachrichten
// zeilenweise auf stdin. Der Proxy schickt jede Zeile per HTTP POST an Trilium
// und gibt die Antworten wieder zeilenweise auf stdout aus. Antwortet Trilium
// als Server-Sent Events, werden die einzelnen Nachrichten daraus ausgepackt.
//
// Einstellungen über Umgebungsvariablen:
//   TRILIUM_URL    Adresse des Trilium-Servers, z. B. http://192.168.1.20:8080
//                  (fehlt der Pfad /mcp, wird er angehängt)
//   TRILIUM_TOKEN  ETAPI-Token aus Trilium (Optionen > ETAPI),
//                  mit oder ohne vorangestelltes "Bearer "
//
// Keine Abhängigkeiten, Node.js ab Version 18 genügt.

import { createInterface } from "node:readline";
import http from "node:http";
import https from "node:https";

const REQUEST_TIMEOUT_MS = 120_000;

// ---------------------------------------------------------------------------
// Einstellungen lesen

const rawUrl = process.env.TRILIUM_URL;
const rawToken = process.env.TRILIUM_TOKEN || process.env.TRILIUM_ETAPI_TOKEN;

if (!rawUrl || !rawToken) {
  process.stderr.write(
    "trilium-mcp-proxy: TRILIUM_URL und TRILIUM_TOKEN müssen gesetzt sein.\n"
  );
  process.exit(1);
}

const endpoint = new URL(rawUrl);
if (!/\/mcp\/?$/.test(endpoint.pathname)) {
  endpoint.pathname = endpoint.pathname.replace(/\/$/, "") + "/mcp";
}
const transport = endpoint.protocol === "https:" ? https : http;
const authorization = /^bearer /i.test(rawToken) ? rawToken : `Bearer ${rawToken}`;

// Vom Server vergebene Sitzungsdaten (MCP-Spezifikation, Streamable HTTP)
let sessionId = null;
let protocolVersion = null;

// ---------------------------------------------------------------------------
// HTTP

function httpRequest(method, body) {
  return new Promise((resolve, reject) => {
    const headers = {
      Accept: "application/json, text/event-stream",
      Authorization: authorization,
    };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (sessionId) headers["Mcp-Session-Id"] = sessionId;
    if (protocolVersion) headers["MCP-Protocol-Version"] = protocolVersion;

    const req = transport.request(endpoint, { method, headers }, (res) => {
      if (res.headers["mcp-session-id"]) sessionId = res.headers["mcp-session-id"];
      let raw = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => (raw += chunk));
      res.on("end", () =>
        resolve({
          status: res.statusCode,
          contentType: res.headers["content-type"] || "",
          raw,
        })
      );
    });
    req.setTimeout(REQUEST_TIMEOUT_MS, () => req.destroy(new Error("Zeitüberschreitung")));
    req.on("error", reject);
    req.end(body);
  });
}

// Holt die JSON-Texte aus einer Antwort im Format Server-Sent Events.
// Ein Ereignis endet mit einer Leerzeile, seine Daten stehen in "data:"-Zeilen.
function parseEventStream(raw) {
  const messages = [];
  for (const event of raw.split(/\r?\n\r?\n/)) {
    const data = event
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).replace(/^ /, ""));
    if (data.length > 0) messages.push(data.join("\n"));
  }
  return messages;
}

// ---------------------------------------------------------------------------
// Ausgabe an das MCP-Programm

function writeMessage(message) {
  process.stdout.write(JSON.stringify(message) + "\n");
}

function writeError(id, text) {
  if (id === undefined || id === null) {
    process.stderr.write(`trilium-mcp-proxy: ${text}\n`);
    return;
  }
  writeMessage({ jsonrpc: "2.0", id, error: { code: -32000, message: text } });
}

// Merkt sich die vereinbarte Protokollversion aus der Antwort auf "initialize".
function rememberProtocolVersion(message) {
  const version = message && message.result && message.result.protocolVersion;
  if (typeof version === "string") protocolVersion = version;
}

function forwardBody(text) {
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    process.stderr.write(`trilium-mcp-proxy: keine gültige JSON-Antwort: ${text.slice(0, 200)}\n`);
    return;
  }
  for (const message of Array.isArray(parsed) ? parsed : [parsed]) {
    rememberProtocolVersion(message);
    writeMessage(message);
  }
}

// ---------------------------------------------------------------------------
// Eine Zeile von stdin weiterleiten

async function handleLine(line) {
  let requestId;
  try {
    requestId = JSON.parse(line).id;
  } catch {
    // Ungültiges JSON trotzdem weiterreichen, der Server meldet den Fehler.
  }

  let response;
  try {
    response = await httpRequest("POST", line);
  } catch (error) {
    writeError(requestId, `Trilium nicht erreichbar (${endpoint.origin}): ${error.message}`);
    return;
  }

  if (response.status === 401 || response.status === 403) {
    writeError(requestId, `Trilium lehnt den Zugriff ab (HTTP ${response.status}). TRILIUM_TOKEN prüfen.`);
    return;
  }
  if (response.status >= 400) {
    writeError(requestId, `Trilium antwortet mit HTTP ${response.status}: ${response.raw.slice(0, 300)}`);
    return;
  }
  if (!response.raw.trim()) return; // z. B. 202 Accepted auf eine Benachrichtigung

  if (response.contentType.includes("text/event-stream")) {
    for (const text of parseEventStream(response.raw)) forwardBody(text);
  } else {
    forwardBody(response.raw);
  }
}

// ---------------------------------------------------------------------------
// Hauptschleife

let pending = 0;
let inputClosed = false;

async function finish() {
  if (!inputClosed || pending > 0) return;
  if (sessionId) {
    // Sitzung beim Server abmelden, Fehler dabei sind egal.
    await httpRequest("DELETE").catch(() => {});
  }
  process.exit(0);
}

const input = createInterface({ input: process.stdin });

input.on("line", async (line) => {
  if (!line.trim()) return;
  pending++;
  try {
    await handleLine(line);
  } finally {
    pending--;
    finish();
  }
});

input.on("close", () => {
  inputClosed = true;
  finish();
});
