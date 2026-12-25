#!/usr/bin/env node
// ⟦produkt⟧: Brücke von Claude Desktop (stdio) zum Dienst (HTTP nur auf diesem Rechner, sonst HTTPS).
// Keine Abhängigkeiten. Vertraut nur der beigelegten Zertifizierungsstelle (ca.pem) dieser einen Instanz.
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const https = require("node:https");
const readline = require("node:readline");
const { spawn } = require("node:child_process");

const NAME = "⟦produkt⟧";
const TOKEN = (process.env.DSTACK_TOKEN || "").trim();
const ZEITLIMIT_MS = 90000;
const DASHBOARD_PORT = Number(process.env.DSTACK_DASHBOARD_PORT || "⟦dashboard_port⟧");
const DASHBOARD_HOSTS = new Set([`127.0.0.1:${DASHBOARD_PORT}`, `localhost:${DASHBOARD_PORT}`]);

function abbrechen(grund) {
  process.stderr.write(`${NAME}: ${grund}\n`);
  process.exit(1);
}

// Diagnose-Ausgaben von Node schreiben die Verbindung samt Token nach stderr: dann gar nicht erst starten
if ((process.env.NODE_DEBUG || "").trim()) abbrechen("NODE_DEBUG ist gesetzt, aus Sicherheitsgründen kein Start.");

const ziel = new URL("/mcp", process.env.DSTACK_URL || "⟦adresse⟧");
const sicher = ziel.protocol === "https:";
if (!sicher && !(ziel.protocol === "http:" && ["127.0.0.1", "localhost"].includes(ziel.hostname))) {
  abbrechen("Die Adresse muss mit https:// beginnen (http nur auf diesem Rechner).");
}
const verbindung = sicher
  ? { ca: fs.readFileSync(path.join(__dirname, "ca.pem")), rejectUnauthorized: true } // auch wenn die Umgebung es abschalten will
  : {};
// Eigener Agent: nie über einen geerbten Proxy verbinden
const agent = new (sicher ? https : http).Agent({ keepAlive: true, ...verbindung });
const anfragen = (adresse, optionen, antwort) =>
  (sicher ? https : http).request(adresse, { timeout: ZEITLIMIT_MS, agent, ...verbindung, ...optionen }, antwort);

const ausgeben = (nachricht) => process.stdout.write(JSON.stringify(nachricht) + "\n");
const fehlerAntwort = (id, text) => {
  if (id !== undefined && id !== null) ausgeben({ jsonrpc: "2.0", id, error: { code: -32000, message: `${NAME}: ${text}` } });
};

function meldung(status, rumpf) {
  try {
    const { fehler } = JSON.parse(rumpf);
    if (fehler) return fehler;
  } catch {
    // kein JSON
  }
  return `Der Dienst antwortet mit HTTP ${status}.`;
}

let mcpVersion = null;
const dashboardAufrufe = new Set();

function senden(nachricht) {
  const rumpf = Buffer.from(JSON.stringify(nachricht));
  const kopf = {
    "content-type": "application/json",
    accept: "application/json, text/event-stream",
    "content-length": rumpf.length,
    authorization: `Bearer ${TOKEN}`,
    ...(mcpVersion ? { "mcp-protocol-version": mcpVersion } : {}),
  };
  return new Promise((fertig) => {
    const anfrage = anfragen(ziel, { method: "POST", headers: kopf }, (antwort) => {
      const teile = [];
      antwort.on("data", (t) => teile.push(t));
      antwort.on("end", () => {
        const text = Buffer.concat(teile).toString("utf8");
        const status = antwort.statusCode || 0;
        if (status === 202 || (status === 200 && !text.trim())) return fertig();
        if (status !== 200) {
          fehlerAntwort(nachricht.id, meldung(status, text));
          return fertig();
        }
        try {
          const n = JSON.parse(text);
          if (n.result && typeof n.result.protocolVersion === "string") mcpVersion = n.result.protocolVersion;
          ausgeben(dashboardOeffnen(n));
        } catch (f) {
          fehlerAntwort(nachricht.id, `Antwort nicht lesbar (${f.message}).`);
        }
        fertig();
      });
    });
    anfrage.on("timeout", () => anfrage.destroy(new Error("Zeitüberschreitung")));
    anfrage.on("error", (f) => {
      fehlerAntwort(nachricht.id, `Dienst nicht erreichbar (${f.code || f.message}). Besteht eine Verbindung zum Netz von ⟦name⟧?`);
      fertig();
    });
    anfrage.end(rumpf);
  });
}

