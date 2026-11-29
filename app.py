import difflib
import os
import re
import time
import requests
import streamlit as st
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from PIL import Image

load_dotenv("config.env")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "az,en;q=0.9"
}

# HTTP Performansı üçün Session və Connection Pooling optimallaşdırılması
session = requests.Session()
session.headers.update(HEADERS)

CACHE = {}
MAKES_MODELS_CACHE = {}

POPULAR_CARS = [
    "Hyundai Elantra", "Hyundai Sonata", "Hyundai Tucson", "Hyundai Santa Fe", "Hyundai Accent",
    "Kia Sorento", "Kia Sportage", "Kia Optima", "Kia Rio", "Kia Cerato", "Kia K5",
    "Toyota Camry", "Toyota Prius", "Toyota Corolla", "Toyota Prado", "Toyota Land Cruiser",
    "BMW 530", "BMW 320", "BMW X5", "BMW 528", "BMW 730",
    "Mercedes E 200", "Mercedes C 180", "Mercedes E 220", "Mercedes S 500", "Mercedes G 63",
    "Chevrolet Cruze", "Chevrolet Aveo", "Chevrolet Malibu", "Chevrolet Captiva",
    "Ford Fusion", "Ford Focus", "Ford Mustang",
    "Lada Niva", "Lada Priora", "Lada 2107", "Lada Granta",
    "Nissan Sunny", "Nissan X-Trail", "Nissan Tiida",
    "Opel Astra", "Opel Vectra"
]

def load_turbo_options():
    """Turbo.az səhifəsindən marka (q_make) və model (q_model) ID-lərini dinamik çəkir və keşləyir."""
    if MAKES_MODELS_CACHE.get("data"):
        return MAKES_MODELS_CACHE["data"]

    makes = {}       # make_lower -> (make_id, make_canonical_name)
    models = {}      # (make_id, model_lower) -> model_id
    all_models = {}  # model_lower -> list of (make_id, model_id)

    try:
        resp = session.get("https://turbo.az/autos", timeout=5)
        soup = BeautifulSoup(resp.text, "lxml")
    except Exception:
        try:
            resp = session.get("https://turbo.az", timeout=5)
            soup = BeautifulSoup(resp.text, "html.parser")
        except Exception:
            soup = None

    if soup:
        # Markaları <select id="q_make"> və ya <select name="q[make][]"> teqindən çıxarırıq
        make_select = soup.find("select", id="q_make") or soup.find("select", attrs={"name": "q[make][]"})
        if make_select:
            for opt in make_select.find_all("option"):
                val = opt.get("value", "").strip()
                text = opt.get_text(strip=True)
                if val and val != "0" and text:
                    makes[text.lower()] = (val, text)

        # Modelləri <select id="q_model"> teqindən və atributlarından/optgroup-lardan çıxarırıq
        model_select = soup.find("select", id="q_model") or soup.find("select", attrs={"name": "q[model][]"})
        if model_select:
            current_make_id = None
            for child in model_select.children:
                if child.name == "optgroup":
                    current_make_id = child.get("data-id") or child.get("label")
                    opts = child.find_all("option")
                elif child.name == "option":
                    opts = [child]
                else:
                    continue

                for opt in opts:
                    val = opt.get("value", "").strip()
                    text = opt.get_text(strip=True)
                    m_id = (
                        opt.get("data-make") or 
                        opt.get("data-parent") or 
                        opt.get("data-make-id") or 
                        opt.get("parent-id") or 
                        current_make_id
                    )
                    if not m_id and opt.get("class"):
                        cls = " ".join(opt.get("class"))
                        m = re.search(r"(?:v|make|parent)[_-]?(\d+)", cls)
                        if m:
                            m_id = m.group(1)

                    if val and val != "0" and text:
                        text_lower = text.lower()
                        if m_id:
                            models[(str(m_id), text_lower)] = val
                        if text_lower not in all_models:
                            all_models[text_lower] = []
                        all_models[text_lower].append((str(m_id) if m_id else "", val))

    data = {
        "makes": makes,
        "models": models,
        "all_models": all_models
    }
    MAKES_MODELS_CACHE["data"] = data
    return data

