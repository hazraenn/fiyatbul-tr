"""
FiyatBul TR — Yasal / İzinli XML & JSON Feed Tabanlı Fiyat Toplama API İskeleti
==============================================================================
- İzinsiz web scraping (bot/kazıma) YAPMAZ.
- Yalnızca sizin başvuruyla onay aldığınız mağaza veya affiliate (gelir ortaklığı)
  XML/JSON ürün beslemelerini (feed) okur.
- FiyatBul TR arayüzünün beklediği JSON formatıyla doğrudan uyumludur.

Kurulum:
    pip install fastapi uvicorn httpx
Çalıştırma:
    uvicorn fiyatbul_backend:app --reload --port 8000
"""

from __future__ import annotations

import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

DB_PATH = Path("fiyatbul.db")

# ---------------------------------------------------------------------------
# 1. İZİNLİ FEED LİSTESİ (Kendi onaylı XML / JSON bağlantılarınızı ekleyin)
# ---------------------------------------------------------------------------
# Not: `enabled: False` olan örnek satırlar ağ isteği atmaz.
# Mağazadan veya affiliate ağından (Amazon Associates, Hepsiburada İş Ortağım,
# Trendyol/n11 partner ağları, Ticimax/Ideasoft XML bayiliği vb.) yazılı izinle
# aldığınız URL'yi girip `enabled: True` yapın.
AUTHORIZED_FEEDS: list[dict[str, Any]] = [
    {
        "id": "ornek-magaza-xml",
        "store_name": "Örnek Yetkili Mağaza",
        "domain": "ornek-magaza.com.tr",
        "format": "xml",  # "xml" veya "json"
        "url": "https://ornek-magaza.com.tr/urun-feed.xml",
        "permission_note": "Yazılı XML feed izni / Affiliate sözleşmesi tarihi buraya",
        "enabled": False,
    },
    {
        "id": "ornek-affiliate-json",
        "store_name": "Örnek Affiliate Ağı",
        "domain": "ornek-partner.com",
        "format": "json",
        "url": "https://ornek-partner.com/api/products.json",
        "permission_note": "Affiliate API anahtarı ile yetkili erişim",
        "enabled": False,
    },
]

# Bilinen güvenilir alan adları (ekstra güvenlik kontrolü için)
TRUSTED_DOMAINS = {
    "amazon.com.tr",
    "hepsiburada.com",
    "trendyol.com",
    "n11.com",
    "pazarama.com",
    "idefix.com",
    "pttavm.com",
    "teknosa.com",
    "mediamarkt.com.tr",
    "vatanbilgisayar.com",
    "turkcell.com.tr",
    "dyson.com.tr",
    "beymen.com",
    "koctas.com.tr",
    "a101.com.tr",
    "evkur.com.tr",
    "akakce.com",
    "cimri.com",
}

