import os
import secrets
import sqlite3
from contextlib import closing
from datetime import date
from html import escape
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("VERLEIH_DB", ROOT / "Verleihsystem_V3.sqlite")).resolve()
TOKEN = secrets.token_urlsafe(32)
ADMIN_CODE = secrets.token_urlsafe(12)
SESSIONS = set()
TODAY = "date('now','localtime')"
AVAILABLE = f"Verliehen='Nein' AND EoL_Datum >= {TODAY}"
TABS = {"frei": "Verfügbar", "woche": "Nächste 7 Tage", "spaet": "Überfällig", "suche": "Gerätesuche", "schueler": "Schülerübersicht"}
DETAIL = """SELECT g.*, u.Restwert, v.VerleihID, v.StartDatum, v.EndDatum,
                   s.Vorname, s.Nachname, s.SchuelerID
            FROM Geraete g JOIN Geraete_Uebersicht u USING(GeraetID)
            LEFT JOIN Verleih v USING(GeraetID) LEFT JOIN Schueler s USING(SchuelerID)
            WHERE g.GeraetID=?"""


def connect():
    db = sqlite3.connect(DATABASE.as_uri() + "?mode=rw", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def h(value):
    return escape(str(value), quote=True)


def link(params):
    return "/?" + escape(urlencode(params), quote=True)


def page(body, admin=False):
    if admin:
        access = f'<form method="post" action="/abmelden"><input type="hidden" name="token" value="{TOKEN}"><button>Verwaltung abmelden</button></form>'
    else:
        access = '<a class="login" href="/verwaltung">Verwaltung anmelden</a>' 
    return f"""<!doctype html><html lang="de"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Geräteverleih</title><link rel="stylesheet" href="/style.css">
    <header><div><a href="/">Geräteverleih</a>{access}</div></header>
    <main>{body}</main></html>"""


def listing(db, args):
    tab = args.get("tab", "frei")
    if tab not in TABS:
        raise ValueError("Unbekannte Übersicht.")
    query = args.get("q", "").strip()
    params = []
    form = ""
    if tab in ("frei", "suche"):
        source = "FROM Geraete"
        fields = "GeraetID, GeraeteName, Seriennummer, MACAdresse, EoL_Datum, Verliehen"
        columns = ["Gerät", "Seriennummer", "MAC-Adresse", "EoL", "Verliehen"]
        sort = "GeraeteName, GeraetID"
        if tab == "frei":
            source += " WHERE " + AVAILABLE
        else:
            form = f"""<form method="get" class="search"><input type="hidden" name="tab" value="suche">
            <label>Gerätename, Seriennummer oder MAC-Adresse
            <input name="q" value="{h(query)}" placeholder="z. B. ThinkPad" maxlength="160"></label>
            <button>Suchen</button></form>"""
            if query:
                source += " WHERE " + " OR ".join(
                    f"instr(lower({col}), lower(?)) > 0" for col in ("GeraeteName","Seriennummer","MACAdresse"))
                params = [query] * 3
    elif tab == "schueler":
        source = "FROM Schueler"
        fields = "SchuelerID, Nachname, Vorname, Klassenstufe"
        sort = "Nachname, Vorname, SchuelerID"
        columns = ["Schüler-ID", "Nachname", "Vorname", "Klasse", "Ausgeliehene Geräte"]
        form = f"""<form class="search"><input type="hidden" name="tab" value="schueler">
        <label>Name oder Schüler-ID<input name="q" value="{h(query)}"></label><button>Suchen</button></form>"""
        if query:
            source += """ WHERE SchuelerID = ? OR instr(lower(Vorname || ' ' || Nachname),lower(?)) > 0
                          OR instr(lower(Nachname || ' ' || Vorname),lower(?)) > 0"""
            params = [query, query, query]
    else:
        view = "Rueckgaben_Naechste_7_Tage" if tab == "woche" else "Ueberfaellige_Ausleihen"
        source = f"FROM {view} a JOIN Geraete g ON g.Seriennummer=a.Seriennummer"
        fields = "g.GeraetID, a.GeraeteName, a.Seriennummer, a.Vorname || ' ' || a.Nachname, a.Faellig_am"
        columns = ["Gerät", "Seriennummer", "Ausgeliehen an", "Fällig am"]
        if tab == "spaet":
            fields += ", a.Tage_ueberfaellig"
            columns.append("Tage überfällig")
        sort = "a.Faellig_am, a.VerleihID"
    count = db.execute("SELECT COUNT(*) " + source, params).fetchone()[0]
    pages = max(1, (count + 24) // 25)
    num = min(pages, max(1, int(args.get("seite", 1))))
    rows = db.execute(f"SELECT {fields} {source} ORDER BY {sort} LIMIT 25 OFFSET ?", [*params, (num-1)*25])
    nav = "".join(f'<a class="{("active" if key==tab else "")}" href="{link({"tab":key})}">{title}</a>' for key,title in TABS.items())
    items = ""
    for row in rows:
        if tab == "schueler":
            loans = db.execute("""SELECT g.GeraetID, g.GeraeteName, g.Seriennummer FROM Verleih v
                                JOIN Geraete g USING(GeraetID) WHERE v.SchuelerID=?
                                ORDER BY g.GeraeteName, g.Seriennummer""", (row[0],))
            devices = "".join(f'<li><a href="/?id={i}">{h(name)} · {h(serial)}</a></li>' for i,name,serial in loans)
            summary = f'<ul class="devices">{devices}</ul>' if devices else "Keine Ausleihe"
            items += "<tr>" + "".join(f"<td>{h(v)}</td>" for v in row) + f"<td>{summary}</td></tr>"
            continue
        items += f'<tr><td><a href="/?id={row[0]}">{h(row[1])}</a></td>' + "".join(f"<td>{h(v)}</td>" for v in row[2:]) + "</tr>"
    pager = ""
    for n, label in [(num-1,"Zurück"), (num+1,"Weiter")]:
        if 1 <= n <= pages:
            pager += f'<a href="{link({"tab":tab,"q":query,"seite":n})}">{label}</a> '
    if pages > 1:
        pager += f"""<form class="jump"><input type="hidden" name="tab" value="{h(tab)}">
        <input type="hidden" name="q" value="{h(query)}"><label>Zur Seite
        <input name="seite" type="number" min="1" max="{pages}" value="{num}" required></label>
        <button>Springen</button></form>"""
    unit = "Schüler" if tab == "schueler" else "Geräte"
    total = format(count,",").replace(",",".")
    return f"""<nav>{nav}</nav><h1>{TABS[tab]}</h1>{form}<p>{total} {unit} · Seite {num} von {pages}</p>
    <div class="scroll"><table><thead><tr>{''.join('<th>'+v+'</th>' for v in columns)}</tr></thead>
    <tbody>{items}</tbody></table></div>{'' if count else '<p>Keine Treffer gefunden.</p>'}<footer>{pager}</footer>"""


def details(db, device, args, admin=False):
    r = db.execute(DETAIL,(device,)).fetchone()
    if not r:
        raise ValueError("Gerät nicht gefunden.")
    fields = [("Geräte-ID",device),("Seriennummer",r["Seriennummer"]),("MAC-Adresse",r["MACAdresse"]),
              ("Kaufdatum",r["Kaufdatum"]),("EoL",r["EoL_Datum"]),("Garantie",r["Garantiestatus"]),
              ("Einkaufspreis",r["Einkaufspreis"]),("Restwert",r["Restwert"]),("UVP",r["UVP"])]
    if r["VerleihID"]:
        fields.extend([("Ausgeliehen an",f'{r["Vorname"]} {r["Nachname"]} (ID {r["SchuelerID"]})'),
                       ("Ausgegeben am",r["StartDatum"]),("Fällig am",r["EndDatum"])])
    facts = "".join(f"<div><dt>{h(k)}</dt><dd>{h(format(v,'.2f').replace('.',',')+' €' if k in ('Einkaufspreis','Restwert','UVP') else v)}</dd></div>" for k,v in fields)
    hidden = f'<input type="hidden" name="token" value="{TOKEN}"><input type="hidden" name="id" value="{device}">'
    today = date.today().isoformat()
    if r["VerleihID"]:
        status = "Verliehen"
        form = f"""<form method="post" action="/rueckgabe">{hidden}
        <input type="hidden" name="verleih" value="{r['VerleihID']}"><span>Rückgabe von <strong>{h(r['Vorname'])} {h(r['Nachname'])}</strong> · Schüler-ID {r['SchuelerID']}</span> <button>Rückgabe bestätigen</button></form>"""
    elif r["EoL_Datum"] < today or r["Verliehen"] != "Nein":
        status = "Nicht ausleihbar"
        form = ""
    else:
        status = "Verfügbar"
        form = ""
    if status == "Verfügbar" and admin:
        students = db.execute("SELECT SchuelerID,Nachname,Vorname,Klassenstufe FROM Schueler ORDER BY Nachname,Vorname,SchuelerID")
        options = "".join(f'<option value="{i}">{h(n)}, {h(v)} · Klasse {k} · ID {i}</option>' for i,n,v,k in students)
        form = f"""<form class="loan" method="post" action="/ausleihe">{hidden}
        <label>Name oder Schüler-ID<input type="search" id="filter" placeholder="z. B. Meyer"></label>
        <label>Schüler oder Schülerin<select id="students" name="schueler" required><option value="">Bitte auswählen</option>{options}</select></label>
        <label>Rückgabetermin<input type="date" name="ende" min="{today}" max="{h(r['EoL_Datum'])}" required></label>
        <button>Gerät verleihen</button></form><script src="/filter.js"></script>"""
    if not admin:
        form = ""
    message = {"ausleihe":"Ausleihe gespeichert.", "rueckgabe":"Rückgabe gespeichert."}.get(args.get("erfolg"))
    return f"""<a href="/?tab=suche">← Gerätesuche</a><h1>{h(r['GeraeteName'])}</h1>
    <strong class="status">{status}</strong>{('<p role="status">'+message+'</p>') if message else ''}
    <dl>{facts}</dl>{form}"""


class Handler(BaseHTTPRequestHandler):
    def send_content(self, body, status=200, kind="text/html"):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind+"; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in (f"localhost:{port}",f"127.0.0.1:{port}")

    def session(self):
        cookies = SimpleCookie()
        cookies.load(self.headers.get("Cookie", ""))
        return cookies["session"].value if "session" in cookies else ""

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        target = urlsplit(self.path)
        if target.path == "/verwaltung":
            form = f'<h1>Verwaltung anmelden</h1><form class="loan" method="post" action="/anmelden"><input type="hidden" name="token" value="{TOKEN}"><label>Code aus dem Startfenster<input type="password" name="code" required></label><button>Anmelden</button></form>'
            return self.send_content(page(form))
        if target.path == "/filter.js":
            return self.send_content((ROOT/"filter.js").read_text(encoding="utf-8"),kind="application/javascript")
        if target.path == "/style.css":
            return self.send_content((ROOT/"style.css").read_text(encoding="utf-8"),kind="text/css")
        if target.path != "/":
            return self.send_error(404)
        args = dict((k,v[0]) for k,v in parse_qs(target.query).items())
        try:
            with closing(connect()) as db:
                admin = self.session() in SESSIONS
                body = details(db,int(args["id"]),args,admin) if "id" in args else listing(db,args)
            self.send_content(page(body,admin))
        except (ValueError, sqlite3.Error) as exc:
            self.send_content(page(h(exc)),400)

    def do_POST(self):
        if not self.valid_host():
            return self.send_error(403)
        if self.path not in ("/rueckgabe","/ausleihe","/anmelden","/abmelden"):
            return self.send_error(404)
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 4096:
                return self.send_error(400)
            data = {k:v[0] for k,v in parse_qs(self.rfile.read(length).decode()).items()}
            if not secrets.compare_digest(data.get("token","").encode(),TOKEN.encode()):
                return self.send_error(403)
            if self.path in ("/anmelden","/abmelden"):
                if self.path == "/anmelden":
                    if not secrets.compare_digest(data.get("code","").encode(), ADMIN_CODE.encode()):
                        return self.send_content(page('<p>Code ungültig. <a href="/verwaltung">Erneut versuchen</a></p>'),403)
                    session = secrets.token_urlsafe(32)
                    SESSIONS.add(session)
                    cookie = "session=" + session
                else:
                    SESSIONS.discard(self.session())
                    cookie = "session=; Max-Age=0"
                self.send_response(303)
                self.send_header("Set-Cookie",cookie+"; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Location","/")
                self.end_headers()
                return
            if self.session() not in SESSIONS:
                return self.send_error(403)
            device = int(data["id"])
            with closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if self.path == "/ausleihe":
                    end = date.fromisoformat(data["ende"]).isoformat()
                    db.execute("""INSERT INTO Verleih(SchuelerID,GeraetID,StartDatum,EndDatum)
                                  VALUES(?,?,date('now','localtime'),?)""",(int(data["schueler"]),device,end))
                else:
                    cur = db.execute("""UPDATE Geraete SET Verliehen='Nein' WHERE GeraetID=?
                        AND Verliehen='Ja' AND EXISTS(SELECT 1 FROM Verleih WHERE GeraetID=? AND VerleihID=?)""",
                        (device,device,int(data["verleih"])))
                    if cur.rowcount != 1:
                        raise ValueError("Diese Ausleihe ist nicht mehr aktuell.")
            self.send_response(303)
            self.send_header("Location",f"/?id={device}&erfolg={self.path[1:]}")
            self.end_headers()
        except (ValueError, KeyError, sqlite3.Error) as exc:
            self.send_content(page(f'<h1>Buchung fehlgeschlagen</h1><p>{h(exc)}</p><a href="/">Zur Übersicht</a>'),400)


if __name__ == "__main__":
    with closing(connect()) as db:
        db.execute("SELECT * FROM Rueckgaben_Naechste_7_Tage LIMIT 0")
    server = ThreadingHTTPServer(("127.0.0.1",8000),Handler)
    print("Geräteverleih: http://127.0.0.1:8000   |   Beenden: Strg+C",flush=True)
    print("Anmeldecode für die Verwaltung:", ADMIN_CODE, flush=True)
    server.serve_forever()