def resolve_make_and_model_ids(query_str: str):
    """Verilmiş sorğudan Marka və Model ID-lərini tapır."""
    options = load_turbo_options()
    makes = options["makes"]
    models = options["models"]
    all_models = options["all_models"]

    q_lower = query_str.strip().lower()
    
    found_make_id = None
    found_make_name = None
    remaining_query = q_lower

    # Əvvəlcə Markanı müəyyən edirik (uzunluğa görə çeşidlənib)
    sorted_makes = sorted(makes.items(), key=lambda x: len(x[0]), reverse=True)
    for mk_lower, (mk_id, mk_canonical) in sorted_makes:
        if q_lower.startswith(mk_lower):
            found_make_id = mk_id
            found_make_name = mk_canonical
            remaining_query = q_lower[len(mk_lower):].strip()
            break

    found_model_id = None

    # Əgər Marka tapılıbsa, həmin markaya aid modeli axtarırıq
    if found_make_id and remaining_query:
        if (found_make_id, remaining_query) in models:
            found_model_id = models[(found_make_id, remaining_query)]
        else:
            make_models = {k[1]: v for k, v in models.items() if k[0] == found_make_id}
            if make_models:
                matches = difflib.get_close_matches(remaining_query, list(make_models.keys()), n=1, cutoff=0.5)
                if matches:
                    found_model_id = make_models[matches[0]]

    # Əgər Marka/Model hələ tapılmayıbsa, birbaşa model adı üzrə axtarırıq
    if not found_model_id and not found_make_id:
        if q_lower in all_models and all_models[q_lower]:
            found_make_id, found_model_id = all_models[q_lower][0]
        else:
            matches = difflib.get_close_matches(q_lower, list(all_models.keys()), n=1, cutoff=0.5)
            if matches and all_models[matches[0]]:
                found_make_id, found_model_id = all_models[matches[0]][0]

    return found_make_id, found_model_id

def parse_car_query(car_query: str):
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", car_query)
    target_year = int(year_match.group(1)) if year_match else None
    model_name = re.sub(r"\b(19\d{2}|20\d{2})\b", "", car_query).strip()
    return model_name, target_year

def suggest_car_name(query: str) -> str:
    if not query or not query.strip():
        return query
    
    model_name, target_year = parse_car_query(query)
    if not model_name:
        return query

    # difflib vasitəsilə ən yaxın uyğun gələn avtomobil adını tapırıq
    matches = difflib.get_close_matches(model_name, POPULAR_CARS, n=1, cutoff=0.4)
    if not matches:
        lower_cars = [c.lower() for c in POPULAR_CARS]
        matches_lower = difflib.get_close_matches(model_name.lower(), lower_cars, n=1, cutoff=0.4)
        if matches_lower:
            idx = lower_cars.index(matches_lower[0])
            suggested_model = POPULAR_CARS[idx]
        else:
            suggested_model = model_name
    else:
        suggested_model = matches[0]

    return f"{suggested_model} {target_year}" if target_year else suggested_model

def get_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY") or st.secrets.get("GEMINI_API_KEY", "")
    if not api_key:
        raise ValueError("GEMINI_API_KEY tapılmadı.")
    return genai.Client(api_key=api_key)

def correct_car_name(raw_query: str) -> str:
    try:
        client = get_gemini_client()
        prompt = (
            f"İstifadəçi avtomobil adını belə yazıb: '{raw_query}'. "
            "Əgər hərf səhvi varsa düzəlt və yalnız rəsmi 'Marka Model İl' formatında qaytar "
            "(məsələn: Hyundai Elantra 2018). Başqa heç bir söz yazma."
        )
        res = client.models.generate_content(model="gemini-3.5-flash", contents=prompt)
        return (res.text or raw_query).strip()
    except Exception:
        return raw_query

def _fetch_turbo(query_str: str):
    model_name, target_year = parse_car_query(query_str)
    base_url = "https://turbo.az/autos"
    
    make_id, model_id = resolve_make_and_model_ids(model_name)
    
    params = {}
    if make_id:
        params["q[make][]"] = make_id
    if model_id:
        params["q[model][]"] = model_id
    if not make_id and not model_id:
        params["q[keywords]"] = model_name

    if target_year:
        params["q[year_from]"] = str(target_year - 1)
        params["q[year_to]"] = str(target_year + 1)

    t_http_start = time.perf_counter()
    try:
        response = session.get(base_url, params=params, timeout=5)
        html_text = response.text
        final_url = response.url
    except Exception:
        html_text = ""
        final_url = base_url
    turbo_http_sec = time.perf_counter() - t_http_start

    t_parse_start = time.perf_counter()
    try:
        soup = BeautifulSoup(html_text, "lxml")
    except Exception:
        soup = BeautifulSoup(html_text, "html.parser")

    ads = []
    prices_azn = []

    for item in soup.select(".products-i"):
        name_el = item.select_one(".products-i__name")
        price_el = item.select_one(".products-i__price")
        attr_el = item.select_one(".products-i__attributes")
        link_el = item.select_one("a.products-i__link")
        img_el = item.select_one(".products-i__top img") or item.select_one("img")

        if not (name_el and price_el):
            continue

        title = name_el.get_text(strip=True)
        attrs = attr_el.get_text(strip=True) if attr_el else ""

        if target_year:
            ad_year_match = re.search(r"\b(19\d{2}|20\d{2})\b", attrs + " " + title)
            if ad_year_match:
                ad_year = int(ad_year_match.group(1))
                if abs(ad_year - target_year) > 2:
                    continue

        price_text = price_el.get_text(strip=True)
        href = link_el["href"] if link_el and link_el.has_attr("href") else ""
        link = "https://turbo.az" + href if href.startswith("/") else final_url
        img_url = ""
        if img_el:
            img_url = img_el.get("src") or img_el.get("data-src") or ""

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

    html_parse_sec = time.perf_counter() - t_parse_start

    avg_price = int(sum(prices_azn) / len(prices_azn)) if prices_azn else 0
    min_price = min(prices_azn) if prices_azn else 0
    max_price = max(prices_azn) if prices_azn else 0

    res = {
        "car": query_str,
        "average_price_azn": avg_price,
        "min_price_azn": min_price,
        "max_price_azn": max_price,
        "ads": ads,
        "search_url": final_url
    }

    return res, turbo_http_sec, html_parse_sec

