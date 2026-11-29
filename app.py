import os
import re
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from PIL import Image

load_dotenv("config.env")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "az,en;q=0.9"
}

def get_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY tapılmadı. Zəhmət olmasa config.env faylını yoxlayın.")
    return genai.Client(api_key=api_key)

def parse_car_query(car_query: str):
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", car_query)
    target_year = int(year_match.group(1)) if year_match else None
    model_name = re.sub(r"\b(19\d{2}|20\d{2})\b", "", car_query).strip()
    return model_name, target_year

def scrape_turbo_az(car_query: str):
    corrected_car = car_query
    try:
        client = get_gemini_client()
        prompt = (
            f"Aşağıdakı avtomobil adındakı hərf və ya yazılış səhvlərini düzəlt və mətni rəsmi 'Marka Model İl' formatına çevir: '{car_query}'. "
            "Əgər il daxil edilməyibsə, yalnız 'Marka Model' formatında ver. "
            "Cavab olaraq yalnız və yalnız düzəldilmiş adı yaz, başqa heç bir söz, izah və durğu işarəsi əlavə etmə."
        )
        resp = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=prompt
        )
        if resp.text:
            corrected_car = resp.text.strip()
    except Exception:
        corrected_car = car_query

    model_name, target_year = parse_car_query(corrected_car)
    base_url = "/".join(["https://turbo.az", "autos"])
    
    params = {"q[keywords]": model_name}
    if target_year:
        params["q[year_from]"] = str(target_year - 1)
        params["q[year_to]"] = str(target_year + 1)

    response = requests.get(base_url, params=params, headers=HEADERS, timeout=15)
    soup = BeautifulSoup(response.text, "html.parser")

    ads = []
    prices_azn = []
    keywords = [w.lower() for w in model_name.split() if len(w) > 1]

    for item in soup.select(".products-i"):
        name_el = item.select_one(".products-i__name")
        price_el = item.select_one(".products-i__price")
        attr_el = item.select_one(".products-i__attributes")
        link_el = item.select_one("a.products-i__link")
        img_el = item.select_one(".products-i__top img")

        if not (name_el and price_el):
            continue

        title = name_el.get_text(strip=True)
        attrs = attr_el.get_text(strip=True) if attr_el else ""

        if not all(k in title.lower() for k in keywords):
            continue

        if target_year:
            ad_year_match = re.search(r"\b(19\d{2}|20\d{2})\b", attrs)
            if ad_year_match:
                ad_year = int(ad_year_match.group(1))
                if abs(ad_year - target_year) > 2:
                    continue

        price_text = price_el.get_text(strip=True)
        href = link_el["href"] if link_el and link_el.has_attr("href") else ""
        link = "https://turbo.az" + href if href.startswith("/") else response.url
        img_url = img_el["src"] if img_el and img_el.has_attr("src") else ""

        digits = re.sub(r"[^\d]", "", price_text)
        if digits:
            val = int(digits)
            if "$" in price_text or "USD" in price_text:
                val = int(val * 1.7)
            prices_azn.append(val)

        ads.append({
            "title": title,
            "price": price_text,
            "details": attrs,
            "link": link,
            "image": img_url
        })

        if len(ads) >= 12:
            break

    avg_price = int(sum(prices_azn) / len(prices_azn)) if prices_azn else 0
    min_price = min(prices_azn) if prices_azn else 0
    max_price = max(prices_azn) if prices_azn else 0

    return {
        "car": car_query,
        "corrected_car": corrected_car,
        "average_price_azn": avg_price,
        "min_price_azn": min_price,
        "max_price_azn": max_price,
        "ads": ads,
        "search_url": response.url
    }

def identify_car_from_image(image_path: str) -> str:
    client = get_gemini_client()
    with Image.open(image_path) as img:
        prompt = (
            "Bu şəkildəki avtomobili analiz et. "
            "Yalnız bu formatda cavab ver: Marka Model İl (Məsələn: Hyundai Elantra 2018). "
            "Başqa heç bir söz yazma."
        )
        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=[img, prompt]
        )
    return (response.text or "").strip()

if __name__ == "__main__":
    res = scrape_turbo_az("Hunday Elntra 2018")
    print(f"🔗 Sorğu URL: {res['search_url']}")
    print(f"🚗 Axtarılan: {res['car']} | Düzəldilmiş ad: {res['corrected_car']} | Tapılan dəqiq elan: {len(res['ads'])}")
    print(f"💰 Orta bazar qiyməti: ~{res['average_price_azn']:,} AZN (Min: {res['min_price_azn']:,} - Maks: {res['max_price_azn']:,})".replace(",", " "))
    for idx, ad in enumerate(res["ads"][:6], 1):
        print(f"{idx}. {ad['title']} | {ad['details']} | {ad['price']}")