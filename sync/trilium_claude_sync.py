#!/usr/bin/env python3
"""Gleicht das Claude-Gedaechtnis eines Rechners mit Trilium (TriliumNext) ab.

- ~/.claude/CLAUDE.md  <->  Trilium-Notiz "CLAUDE.md (global)" (Claude/Sync)
  Hat sich nur eine Seite geaendert, wird die Aenderung uebernommen.
  Haben sich beide geaendert, landet die lokale Fassung in Claude/Sync/Eingang,
  lokal gilt danach die globale Fassung (eine Sicherung bleibt liegen).
- ~/.claude/projects/*/memory/*.md  ->  Claude/Sync/Eingang/"Gedaechtnis von <Rechner>"
  Eine Claude-Session fuehrt diese Eintraege in die eigenen Ordner zusammen
  und setzt danach das Label #merged.

Nur Standardbibliothek, laeuft unter Windows, Linux und macOS (Python 3.8+).

Weitere Claude-Instanz (CLAUDE_CONFIG_DIR):
  Ist CLAUDE_CONFIG_DIR gesetzt (z. B. ~/.claude-arbeit), gilt dieser Ordner statt
  ~/.claude. Die Memory-Dateien landen dann unter "Gedaechtnis von <Rechner> (<Profil>)",
  das Profil ist der Ordnername ohne ".claude-" (also "arbeit"). Zustand und Log liegen
  in <CLAUDE_CONFIG_DIR>/trilium-sync/. Ist <CLAUDE_CONFIG_DIR>/CLAUDE.md nur eine
  Verknuepfung auf ~/.claude/CLAUDE.md, gleicht sie diese Instanz nicht ab, das erledigt
  die Standardinstanz. Ohne CLAUDE_CONFIG_DIR ist alles wie gehabt.

Einstellungen (die erste gefundene Angabe gilt):
  1. Umgebungsvariablen TRILIUM_URL, TRILIUM_TOKEN, TRILIUM_ROOT_NOTE
     (TRILIUM_URL darf mehrere Adressen mit Komma getrennt enthalten)
  2. <Claude-Ordner>/trilium-sync/config.json mit "url", "token", "root_note"
  3. der MCP-Eintrag "trilium" in ~/.claude.json oder <Claude-Ordner>/.mcp.json
     (entweder "env" mit TRILIUM_URL/TRILIUM_TOKEN oder "url" mit Header "Authorization")
     Mit CLAUDE_CONFIG_DIR zuerst <CLAUDE_CONFIG_DIR>/.claude.json und .mcp.json,
     danach die Dateien der Standardinstanz.
Ohne root_note sucht das Skript eine Notiz mit dem Label #claudeSync=root
und legt sonst unter der Trilium-Wurzel eine Notiz "Claude" an.

Liegen in Trilium Code-Notizen mit #claudeSync=script bzw. #claudeSync=proxy,
meldet das Skript, wenn es selbst oder trilium-mcp-proxy.mjs im selben Ordner
davon abweicht. Ersetzt wird nichts automatisch.

Aufruf: python trilium_claude_sync.py [--check | --hook | --quiet]
  --check  nur Verbindung und Einstellungen pruefen, nichts schreiben
  --hook   fuer SessionStart: gibt nur Hinweise aus, die Claude sehen soll
  --quiet  keine Ausgabe (fuer SessionEnd)
"""
import datetime
import hashlib
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path.home()
DEFAULT_DIR = HOME / ".claude"


def claude_dir():
    """Claude-Ordner dieser Instanz: CLAUDE_CONFIG_DIR, sonst ~/.claude."""
    env = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(env).expanduser() if env else DEFAULT_DIR


def same_path(a, b):
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def profile_name(path):
    """Kurzname einer zusaetzlichen Instanz: ~/.claude-arbeit -> "arbeit"."""
    name = re.sub(r"^\.?claude[-_.]?", "", path.name, flags=re.IGNORECASE)
    return name or path.name.lstrip(".") or "profil"


