#!/usr/bin/env python3
"""
Le classifiche Top 10 della settimana per Lorenz IPTV.

Gira su GitHub una volta a settimana (vedi .github/workflows/settimanale.yml):
1. chiede a Streaming Availability API (Movie of the Night) i 10 film e le
   10 serie piu' visti in ogni paese delle bandiere dell'app;
2. chiede a Wikidata come si chiama ogni titolo nella lingua di quel paese
   (l'API da' i titoli solo in inglese e in lingua originale, le liste li
   hanno spesso tradotti: «Pride and Prejudice» → «Orgoglio e pregiudizio»);
3. scrive classifiche.tsv, l'unico file che l'app scarica.

Le richieste all'API sono sempre le stesse, 22 a settimana, qualunque sia il
numero di utenti dell'app. La chiave sta nei segreti del repository (API_KEY),
mai qui dentro. Anche il servizio da cui prendere le classifiche e' una
variabile del repository (SERVIZIO), non scritto nel codice.

Se una richiesta non va, per quel paese restano le righe della settimana prima.

Solo libreria standard di Python: niente da installare.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date

API = "https://api.movieofthenight.com/v4/shows/top"
WIKIDATA = "https://query.wikidata.org/sparql"
FILE = "classifiche.tsv"
AGENTE = "classifiche-settimanali/1.0 (GitHub Actions; python-urllib)"

# Paese della classifica → lingue in cui cercare il titolo su Wikidata.
# Il russo non c'e': in Russia il servizio non esiste.
PAESI = {
    "it": ["it"],
    "gb": ["en"],
    "es": ["es"],
    "fr": ["fr"],
    "de": ["de"],
    "rs": ["sr", "sr-el"],
    "pk": ["ur"],
    "in": ["hi"],
    "vn": ["vi"],
    "sa": ["ar"],
    "tw": ["zh-tw", "zh-hant", "zh"],
}
TIPI = {"film": "movie", "serie": "series"}


def pulito(testo):
    """Niente TAB o a capo dentro un campo: romperebbero il file."""
    return " ".join(str(testo).split())


def chiedi_top(chiave, servizio, paese, tipo):
    query = urllib.parse.urlencode(
        {"country": paese, "service": servizio, "show_type": TIPI[tipo]}
    )
    richiesta = urllib.request.Request(
        API + "?" + query,
        headers={"X-API-Key": chiave, "Accept": "application/json", "User-Agent": AGENTE},
    )
    with urllib.request.urlopen(richiesta, timeout=30) as r:
        return json.load(r)[:10]


def nomi_wikidata(codici_imdb, lingue):
    """{codice IMDb: {lingua: nome}} per tutti i codici, con una richiesta sola."""
    if not codici_imdb:
        return {}
    valori = " ".join('"%s"' % c for c in sorted(codici_imdb))
    filtro = ", ".join('"%s"' % l for l in sorted(lingue))
    sparql = (
        "SELECT ?imdb ?nome (LANG(?nome) AS ?lingua) WHERE { "
        "VALUES ?imdb { %s } ?item wdt:P345 ?imdb . ?item rdfs:label ?nome . "
        "FILTER(LANG(?nome) IN (%s)) }" % (valori, filtro)
    )
    richiesta = urllib.request.Request(
        WIKIDATA,
        data=urllib.parse.urlencode({"query": sparql}).encode(),
        headers={"Accept": "application/sparql-results+json", "User-Agent": AGENTE},
    )
    with urllib.request.urlopen(richiesta, timeout=60) as r:
        dati = json.load(r)
    out = {}
    for riga in dati["results"]["bindings"]:
        out.setdefault(riga["imdb"]["value"], {})[riga["lingua"]["value"]] = riga["nome"]["value"]
    return out


def righe_vecchie():
    """Le righe della settimana prima, per (paese, tipo)."""
    vecchie = {}
    if os.path.exists(FILE):
        with open(FILE, encoding="utf-8") as f:
            for riga in f:
                c = riga.rstrip("\n").split("\t")
                if len(c) >= 5 and not riga.startswith("#"):
                    vecchie.setdefault((c[0], c[1]), []).append(riga.rstrip("\n"))
    return vecchie


def main():
    chiave = os.environ.get("API_KEY")
    servizio = os.environ.get("SERVIZIO")
    if not chiave or not servizio:
        sys.exit("Mancano API_KEY (segreto) o SERVIZIO (variabile) nel repository.")

    # 1. Le classifiche, paese per paese.
    classifiche = {}
    errori = 0
    for paese in PAESI:
        for tipo in TIPI:
            try:
                classifiche[(paese, tipo)] = chiedi_top(chiave, servizio, paese, tipo)
            except Exception as e:  # una sola richiesta andata male non ferma le altre
                errori += 1
                print("%s %s: %s" % (paese, tipo, e), file=sys.stderr)
            time.sleep(1)

    # 2. I nomi tradotti, per tutti i titoli insieme.
    codici = {s.get("imdbId") for lista in classifiche.values() for s in lista if s.get("imdbId")}
    lingue = {l for ll in PAESI.values() for l in ll}
    try:
        tradotti = nomi_wikidata(codici, lingue)
    except Exception as e:  # senza traduzioni si va avanti coi nomi inglesi e originali
        print("Wikidata: %s" % e, file=sys.stderr)
        tradotti = {}

    # 3. Il file. Dove la richiesta non e' andata restano le righe vecchie.
    vecchie = righe_vecchie()
    righe = ["# classifiche %s" % date.today().isoformat()]
    for paese, lingue_paese in PAESI.items():
        for tipo in TIPI:
            lista = classifiche.get((paese, tipo))
            if not lista:
                righe.extend(vecchie.get((paese, tipo), []))
                continue
            for posizione, s in enumerate(lista, start=1):
                anno = s.get("releaseYear") or s.get("firstAirYear") or ""
                nomi = [s.get("title"), s.get("originalTitle")]
                per_lingua = tradotti.get(s.get("imdbId"), {})
                nomi += [per_lingua.get(l) for l in lingue_paese]
                visti, unici = set(), []
                for n in nomi:
                    if n and pulito(n) not in visti:
                        visti.add(pulito(n))
                        unici.append(pulito(n))
                if unici:
                    righe.append("\t".join([paese, tipo, str(posizione), str(anno)] + unici))

    with open(FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(righe) + "\n")
    print("Scritte %d righe, %d richieste fallite." % (len(righe) - 1, errori))
    # Tutte fallite: chiave sbagliata o servizio giu'. GitHub ti avvisa per email.
    if errori == len(PAESI) * len(TIPI):
        sys.exit(1)


if __name__ == "__main__":
    main()