app = FastAPI(title="FiyatBul TR — Yasal Feed API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Yayına alırken kendi alan adınızla sınırlandırın.
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# 2. VERİTABANI KURULUMU (SQLite)
# ---------------------------------------------------------------------------
def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                product_key TEXT PRIMARY KEY,
                ean TEXT,
                name TEXT NOT NULL,
                brand TEXT DEFAULT 'Diğer',
                category TEXT DEFAULT 'Diğer',
                image_url TEXT DEFAULT '',
                specs TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_key TEXT NOT NULL,
                feed_id TEXT NOT NULL,
                store TEXT NOT NULL,
                seller TEXT DEFAULT '',
                price REAL NOT NULL,
                shipping TEXT DEFAULT 'Mağazada kontrol edin',
                url TEXT NOT NULL,
                same_day INTEGER DEFAULT 0,
                free_shipping INTEGER DEFAULT 0,
                installment INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL,
                UNIQUE(product_key, feed_id, seller),
                FOREIGN KEY(product_key) REFERENCES products(product_key)
            );

            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_key TEXT NOT NULL,
                recorded_date TEXT NOT NULL,
                min_price REAL NOT NULL,
                UNIQUE(product_key, recorded_date),
                FOREIGN KEY(product_key) REFERENCES products(product_key)
            );
            """
        )


def normalize_tr(text: str) -> str:
    s = (text or "").lower()
    tr_map = str.maketrans("ığüşöç", "igusoc")
    return re.sub(r"\s+", " ", s.translate(tr_map)).strip()


def make_product_key(item: dict[str, Any]) -> str:
    """Önce barkod (EAN/GTIN), yoksa normalize edilmiş marka+ad ile eşleştirir."""
    ean = re.sub(r"\D", "", str(item.get("ean") or ""))
    if len(ean) >= 8:
        return f"ean:{ean}"
    raw = f"{item.get('brand', '')} {item.get('name', '')}"
    slug = re.sub(r"[^a-z0-9]+", "-", normalize_tr(raw)).strip("-")
    return f"slug:{slug[:80]}"


# ---------------------------------------------------------------------------
# 3. XML / JSON PARSER (Yaygın Türkiye e-ticaret XML şemalarına uyumlu)
# ---------------------------------------------------------------------------
def parse_xml_feed(xml_text: str, store_name: str) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []
    # Yaygın etiketler: <Product>, <Urun>, <item>
    nodes = root.findall(".//Product") or root.findall(".//Urun") or root.findall(".//item")
    for node in nodes:
        def pick(*tags: str) -> str:
            for t in tags:
                el = node.find(t)
                if el is not None and el.text:
                    return el.text.strip()
            return ""

        name = pick("Name", "UrunAdi", "title", "ProductName")
        price_raw = pick("Price", "Fiyat", "price", "SalePrice").replace(".", "").replace(",", ".")
        url = pick("Url", "UrunLink", "link", "ProductUrl")
        if not name or not price_raw or not url:
            continue
        try:
            price = float(re.sub(r"[^\d.]", "", price_raw))
        except ValueError:
            continue

        items.append(
            {
                "ean": pick("EAN", "GTIN", "Barcode", "Barkod"),
                "name": name,
                "brand": pick("Brand", "Marka") or "Diğer",
                "category": pick("Category", "Kategori") or "Diğer",
                "image_url": pick("Image", "Resim", "image_link"),
                "specs": pick("Description", "KisaAciklama", "Specs")[:140],
                "store": store_name,
                "seller": pick("Seller", "Satici") or store_name,
                "price": price,
                "shipping": pick("Shipping", "Kargo") or "Mağazada kontrol edin",
                "url": url,
            }
        )
    return items


def upsert_items(feed_id: str, items: list[dict[str, Any]]) -> int:
    now_iso = datetime.now(timezone.utc).isoformat()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    count = 0
    touched_keys: set[str] = set()

    with get_conn() as conn:
        for item in items:
            pkey = make_product_key(item)
            touched_keys.add(pkey)
            conn.execute(
                """
                INSERT INTO products (product_key, ean, name, brand, category, image_url, specs, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_key) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    image_url = CASE WHEN products.image_url = '' THEN excluded.image_url ELSE products.image_url END
                """,
                (
                    pkey,
                    item.get("ean", ""),
                    item["name"],
                    item.get("brand", "Diğer"),
                    item.get("category", "Diğer"),
                    item.get("image_url", ""),
                    item.get("specs", ""),
                    now_iso,
                ),
            )
            ship = (item.get("shipping") or "").lower()
            conn.execute(
                """
                INSERT INTO offers (product_key, feed_id, store, seller, price, shipping, url, same_day, free_shipping, installment, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_key, feed_id, seller) DO UPDATE SET
                    price = excluded.price,
                    shipping = excluded.shipping,
                    url = excluded.url,
                    updated_at = excluded.updated_at
                """,
                (
                    pkey,
                    feed_id,
                    item["store"],
                    item.get("seller", item["store"]),
                    float(item["price"]),
                    item.get("shipping", "Mağazada kontrol edin"),
                    item["url"],
                    1 if "aynı gün" in ship else 0,
                    1 if "ücretsiz" in ship else 0,
                    1 if "taksit" in ship else 0,
                    now_iso,
                ),
            )
            count += 1

        # Her ürün için o günün en düşük fiyatını tarihçeye kaydet
        for pkey in touched_keys:
            row = conn.execute(
                "SELECT MIN(price) AS min_p FROM offers WHERE product_key = ?", (pkey,)
            ).fetchone()
            if row and row["min_p"] is not None:
                conn.execute(
                    """
                    INSERT INTO price_history (product_key, recorded_date, min_price)
                    VALUES (?, ?, ?)
                    ON CONFLICT(product_key, recorded_date) DO UPDATE SET
                        min_price = MIN(price_history.min_price, excluded.min_price)
                    """,
                    (pkey, today, float(row["min_p"])),
                )
    return count


# ---------------------------------------------------------------------------
# 4. API ENDPOINT'LERİ
# ---------------------------------------------------------------------------
@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "mode": "authorized-feeds-only",
        "enabled_feeds": sum(1 for f in AUTHORIZED_FEEDS if f["enabled"]),
    }


@app.post("/api/sync")
async def sync_authorized_feeds() -> dict[str, Any]:
    """Yalnızca enabled=True olan izinli XML/JSON feed'lerini senkronize eder."""
    results = []
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        for feed in AUTHORIZED_FEEDS:
            if not feed.get("enabled"):
                results.append({"feed": feed["id"], "status": "skipped", "reason": "enabled=False"})
                continue
            try:
                resp = await client.get(feed["url"])
                resp.raise_for_status()
                if feed["format"] == "xml":
                    items = parse_xml_feed(resp.text, feed["store_name"])
                else:
                    data = resp.json()
                    items = data if isinstance(data, list) else data.get("products", [])
                saved = upsert_items(feed["id"], items)
                results.append({"feed": feed["id"], "status": "ok", "saved_offers": saved})
            except Exception as exc:
                results.append({"feed": feed["id"], "status": "error", "error": str(exc)})
    return {"synced_at": datetime.now(timezone.utc).isoformat(), "results": results}