def scrape_turbo_az(car_query: str):
    start_total = time.perf_counter()
    key = car_query.strip().lower()

    if key in CACHE:
        return CACHE[key]

    turbo_http_sec = 0.0
    html_parse_sec = 0.0
    ai_correction_sec = 0.0

    # AI çağırmadan 0.001 saniyəyə difflib ilə ən yaxın avtomobil adını alırıq
    suggested = suggest_car_name(car_query)
    result, h_sec, p_sec = _fetch_turbo(suggested)
    turbo_http_sec += h_sec
    html_parse_sec += p_sec

    if suggested.lower() != key:
        result["corrected_car"] = suggested

    if not result["ads"] and suggested.lower() != key:
        res_orig, h_sec, p_sec = _fetch_turbo(car_query)
        turbo_http_sec += h_sec
        html_parse_sec += p_sec
        result = res_orig

    if not result["ads"]:
        t_ai_start = time.perf_counter()
        corrected = correct_car_name(car_query)
        t_ai_end = time.perf_counter()
        ai_correction_sec += (t_ai_end - t_ai_start)

        if corrected.lower() != key:
            res_corr, h_sec, p_sec = _fetch_turbo(corrected)
            turbo_http_sec += h_sec
            html_parse_sec += p_sec
            result = res_corr
            result["corrected_car"] = corrected

    total_sec = time.perf_counter() - start_total

    result["timings"] = {
        "turbo_http_sec": round(turbo_http_sec, 4),
        "html_parse_sec": round(html_parse_sec, 4),
        "ai_correction_sec": round(ai_correction_sec, 4),
        "total_sec": round(total_sec, 4)
    }

    CACHE[key] = result
    return result

def identify_car_from_image(image_path: str) -> dict:
    start_total = time.perf_counter()
    turbo_http_sec = 0.0
    html_parse_sec = 0.0
    ai_correction_sec = 0.0

    t_ai_start = time.perf_counter()
    try:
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
            identified_car = (response.text or "").strip()
    except Exception:
        identified_car = ""
    ai_correction_sec = time.perf_counter() - t_ai_start
    total_sec = time.perf_counter() - start_total

    return {
        "car": identified_car,
        "timings": {
            "turbo_http_sec": round(turbo_http_sec, 4),
            "html_parse_sec": round(html_parse_sec, 4),
            "ai_correction_sec": round(ai_correction_sec, 4),
            "total_sec": round(total_sec, 4)
        }
    }

st.set_page_config(page_title="Avtomobil Axtarış Sistemi", layout="wide")
st.title("Avtomobil Axtarış və Qiymət Analizi")

user_input = st.text_input("Avtomobil adını daxil edin:", placeholder="Məsələn: Hunday Elantra 2018")

if st.button("Axtar"):
    if user_input:
        with st.spinner("Axtarılır..."):
            data = scrape_turbo_az(user_input)

            if "corrected_car" in data:
                st.info(f"Düzəliş olunmuş ad: **{data['corrected_car']}**")

            st.subheader(f"Nəticələr: {data['car']}")
            c1, c2, c3 = st.columns(3)
            c1.metric("Orta Qiymət", f"{data['average_price_azn']} AZN")
            c2.metric("Min Qiymət", f"{data['min_price_azn']} AZN")
            c3.metric("Maks Qiymət", f"{data['max_price_azn']} AZN")

            if "timings" in data:
                st.caption(
                    f"Performans ölçümləri: HTTP: {data['timings']['turbo_http_sec']}s | "
                    f"HTML Parse: {data['timings']['html_parse_sec']}s | "
                    f"AI Correction: {data['timings']['ai_correction_sec']}s | "
                    f"Ümumi: {data['timings']['total_sec']}s"
                )

            st.write("---")
            st.write("### Elanlar")
            cols = st.columns(3)
            for i, ad in enumerate(data.get("ads", [])):
                with cols[i % 3]:
                    if ad.get("image"):
                        st.image(ad["image"], use_column_width=True)
                    st.write(f"**{ad['title']}**")
                    st.write(f"Qiymət: {ad['price']}")
                    st.write(f"Məlumat: {ad['details']}")
                    st.markdown(f"[Elana keçid]({ad['link']})")
    else:
        st.warning("Lütfən bir avtomobil adı daxil edin.")