CLAUDE_DIR = claude_dir()
IS_DEFAULT = same_path(CLAUDE_DIR, DEFAULT_DIR)
PROFILE = None if IS_DEFAULT else profile_name(CLAUDE_DIR)
CLAUDE_MD = CLAUDE_DIR / "CLAUDE.md"
STATE_DIR = CLAUDE_DIR / "trilium-sync"
STATE_FILE = STATE_DIR / "state.json"
CONFIG_FILE = STATE_DIR / "config.json"
LOG_FILE = STATE_DIR / "sync.log"
SCRIPT_FILE = Path(__file__).resolve()
PROXY_FILE = SCRIPT_FILE.with_name("trilium-mcp-proxy.mjs")
HOST = socket.gethostname()
# Unter diesem Namen erscheint die Instanz in Trilium. Die Schluessel der
# Standardinstanz bleiben unveraendert, damit vorhandene Notizen weiter passen.
SOURCE = HOST if IS_DEFAULT else f"{HOST} ({PROFILE})"
SOURCE_KEY = HOST if IS_DEFAULT else f"{HOST}@{PROFILE}"
LABEL = "claudeSync"


# ---------------------------------------------------------------------------
# Hilfsfunktionen

def log(msg):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"{stamp} {msg}\n")


def norm(text):
    return text.replace("\r\n", "\n")


def sha(text):
    return hashlib.sha256(norm(text).encode("utf-8")).hexdigest()


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_state():
    return read_json(STATE_FILE)