@app.get("/api/products")
def list_products(
    q: str = Query("", description="Ürün, marka veya kategori araması"),
    category: str = Query("Tümü"),
    sort: str = Query("price_asc", pattern="^(price_asc|price_desc|offers_desc)$"),
) -> dict[str, Any]:
    q_tokens = normalize_tr(q).split() if q.strip() else []
    out: list[dict[str, Any]] = []

    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM products").fetchall()
        for p in rows:
            if category != "Tümü" and p["category"] != category:
                continue
            hay = normalize_tr(f"{p['name']} {p['brand']} {p['category']} {p['specs']}")
            if not all(tok in hay for tok in q_tokens):
                continue

            offers = [
                dict(o)
                for o in conn.execute(
                    "SELECT store, seller, price, shipping, url, same_day, free_shipping, installment FROM offers WHERE product_key = ? ORDER BY price ASC",
                    (p["product_key"],),
                ).fetchall()
            ]
            if not offers:
                continue

            history = [
                {"date": h["recorded_date"], "price": h["min_price"]}
                for h in conn.execute(
                    "SELECT recorded_date, min_price FROM price_history WHERE product_key = ? ORDER BY recorded_date ASC",
                    (p["product_key"],),
                ).fetchall()
            ]

            out.append(
                {
                    "id": p["product_key"],
                    "name": p["name"],
                    "shortName": p["name"][:36],
                    "brand": p["brand"],
                    "category": p["category"],
                    "image": p["image_url"],
                    "specs": p["specs"],
                    "sourceNote": "İzinli XML/JSON Feed",
                    "offers": offers,
                    "history": history,
                }
            )

    if sort == "price_asc":
        out.sort(key=lambda x: x["offers"][0]["price"])
    elif sort == "price_desc":
        out.sort(key=lambda x: x["offers"][0]["price"], reverse=True)
    elif sort == "offers_desc":
        out.sort(key=lambda x: len(x["offers"]), reverse=True)

    return {"count": len(out), "products": out}


@app.get("/api/export/frontend")
def export_for_frontend() -> list[dict[str, Any]]:
    """fiyatbul_tr.html -> 'Veri Ekle -> JSON İçe Aktar' alanına uyumlu düz JSON listesi."""
    flat = []
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.name, p.brand, p.category, o.store, o.price, o.shipping
            FROM offers o
            JOIN products p ON p.product_key = o.product_key
            ORDER BY o.price ASC
            """
        ).fetchall()
        for r in rows:
            flat.append(dict(r))
    return flat


@app.get("/api/stores/verify")
def verify_store(url: str = Query(..., description="Kontrol edilecek site adresi")) -> dict[str, Any]:
    candidate = url.strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="URL boş olamaz.")
    if not re.match(r"^https?://", candidate, re.I):
        candidate = "https://" + candidate
    parsed = urlparse(candidate)
    host = parsed.hostname.lower().removeprefix("www.") if parsed.hostname else ""
    if not host:
        raise HTTPException(status_code=400, detail="Geçersiz alan adı.")
    trusted = any(host == d or host.endswith("." + d) for d in TRUSTED_DOMAINS)
    return {
        "hostname": host,
        "https": parsed.scheme == "https",
        "in_trusted_list": trusted,
        "etbis_lookup_url": f"https://etbis.ticaret.gov.tr/tr/Home/SearchSiteResult?siteId={host}",
    }