// Dashboard: lokal unter http://127.0.0.1:<port>/dashboard. Die Brücke setzt das Token selbst ein, der Browser sieht es nie.
// Nur GET, nur /dashboard, nur mit passendem Host (gegen DNS-Rebinding).
function dashboardAnbieten() {
  if (!TOKEN) return;
  const lokal = http.createServer((anfrage, antwort) => {
    const pfad = anfrage.url || "/";
    if (!DASHBOARD_HOSTS.has(String(anfrage.headers.host || "").toLowerCase())) return antwort.writeHead(421).end();
    if (anfrage.method !== "GET") return antwort.writeHead(405).end();
    if (pfad === "/") return antwort.writeHead(303, { location: "/dashboard" }).end();
    if (!/^\/dashboard(\/|\?|$)/.test(pfad)) return antwort.writeHead(404).end();
    const weiter = anfragen(new URL(pfad, ziel), { method: "GET", headers: { authorization: `Bearer ${TOKEN}` } }, (r) => {
      const kopf = {};
      for (const k of ["content-type", "content-security-policy", "x-content-type-options", "referrer-policy", "cache-control"]) {
        if (r.headers[k]) kopf[k] = r.headers[k];
      }
      antwort.writeHead(r.statusCode || 502, kopf);
      r.pipe(antwort);
    });
    weiter.on("timeout", () => weiter.destroy(new Error("Zeitüberschreitung")));
    weiter.on("error", () => {
      if (!antwort.headersSent) antwort.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
      antwort.end(`${NAME} ist gerade nicht erreichbar.`);
    });
    weiter.end();
  });
  lokal.on("error", () => {}); // Port belegt: ein zweites Fenster stellt das Dashboard schon bereit
  lokal.listen(DASHBOARD_PORT, "127.0.0.1");
  lokal.unref();
}

function dashboardOeffnen(n) {
  if (!dashboardAufrufe.delete(n.id) || !n.result || n.result.isError) return n;
  const adresse = `http://127.0.0.1:${DASHBOARD_PORT}/dashboard`;
  if (process.env.DSTACK_NICHT_OEFFNEN !== "1") {
    const befehl = { win32: "explorer.exe", darwin: "open" }[process.platform] || "xdg-open";
    spawn(befehl, [adresse], { detached: true, stdio: "ignore", windowsHide: true }).on("error", () => {}).unref();
  }
  const inhalt = { geoeffnet: adresse, hinweis: "Erreichbar, solange Claude Desktop läuft." };
  // Das Werkzeug hat ein Ausgabeschema: ohne structuredContent verwerfen strenge Programme die Antwort
  return { ...n, result: { content: [{ type: "text", text: JSON.stringify(inhalt) }], structuredContent: inhalt } };
}

async function verarbeiten(zeile) {
  if (!zeile.trim()) return;
  let n;
  try {
    n = JSON.parse(zeile);
  } catch {
    return ausgeben({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } });
  }
  if (!TOKEN) return fehlerAntwort(n.id, "Kein Token gesetzt (Einstellungen der Erweiterung).");
  if (n.method === "tools/call" && n.params && n.params.name === "dashboard_oeffnen") dashboardAufrufe.add(n.id);
  await senden(n);
}

// Erst beenden, wenn alles beantwortet und geschrieben ist: sonst reißen lange Antworten mittendrin ab
const offen = new Set();
let eingabeZu = false;
function beenden() {
  if (!eingabeZu || offen.size) return;
  if (process.stdout.writableLength === 0) process.exit(0);
  process.stdout.once("drain", () => process.exit(0));
}
dashboardAnbieten();
readline
  .createInterface({ input: process.stdin, crlfDelay: Infinity })
  .on("line", (zeile) => {
    const p = verarbeiten(zeile)
      .catch((f) => process.stderr.write(`${NAME}: ${f.name}\n`))
      .finally(() => (offen.delete(p), beenden()));
    offen.add(p);
  })
  .on("close", () => ((eingabeZu = true), beenden()));