def save_state(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(norm(text))


# ---------------------------------------------------------------------------
# Einstellungen

def strip_bearer(value):
    value = (value or "").strip()
    return value.split(" ", 1)[1] if value.lower().startswith("bearer ") else value


def base_url(url):
    """Macht aus einer MCP-Adresse (.../mcp) die Server-Adresse."""
    return re.sub(r"/(mcp|sse)/?$", "", url.strip().rstrip("/"))


def unique(paths):
    seen, result = set(), []
    for p in paths:
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result


def config_files():
    """config.json dieser Instanz, danach die der Standardinstanz."""
    return unique([CONFIG_FILE, DEFAULT_DIR / "trilium-sync" / "config.json"])


def mcp_files():
    """Claude-Konfigurationsdateien, in denen der MCP-Eintrag stehen kann.

    Mit CLAUDE_CONFIG_DIR legt Claude Code seine .claude.json in diesem Ordner ab.
    Die Dateien der Standardinstanz dienen als Rueckfall, der Token ist derselbe.
    """
    paths = []
    if os.environ.get("CLAUDE_CONFIG_DIR", "").strip():
        paths += [CLAUDE_DIR / ".claude.json", CLAUDE_DIR / ".mcp.json"]
    paths += [HOME / ".claude.json", DEFAULT_DIR / ".mcp.json"]
    return unique(paths)


def mcp_entries():
    """Liefert die MCP-Eintraege "trilium" aus den Claude-Konfigurationsdateien."""
    for path in mcp_files():
        data = read_json(path)
        entry = (data.get("mcpServers") or {}).get("trilium")
        if entry:
            yield path, entry


def find_config():
    """Sucht Adresse(n), Token und Wurzelnotiz. Gibt auch die Herkunft zurueck."""
    urls, token, root, sources = [], None, None, []

    env_url = os.environ.get("TRILIUM_URL")
    env_token = os.environ.get("TRILIUM_TOKEN") or os.environ.get("TRILIUM_ETAPI_TOKEN")
    if env_url:
        urls += [base_url(u) for u in env_url.split(",") if u.strip()]
        sources.append("Adresse aus TRILIUM_URL")
    if env_token:
        token = strip_bearer(env_token)
        sources.append("Token aus Umgebungsvariable")
    root = os.environ.get("TRILIUM_ROOT_NOTE") or None

    for cfg_file in config_files():
        cfg = read_json(cfg_file)
        if not cfg:
            continue
        cfg_urls = cfg.get("url") or []
        if isinstance(cfg_urls, str):
            cfg_urls = [cfg_urls]
        if cfg_urls and not urls:
            urls += [base_url(u) for u in cfg_urls]
            sources.append(f"Adresse aus {cfg_file}")
        if cfg.get("token") and not token:
            token = strip_bearer(cfg["token"])
            sources.append(f"Token aus {cfg_file}")
        root = root or cfg.get("root_note") or None

    for path, entry in mcp_entries():
        env = entry.get("env") or {}
        url = env.get("TRILIUM_URL") or entry.get("url") or ""
        auth = env.get("TRILIUM_TOKEN") or (entry.get("headers") or {}).get("Authorization", "")
        if url and not urls:
            urls += [base_url(u) for u in url.split(",") if u.strip()]
            sources.append(f"Adresse aus MCP-Eintrag in {path}")
        if auth and "${" not in auth and not token:
            token = strip_bearer(auth)
            sources.append(f"Token aus MCP-Eintrag in {path}")

    seen, ordered = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            ordered.append(u)
    return token, ordered, root, sources


# ---------------------------------------------------------------------------
# Zugriff auf Trilium (ETAPI)

class Api:
    def __init__(self, base, token):
        self.base = base.rstrip("/") + "/etapi"
        self.token = token

    def req(self, method, path, body=None, raw=False, timeout=15):
        data, ctype = None, "application/json"
        if isinstance(body, str):
            data, ctype = body.encode("utf-8"), "text/plain; charset=utf-8"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
        r = urllib.request.Request(self.base + path, data=data, method=method,
                                   headers={"Authorization": self.token, "Content-Type": ctype})
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            txt = resp.read().decode("utf-8")
        if raw:
            return txt
        return json.loads(txt) if txt else None

    def search(self, query):
        q = urllib.parse.quote(query)
        return self.req("GET", f"/notes?search={q}&limit=500").get("results", [])

    def by_key(self, key):
        for n in self.search(f'#{LABEL}="{key}"'):
            for a in n.get("attributes", []):
                if a["name"] == LABEL and a["value"] == key:
                    return n
        return None

    def create(self, parent, title, content, key, ntype="code", mime="text/x-markdown"):
        body = {"parentNoteId": parent, "title": title, "type": ntype, "content": content}
        if ntype == "code":
            body["mime"] = mime
        note = self.req("POST", "/create-note", body)["note"]
        self.req("POST", "/attributes", {"noteId": note["noteId"], "type": "label",
                                         "name": LABEL, "value": key})
        return note

    def ensure(self, key, parent, title, content="", ntype="code", mime="text/x-markdown"):
        note = self.by_key(key)
        if note:
            return note, False
        return self.create(parent, title, content, key, ntype, mime), True

    def note(self, note_id):
        return self.req("GET", f"/notes/{urllib.parse.quote(note_id)}")

    def content(self, note_id):
        return self.req("GET", f"/notes/{note_id}/content", raw=True)

    def set_content(self, note_id, text):
        try:
            self.req("PUT", f"/notes/{note_id}/content", text)
        except urllib.error.HTTPError:
            # Trilium antwortet hier gelegentlich mit HTTP 500, ein zweiter Versuch klappt meist.
            self.req("PUT", f"/notes/{note_id}/content", text)

    def drop_label(self, note, name):
        for a in note.get("attributes", []):
            if a["name"] == name and a["noteId"] == note["noteId"]:
                self.req("DELETE", f"/attributes/{a['attributeId']}")


def connect(token, urls):
    if not token:
        raise RuntimeError("kein Trilium-Token gefunden (TRILIUM_TOKEN, config.json "
                           "oder MCP-Eintrag 'trilium')")
    if not urls:
        raise RuntimeError("keine Trilium-Adresse gefunden (TRILIUM_URL, config.json "
                           "oder MCP-Eintrag 'trilium')")
    errors = []
    for u in urls:
        api = Api(u, token)
        try:
            info = api.req("GET", "/app-info", timeout=5)
            return api, info
        except urllib.error.HTTPError as e:
            errors.append(f"{u}: HTTP {e.code}" + (" (Token pruefen)" if e.code == 401 else ""))
        except Exception as e:
            errors.append(f"{u}: {e}")
    raise RuntimeError("Trilium-Server nicht erreichbar: " + "; ".join(errors))


# ---------------------------------------------------------------------------
# Notizen in Trilium

def find_root(api, configured, create=True):
    """Findet die Wurzelnotiz "Claude" (oder legt sie an).

    Wird nur gebraucht, solange es den Ordner Sync noch nicht gibt.
    """
    if configured:
        return api.note(configured)
    for n in api.search(f'#{LABEL}="root"'):
        return n
    if not create:
        return None
    return api.create("root", "Claude", "<p>Gemeinsames Gedächtnis für Claude.</p>", "root",
                      ntype="text")


def structure(api, root_id):
    # Der Ordner Sync wird ueber sein Label gefunden, egal wo er liegt.
    sync = api.by_key("folder")
    if not sync:
        root = find_root(api, root_id)
        sync = api.create(root["noteId"], "Sync",
                          "<p>Abgleich von CLAUDE.md und Claude-Gedächtnis zwischen den Rechnern. "
                          "Wird vom Skript trilium_claude_sync.py gepflegt.</p>", "folder", ntype="text")
    inbox, _ = api.ensure("inbox", sync["noteId"], "Eingang", ntype="text",
                          content="<p>Hier landen lokale Gedächtnisse und CLAUDE.md-Konflikte der einzelnen "
                                  "Rechner. Claude führt sie in die eigenen Ordner bzw. in CLAUDE.md (global) "
                                  "zusammen und setzt danach das Label #merged.</p>")
    return sync, inbox


def claude_md_shared():
    """True, wenn CLAUDE.md dieser Instanz dieselbe Datei wie die der Standardinstanz ist.

    Dann gleicht nur die Standardinstanz ab. So wird CLAUDE.md nicht doppelt
    synchronisiert und die Verknuepfung bleibt unangetastet.
    """
    return not IS_DEFAULT and CLAUDE_MD.exists() and same_path(CLAUDE_MD, DEFAULT_DIR / "CLAUDE.md")


def sync_claude_md(api, sync, inbox, state, notes):
    if claude_md_shared():
        return
    local = norm(CLAUDE_MD.read_text(encoding="utf-8")) if CLAUDE_MD.exists() else None
    gnote, created = api.ensure("global", sync["noteId"], "CLAUDE.md (global)", content=local or "")
    if created:
        state["claude_md"] = sha(local or "")
        notes.append("CLAUDE.md als globale Fassung nach Trilium hochgeladen")
        return
    remote = norm(api.content(gnote["noteId"]))
    last = state.get("claude_md")
    lh, rh = (sha(local) if local is not None else None), sha(remote)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    if lh == rh:
        pass
    elif local is None or lh == last:
        if local is not None:
            write_text(CLAUDE_MD.with_name(f"CLAUDE.md.bak-{stamp}"), local)
        write_text(CLAUDE_MD, remote)
        notes.append("CLAUDE.md aus Trilium aktualisiert")
    elif rh == last:
        api.set_content(gnote["noteId"], local)
        notes.append("lokale Änderungen an CLAUDE.md nach Trilium übertragen")
    else:
        api.create(inbox["noteId"], f"CLAUDE.md von {SOURCE} ({stamp})", local,
                   f"conflict:{SOURCE_KEY}:{stamp}")
        write_text(CLAUDE_MD.with_name(f"CLAUDE.md.bak-{stamp}"), local)
        write_text(CLAUDE_MD, remote)
        notes.append(f"CLAUDE.md-Konflikt: lokale Fassung liegt in Claude/Sync/Eingang, "
                     f"lokal gilt jetzt die globale Fassung (Sicherung CLAUDE.md.bak-{stamp})")
    state["claude_md"] = sha(norm(CLAUDE_MD.read_text(encoding="utf-8")))


def short_project(name):
    """Kuerzt den Ordnernamen eines Claude-Projekts auf den Projektpfad."""
    name = re.sub(r"^[A-Za-z]--Users-[^-]+-", "", name)   # Windows: C--Users-<name>-
    name = re.sub(r"^-(home|Users)-[^-]+-", "", name)      # Linux/macOS: -home-<name>-
    return name[-60:] or "home"


def memory_files():
    return sorted((CLAUDE_DIR / "projects").glob("*/memory/*.md"))


def sync_memory(api, inbox, state, notes):
    files = memory_files()
    if not files:
        return
    hashes = state.setdefault("memory", {})
    host_note = None
    changed = 0
    for f in files:
        rel = f"{f.parent.parent.name}/{f.name}"
        text = norm(f.read_text(encoding="utf-8"))
        h = sha(text)
        if hashes.get(rel) == h:
            continue
        if host_note is None:
            host_note, _ = api.ensure(f"memhost:{SOURCE_KEY}", inbox["noteId"], f"Gedächtnis von {SOURCE}",
                                      ntype="text", content=f"<p>Lokale Memory-Dateien von {SOURCE}.</p>")
        key = f"mem:{SOURCE_KEY}:{rel}"
        note = api.by_key(key)
        if note:
            api.set_content(note["noteId"], text)
            api.drop_label(note, "merged")
        else:
            api.create(host_note["noteId"], f"{short_project(f.parent.parent.name)} / {f.name}", text, key)
        hashes[rel] = h
        changed += 1
    if changed:
        notes.append(f"{changed} Memory-Datei(en) nach Claude/Sync/Eingang übertragen")


def outdated_files(api):
    """Vergleicht Skript und Proxy mit der Referenzfassung in Trilium, falls es eine gibt.

    Die Referenz sind Code-Notizen mit den Labels #claudeSync=script und #claudeSync=proxy.
    Abweichungen werden nur gemeldet. Das Skript ersetzt sich nicht selbst, sonst koennte
    jeder mit Schreibzugriff auf Trilium Code auf allen Rechnern ausfuehren.
    """
    found = []
    for key, path in (("script", SCRIPT_FILE), ("proxy", PROXY_FILE)):
        note = api.by_key(key)
        if not note or not path.exists():
            continue
        local = norm(path.read_text(encoding="utf-8")).strip()
        remote = norm(api.content(note["noteId"])).strip()
        if local != remote:
            found.append(path.name)
    return found


def pending(api):
    count = 0
    for n in api.search(f"#{LABEL}"):
        names = {a["name"]: a["value"] for a in n.get("attributes", [])}
        if names.get(LABEL, "").startswith(("mem:", "conflict:")) and "merged" not in names:
            count += 1
    return count


# ---------------------------------------------------------------------------
# Programmablauf

def check():
    """Prueft Einstellungen und Verbindung, ohne etwas zu schreiben."""
    token, urls, root_id, sources = find_config()
    print(f"Rechnername:      {HOST}")
    print(f"Claude-Ordner:    {CLAUDE_DIR}" + ("" if IS_DEFAULT else f" (Profil '{PROFILE}')"))
    print(f"Adressen:         {', '.join(urls) or '(keine)'}")
    print(f"Token:            {'gefunden' if token else 'FEHLT'}")
    for s in sources:
        print(f"                  {s}")
    try:
        api, info = connect(token, urls)
    except RuntimeError as e:
        print(f"Verbindung:       FEHLER, {e}")
        return 1
    print(f"Verbindung:       {api.base} (Trilium {info.get('appVersion', '?')})")
    sync = api.by_key("folder")
    if sync:
        parent = sync.get("parentNoteIds", ["?"])[0]
        print(f"Ordner Sync:      vorhanden ({sync['noteId']}, liegt unter {parent})")
    else:
        try:
            root = find_root(api, root_id, create=False)
        except urllib.error.HTTPError as e:
            print(f"Wurzelnotiz:      FEHLER, {root_id} nicht lesbar (HTTP {e.code})")
            return 1
        if root:
            print(f"Ordner Sync:      wird beim ersten Abgleich unter "
                  f"'{root['title']}' ({root['noteId']}) angelegt")
        else:
            print("Ordner Sync:      wird beim ersten Abgleich unter einer neuen Notiz 'Claude' angelegt")
    if claude_md_shared():
        print("Lokale CLAUDE.md: Verknüpfung auf ~/.claude/CLAUDE.md, gleicht die Standardinstanz ab")
    else:
        print(f"Lokale CLAUDE.md: {'vorhanden' if CLAUDE_MD.exists() else 'keine'}")
    print(f"Memory-Dateien:   {len(memory_files())}")
    print(f"Offen im Eingang: {pending(api)}")
    outdated = outdated_files(api)
    if outdated:
        print(f"Referenzfassung:  weicht ab bei {', '.join(outdated)}")
    elif api.by_key("script") or api.by_key("proxy"):
        print("Referenzfassung:  lokale Dateien stimmen überein")
    return 0


def run(hook, quiet):
    notes = []
    try:
        token, urls, root_id, _ = find_config()
        api, _ = connect(token, urls)
        state = load_state()
        sync, inbox = structure(api, root_id)
        sync_claude_md(api, sync, inbox, state, notes)
        sync_memory(api, inbox, state, notes)
        save_state(state)
        open_items = pending(api)
        outdated = [] if quiet else outdated_files(api)
    except Exception as e:  # ein Hook darf die Session nie blockieren
        log(f"FEHLER: {e}")
        if not quiet:
            print(f"Trilium-Sync fehlgeschlagen: {e}")
        return 0
    for n in notes:
        log(n)
    if quiet:
        return 0
    if outdated:
        notes.append(f"{', '.join(outdated)} weicht von der Referenzfassung in Claude/Sync ab "
                     f"und sollte aktualisiert werden")
    if hook:
        if notes:
            print("Trilium-Sync: " + "; ".join(notes) + ".")
        if open_items:
            print(f"Trilium-Sync: {open_items} Eintrag/Einträge in Claude/Sync/Eingang warten aufs "
                  f"Zusammenführen (siehe CLAUDE.md, Abschnitt Zusammenführen).")
    else:
        print("\n".join(notes) or "Alles aktuell.")
        print(f"Offen im Eingang: {open_items}")
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    if "--check" in sys.argv:
        return check()
    return run(hook="--hook" in sys.argv, quiet="--quiet" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())
