# claude-trilium-memory

Ein gemeinsames Gedächtnis für Claude Code auf mehreren Rechnern, abgelegt in [TriliumNext](https://github.com/TriliumNext/Trilium). Claude liest und schreibt Notizen über den MCP-Server, den Trilium seit Version 0.103 mitbringt. Ein kleines Skript hält zusätzlich die globale `CLAUDE.md` auf allen Rechnern gleich und lädt Claudes lokale Memory-Dateien nach Trilium hoch, wo eine Claude-Session sie einsortiert.

> **Dieses Projekt ist vibe-codet.** Der gesamte Code wurde von der KI Claudet (Anthropic) geschrieben. M0nkeynaut hat die Anforderungen formuliert, die Ergebnisse ausprobiert und über die nächsten Schritte entschieden.

## Was drin ist

| Datei | Zweck |
|---|---|
| `proxy/trilium-mcp-proxy.mjs` | Verbindet Programme, die MCP-Server nur über stdio einbinden können, mit dem HTTP-Endpunkt von Trilium. Node.js, keine Abhängigkeiten. |
| `sync/trilium_claude_sync.py` | Gleicht `~/.claude/CLAUDE.md` mit Trilium ab und lädt `~/.claude/projects/*/memory/*.md` in einen Eingang. Python, nur Standardbibliothek. |
| `examples/` | Vorlagen für die MCP-Einträge (Claude Code und Codex), die Hooks, die Konfigurationsdatei und den Trilium-Abschnitt für `CLAUDE.md`. |

Der Proxy ist nur nötig, wenn ein Programm keine HTTP-MCP-Server einbinden kann. Bei uns war das die Claude-Desktop-App unter Linux (Stand Dezember 2026). Die Claude-Code-CLI und Codex verbinden sich direkt.

## Wie es funktioniert

```
Rechner A, B, C ...                               TriliumNext-Server
  Claude Code
    MCP-Server "trilium"   ───── HTTP /mcp ─────►  Notizen lesen und schreiben
    (direkt oder über den Proxy)
    Hooks beim Start/Ende  ───── HTTP /etapi ───►  Claude/Sync
    trilium_claude_sync.py                           ├─ CLAUDE.md (global)
                                                     └─ Eingang
```

Nach dem ersten Abgleich sieht es in Trilium so aus:

```
Claude                              Wurzelnotiz (Label #claudeSync=root)
├─ Projekte & Status                eigene Ordner, legst du oder Claude an
├─ ...
└─ Sync
   ├─ CLAUDE.md (global)            die gemeinsame CLAUDE.md
   └─ Eingang
      ├─ Gedächtnis von <Rechner>   Memory-Dateien eines Rechners
      ├─ Gedächtnis von <Rechner> (<Profil>)   dasselbe für eine weitere Instanz
      └─ CLAUDE.md von <Rechner>    nur bei Konflikten
```

Bei jedem Abgleich vergleicht das Skript die lokale `CLAUDE.md` mit der Notiz „CLAUDE.md (global)“ und mit dem Stand des letzten Abgleichs. Hat sich nur eine Seite geändert, überträgt es die Änderung auf die andere. Haben sich beide geändert, legt es die lokale Fassung als „CLAUDE.md von <Rechner>“ in den Eingang, schreibt lokal die globale Fassung und behält eine Sicherung `CLAUDE.md.bak-<Zeit>`. Verloren geht dabei nichts.

Die Memory-Dateien gehen nur in eine Richtung. Geänderte Dateien landen im Eingang unter „Gedächtnis von <Rechner>“, und beim nächsten Session-Start meldet der Hook, wie viele Einträge offen sind. Claude arbeitet sie dann nach dem Abschnitt „Zusammenführen“ in der `CLAUDE.md` in die eigenen Ordner ein und markiert sie mit `#merged`. Ändert sich eine Datei später wieder, entfernt das Skript die Markierung.

Das Skript findet seine Notizen über das Label `#claudeSync`. Titel und Ort der Notizen darf man in Trilium also ändern.

## Voraussetzungen

- TriliumNext ab v0.103 als Server (getestet mit v0.108.0)
- Python 3.8 oder neuer für das Sync-Skript
- Node.js 18 oder neuer, nur für den Proxy
- Claude Code (CLI oder Desktop-App); zu Codex siehe weiter unten

## Installation

### Linux (Arch-basiert)

```bash
sudo pacman -S --needed python nodejs git
```

```bash
git clone https://github.com/M0nkeynaut/claude-trilium-memory.git ~/claude-trilium-memory
```

```bash
mkdir -p ~/.claude/trilium-sync && cp ~/claude-trilium-memory/sync/trilium_claude_sync.py ~/claude-trilium-memory/proxy/trilium-mcp-proxy.mjs ~/.claude/trilium-sync/
```

Skript und Proxy liegen danach zusammen in `~/.claude/trilium-sync/`. Der geklonte Ordner wird nur noch für Updates gebraucht.

### Windows

In PowerShell:

```powershell
winget install Python.Python.3.13
winget install OpenJS.NodeJS.LTS
winget install Git.Git
```

```powershell
git clone https://github.com/M0nkeynaut/claude-trilium-memory.git $HOME\claude-trilium-memory
New-Item -ItemType Directory -Force $HOME\.claude\trilium-sync
Copy-Item $HOME\claude-trilium-memory\sync\trilium_claude_sync.py $HOME\.claude\trilium-sync\
Copy-Item $HOME\claude-trilium-memory\proxy\trilium-mcp-proxy.mjs $HOME\.claude\trilium-sync\
```

Unter Windows heisst der Befehl `python` statt `python3`. In den Hooks den vollen Pfad mit normalen Schrägstrichen angeben, zum Beispiel `python C:/Users/DEINNAME/.claude/trilium-sync/trilium_claude_sync.py --hook`.

### Proxmox

Proxy und Sync-Skript laufen auf den Rechnern, auf denen Claude läuft. Auf Proxmox gehört nur der Trilium-Server, und dafür reicht ein LXC-Container, eine VM bringt keinen Vorteil. Die Proxmox VE Helper-Scripts haben ein fertiges Skript für TriliumNext ([community-scripts.org](https://community-scripts.org/scripts?id=trilium), `ct/trilium.sh`). Vor dem Ausführen durchlesen, es lädt weitere Skripte nach.

Der Server muss von allen Rechnern aus erreichbar sein, im LAN oder über ein VPN wie Tailscale. Ohne HTTPS-Reverse-Proxy gehört er nicht ins offene Internet.

## Einrichtung

### 1. Trilium vorbereiten

1. In Trilium unter Optionen > AI/LLM den Schalter „MCP server“ einschalten. Darunter steht die Endpunkt-Adresse, meist `http://<server>:8080/mcp`.
2. Unter Optionen > ETAPI ein neues Token erstellen. Dasselbe Token gilt für den MCP-Server und für das Sync-Skript.

### 2. MCP-Verbindung in Claude Code

Direkt per HTTP:

```bash
claude mcp add --scope user --transport http trilium http://192.168.1.20:8080/mcp --header "Authorization: Bearer DEIN_ETAPI_TOKEN"
```

Über den Proxy, wenn das Programm nur stdio kann:

```bash
claude mcp add --scope user --env TRILIUM_URL=http://192.168.1.20:8080 --env TRILIUM_TOKEN=DEIN_ETAPI_TOKEN trilium -- node ~/.claude/trilium-sync/trilium-mcp-proxy.mjs
```

Wer die Einträge lieber von Hand pflegt, findet Vorlagen in `examples/claude-mcp-http.json` und `examples/claude-mcp-proxy.json`. Ob die Verbindung steht, zeigt `/mcp` in Claude Code.

### 3. Sync-Skript und Hooks

Das Skript sucht Adresse und Token selbst, in dieser Reihenfolge:

1. Umgebungsvariablen `TRILIUM_URL` und `TRILIUM_TOKEN`
2. die Datei `~/.claude/trilium-sync/config.json` (Vorlage: `examples/config.json.example`)
3. der MCP-Eintrag `trilium` aus Schritt 2

Meist ist also nichts weiter einzustellen. In `TRILIUM_URL` (mit Komma getrennt) und in `config.json` dürfen mehrere Adressen stehen, etwa die LAN- und die Tailscale-Adresse. Das Skript nimmt die erste, die antwortet.

Prüfen, ohne etwas zu schreiben:

```bash
python3 ~/.claude/trilium-sync/trilium_claude_sync.py --check
```

Ersten Abgleich von Hand starten:

```bash
python3 ~/.claude/trilium-sync/trilium_claude_sync.py
```

Beim allerersten Lauf legt das Skript die Notiz „Claude“ mit dem Ordner Sync an und lädt die lokale `CLAUDE.md` als globale Fassung hoch. Soll alles unter einer bestehenden Notiz liegen, deren ID vorher als `TRILIUM_ROOT_NOTE` oder als `root_note` in `config.json` eintragen. Die ID steht in der Adresszeile von Trilium hinter dem letzten Schrägstrich. Auf jedem weiteren Rechner landet eine schon vorhandene lokale `CLAUDE.md` beim ersten Lauf im Eingang, lokal gilt danach die globale Fassung.

Zum Schluss die Hooks in `~/.claude/settings.json` eintragen (Vorlage: `examples/claude-settings-hooks.json`, vorhandene Einträge behalten). Beim Session-Start gleicht das Skript ab und meldet Claude Änderungen und offene Einträge im Eingang, beim Session-Ende gleicht es ohne Ausgabe ab. Fehler wie ein nicht erreichbarer Server halten keine Session auf, sie landen in `~/.claude/trilium-sync/sync.log`.

### 4. Anweisungen für Claude

Damit Claude Trilium als Gedächtnis benutzt und den Eingang einsortiert, gehört der Inhalt von `examples/CLAUDE.md-Vorlage.md` in die globale `~/.claude/CLAUDE.md`. Die Ordnernamen lassen sich frei anpassen. Weil das Skript `CLAUDE.md` abgleicht, reicht es, das auf einem Rechner zu tun.

### 5. Mehrere Claude-Instanzen auf einem Rechner

Claude Code kann mit `CLAUDE_CONFIG_DIR` einen anderen Einstellungsordner als `~/.claude` verwenden, zum Beispiel für ein zweites Konto. Ein Startskript dafür sieht etwa so aus:

```sh
#!/bin/sh
export CLAUDE_CONFIG_DIR="$HOME/.claude-arbeit"
exec claude "$@"
```

Das Sync-Skript beachtet die Variable. Läuft es als Hook in so einer Instanz, gilt:

- Es lädt die Memory-Dateien aus `<CLAUDE_CONFIG_DIR>/projects/*/memory/*.md` hoch, und zwar unter „Gedächtnis von <Rechner> (<Profil>)“. Das Profil ist der Ordnername ohne `.claude-`, aus `~/.claude-arbeit` wird also „arbeit“.
- Adresse und Token sucht es zuerst in `<CLAUDE_CONFIG_DIR>/trilium-sync/config.json`, `<CLAUDE_CONFIG_DIR>/.claude.json` und `<CLAUDE_CONFIG_DIR>/.mcp.json`, danach in den Dateien der normalen Instanz.
- Zustand und Log liegen getrennt in `<CLAUDE_CONFIG_DIR>/trilium-sync/` (`state.json`, `sync.log`).
- Ist `<CLAUDE_CONFIG_DIR>/CLAUDE.md` eine Verknüpfung auf `~/.claude/CLAUDE.md`, gleicht diese Instanz sie nicht ab. Das erledigt die normale Instanz, und die Verknüpfung bleibt erhalten. Ist es eine eigene Datei, wird sie wie gewohnt mit „CLAUDE.md (global)“ abgeglichen.

Das Skript selbst bleibt in `~/.claude/trilium-sync/`. Die Hooks in `<CLAUDE_CONFIG_DIR>/settings.json` rufen dieselbe Datei auf wie die normale Instanz. Ohne `CLAUDE_CONFIG_DIR` ändert sich nichts.

```bash
CLAUDE_CONFIG_DIR=~/.claude-arbeit python3 ~/.claude/trilium-sync/trilium_claude_sync.py --check
```

Unter Windows (PowerShell) setzt man die Variable mit `$env:CLAUDE_CONFIG_DIR = "$HOME\.claude-arbeit"` vor dem Aufruf.

### 6. Mehrere Rechner aktuell halten

Wer Skript und Proxy zusätzlich als Code-Notizen in Trilium ablegt, bekommt Bescheid, sobald ein Rechner eine ältere Fassung hat. Dazu den Inhalt von `trilium_claude_sync.py` in eine Code-Notiz mit dem Label `#claudeSync=script` kopieren, den von `trilium-mcp-proxy.mjs` in eine mit `#claudeSync=proxy`. Weicht die Datei in `~/.claude/trilium-sync/` davon ab, meldet der Hook das beim Session-Start, und `--check` zeigt es ebenfalls an. Ersetzt wird nichts automatisch. Sonst könnte jeder, der in Trilium schreiben darf, Code auf allen Rechnern ausführen.

## Codex (ChatGPT)

Der MCP-Teil funktioniert mit Codex von OpenAI genauso, denn MCP ist ein offener Standard. Codex bindet HTTP-MCP-Server direkt ein, der Proxy ist dort nicht nötig. Die Vorlage `examples/codex-config.toml` gehört in `~/.codex/config.toml`, das Token liest Codex dann aus der Umgebungsvariable `TRILIUM_TOKEN`. Die Anweisungen aus `examples/CLAUDE.md-Vorlage.md` passen auch für Codex, dort heisst die Datei `~/.codex/AGENTS.md`.

Das Sync-Skript ist auf Claude Code zugeschnitten. Es kennt nur `~/.claude/CLAUDE.md` und Claudes Memory-Ordner. Codex hat eigene Memories (standardmässig aus), die Codex selbst erzeugt und die laut Dokumentation niemand von Hand bearbeiten soll. Die gleicht das Skript nicht ab.

## Sicherheit und Datenschutz

- Das ETAPI-Token gibt vollen Lese- und Schreibzugriff auf alle Notizen. Es gehört in kein Git-Repository, `config.json` steht deshalb in `.gitignore`. Unter Linux die Datei mit `chmod 600` schützen.
- Trilium fragt bei MCP-Aufrufen nicht nach. Ob Claude vor Änderungen fragt, regeln die Berechtigungen in Claude Code. Trilium kennzeichnet jedes Werkzeug als lesend, ergänzend oder ändernd, damit Claude das unterscheiden kann.
- Notizen mit dem Label `#excludeFromLlm` blendet Trilium für MCP aus. So lassen sich Bereiche abtrennen, die keine KI sehen soll.
- Was Claude aus Trilium liest, geht als Teil des Gesprächs an Anthropic (bei Codex an OpenAI). Das Sync-Skript selbst spricht nur mit deinem Trilium-Server.
- Über unverschlüsseltes HTTP nur im LAN oder im VPN verbinden.

## Fehlersuche

`--check` zeigt, woher das Skript Adresse und Token nimmt, ob der Server antwortet und wie viele Einträge im Eingang offen sind. Fehler aus den Hooks stehen in `~/.claude/trilium-sync/sync.log`, bei einer weiteren Instanz in `<CLAUDE_CONFIG_DIR>/trilium-sync/sync.log`.

HTTP 401 bedeutet, dass das Token falsch ist oder in Trilium gelöscht wurde. Der Proxy gibt das als Fehlermeldung an Claude weiter.

Trilium 0.108 antwortet beim Schreiben von Notizinhalten über die ETAPI gelegentlich mit HTTP 500. Das Skript versucht es dann ein zweites Mal.

Den Proxy von Hand testen (gibt die Liste der Trilium-Werkzeuge aus):

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | TRILIUM_URL=http://192.168.1.20:8080 TRILIUM_TOKEN=DEIN_ETAPI_TOKEN node ~/.claude/trilium-sync/trilium-mcp-proxy.mjs
```

## Mitwirkende

- [M0nkeynaut](https://github.com/M0nkeynaut): Idee, Anforderungen, Tests
- [Claudet](https://claude.ai) (Anthropic): Code und Dokumentation

## Lizenz

MIT, siehe [LICENSE](LICENSE).

## In English

Shared memory for Claude Code across several computers, stored in TriliumNext. `proxy/` connects stdio-only MCP clients to Trilium's built-in HTTP MCP server (Node.js, no dependencies). `sync/` keeps `~/.claude/CLAUDE.md` identical on all machines and uploads Claude's local memory files to an inbox note, where a Claude session merges them into your own folders (Python, standard library only). It honours `CLAUDE_CONFIG_DIR`, so a second Claude Code profile on the same machine uploads its memory files separately. Configure it with `TRILIUM_URL` and `TRILIUM_TOKEN` (an ETAPI token) and test with `python3 trilium_claude_sync.py --check`. The MCP part works with OpenAI Codex as well. Code comments and documentation are in German.
