#!/usr/bin/env python3
"""
Synchronise les vidéos "recette" d'Instagram vers le site.

- Lit toutes les publications du compte via l'API Instagram (jeton IG_ACCESS_TOKEN).
- Garde les vidéos/Reels dont la légende contient un des hashtags de site.config.json
  (#recette, #recettefacile, #recetterapide… accents et majuscules ignorés).
- Extrait titre, description, ingrédients, étapes et durée depuis la légende.
- Télécharge les miniatures dans assets/recettes/ (les liens Instagram expirent).
- Écrit data/recettes.json, lu par le site.

Aucune dépendance : Python 3.9+ standard.
Test local sans jeton :  python scripts/sync_instagram.py --from-file exemple.json
"""
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "site.config.json").read_text(encoding="utf-8"))
DATA_FILE = ROOT / "data" / "recettes.json"
IMG_DIR = ROOT / "assets" / "recettes"
API = "https://graph.instagram.com"
FIELDS = "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp"

HASHTAG_RE = re.compile(r"#([^\s#.,;:!?()\[\]\"'«»]+)")
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍⃣←-⇿⌀-⏿]+"
)
BULLET_RE = re.compile(r"^\s*(?:[-–—•*·▪►✔✓→>]+|\d+\s*[.)/-]|\d+️⃣|[\U0001F000-\U0001FAFF☀-➿️]+)\s*")
ING_HEAD = re.compile(r"^ingr[ée]dients?\b", re.I)
STEP_HEAD = re.compile(r"^(pr[ée]paration|[ée]tapes?|instructions?|m[ée]thode|d[ée]roul[ée]|r[ée]alisation)\b", re.I)
DUREE_RE = re.compile(r"(\d+\s?(?:h\s?\d*|heures?|min(?:utes?)?))\b", re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


WANTED = {norm(h.lstrip("#").replace(" ", "")) for h in CONFIG["hashtags"]}


def hashtags(caption: str):
    return [t for t in HASHTAG_RE.findall(caption or "")]


def strip_deco(line: str) -> str:
    line = HASHTAG_RE.sub("", line)
    line = EMOJI_RE.sub(" ", line)
    return re.sub(r"\s+", " ", line).strip(" :-–—|")


def parse_caption(caption: str):
    lines = [l.strip() for l in (caption or "").splitlines()]
    titre, desc, ing, steps = "", [], [], []
    section = None
    for raw in lines:
        clean = strip_deco(raw)
        if not clean:
            continue
        head = clean.rstrip(" :").strip()
        if ING_HEAD.match(head) and (len(head) <= 40 or ":" in head[:25]):
            section = "ing"
            rest = re.sub(r"^ingr[ée]dients?\s*(\([^)]*\))?\s*:?\s*", "", clean, flags=re.I)
            if rest and len(rest) > 2:
                # "Ingrédients : a, b, c" sur une seule ligne
                ing.extend(p.strip() for p in re.split(r"\s*[,;]\s*", rest) if p.strip())
            continue
        if DUREE_RE.fullmatch(clean.replace("Temps", "").replace("temps", "").strip(" :")):
            continue  # ligne de durée seule (affichée à part)
        if len(head) <= 40 and STEP_HEAD.match(head):
            section = "steps"
            continue
        if not titre:
            titre = clean
            continue
        item = strip_deco(BULLET_RE.sub("", raw)) or clean
        if section == "ing":
            ing.append(item)
        elif section == "steps":
            steps.append(item)
        else:
            desc.append(clean)
    m = DUREE_RE.search(caption or "")
    duree = re.sub(r"\s+", " ", m.group(1)).replace("minutes", "min").replace("minute", "min") if m else ""
    if len(titre) > 90:
        titre = titre[:87].rsplit(" ", 1)[0] + "…"
    return titre, desc, ing, steps, duree


def api_get(url: str):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_all_media(token: str):
    url = f"{API}/me/media?" + urllib.parse.urlencode({"fields": FIELDS, "limit": 50, "access_token": token})
    items = []
    while url:
        page = api_get(url)
        items.extend(page.get("data", []))
        url = page.get("paging", {}).get("next")
    return items


def refresh_token(token: str):
    """Prolonge le jeton de 60 jours. Écrit le nouveau jeton dans NEW_TOKEN_FILE s'il change."""
    out = os.environ.get("NEW_TOKEN_FILE")
    try:
        res = api_get(f"{API}/refresh_access_token?" + urllib.parse.urlencode(
            {"grant_type": "ig_refresh_token", "access_token": token}))
    except urllib.error.HTTPError as e:
        print(f"Renouvellement du jeton ignoré ({e.code}).")
        return
    new = res.get("access_token")
    days = int(res.get("expires_in", 0)) // 86400
    print(f"Jeton renouvelé, valable {days} jours.")
    if new and new != token and out:
        print(f"::add-mask::{new}")
        Path(out).write_text(new, encoding="utf-8")


def download(url: str, dest: Path):
    if dest.exists() or not url:
        return dest.exists()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            dest.write_bytes(r.read())
        return True
    except Exception as e:  # miniature manquante : on garde la recette quand même
        print(f"  miniature non téléchargée pour {dest.stem}: {e}")
        return False


def build(items):
    accepted = set(CONFIG.get("typesAcceptes", ["VIDEO"]))
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    recettes = []
    for it in items:
        cap = it.get("caption") or ""
        tags = hashtags(cap)
        if it.get("media_type") not in accepted:
            continue
        if not any(norm(t) in WANTED for t in tags):
            continue
        titre, desc, ing, steps, duree = parse_caption(cap)
        date = it.get("timestamp", "")
        if not titre:
            titre = "Recette du " + date[:10]
        img_path = IMG_DIR / f"{it['id']}.jpg"
        has_img = download(it.get("thumbnail_url") or it.get("media_url"), img_path)
        recettes.append({
            "id": it["id"],
            "titre": titre,
            "date": date,
            "duree": duree,
            "description": desc,
            "ingredients": ing,
            "etapes": steps,
            "tags": sorted({t for t in tags}, key=str.lower),
            "image": f"assets/recettes/{img_path.name}" if has_img else None,
            "lien": it.get("permalink"),
        })
        print(f"  ✓ {titre}")
    # Supprime les miniatures des publications retirées
    keep = {f"{r['id']}.jpg" for r in recettes}
    for f in IMG_DIR.glob("*.jpg"):
        if f.name not in keep:
            f.unlink()
    recettes.sort(key=lambda r: r["date"], reverse=True)
    return recettes


def main():
    if "--from-file" in sys.argv:
        items = json.loads(Path(sys.argv[sys.argv.index("--from-file") + 1]).read_text(encoding="utf-8"))
        demo = True
    else:
        token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
        if not token:
            sys.exit("IG_ACCESS_TOKEN manquant : ajoutez-le dans les secrets du dépôt GitHub.")
        if datetime.now(timezone.utc).hour == 3 or os.environ.get("FORCE_REFRESH"):
            refresh_token(token)
        try:
            items = fetch_all_media(token)
        except urllib.error.HTTPError as e:
            sys.exit(f"Erreur API Instagram {e.code}: {e.read().decode('utf-8', 'replace')}")
        demo = False

    print(f"{len(items)} publications lues, filtrage des recettes…")
    recettes = build(items)

    old = json.loads(DATA_FILE.read_text(encoding="utf-8")) if DATA_FILE.exists() else {}
    if old.get("recettes") == recettes and not old.get("demo") and not demo:
        print("Aucun changement.")
        return
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"misAJour": datetime.now(timezone.utc).isoformat(timespec="seconds"), "recettes": recettes}
    if demo:
        payload["demo"] = True
    DATA_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(recettes)} recettes publiées sur le site.")


if __name__ == "__main__":
    main()
