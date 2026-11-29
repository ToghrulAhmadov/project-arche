import threading
import streamlit as st
from bot import run_bot_forever

@st.cache_resource
def start_bot():
    t = threading.Thread(target=run_bot_forever, daemon=True)
    t.start()
    return True

start_bot()
import os
import tempfile
import streamlit as st
from PIL import Image
from app import identify_car_from_image, scrape_turbo_az

st.set_page_config(page_title="Project Arche | Avto Qiymət Analizi", page_icon="🚗", layout="wide")

st.title("🚗 Project Arche — Süni İntellektlə Avtomobil Qiymət Analizi")
st.markdown("Avtomobilin **şəklini yükləyin** və ya **adını yazın** — sistem dərhal modeli tanıyıb Azərbaycan bazarındakı real qiymətləri analiz etsin.")

col1, col2 = st.columns(2)

with col1:
    uploaded_file = st.file_uploader("📸 Avtomobil şəkli yükləyin (JPG, PNG)", type=["jpg", "jpeg", "png"])
    if uploaded_file:
        img = Image.open(uploaded_file)
        st.image(img, caption="Yüklənmiş avtomobil şəkli", use_column_width=True)

with col2:
    car_input = st.text_input("⌨️ Və ya avtomobilin marka, model və ilini yazın:", placeholder="Məsələn: Kia Sportage 2018")
    analyze_btn = st.button("🔍 Bazarı Analiz Et", type="primary")

if analyze_btn:
    detected_car = ""
    
    if uploaded_file is not None:
        with st.spinner("🤖 AI şəkildəki avtomobili tanıyır..."):
            with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tmp:
                tmp.write(uploaded_file.getvalue())
                tmp_path = tmp.name
            try:
                detected_car = identify_car_from_image(tmp_path)
                st.success(f"🎯 AI Tanıdı: **{detected_car}**")
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
    elif car_input.strip():
        detected_car = car_input.strip()
    else:
        st.warning("Zəhmət olmasa ya şəkil yükləyin, ya da avtomobil adını yazın.")

    if detected_car:
        with st.spinner(f"📊 {detected_car} üçün Turbo.az elanları analiz edilir..."):
            data = scrape_turbo_az(detected_car)

        st.divider()
        st.subheader(f"📈 Bazar Hesabatı: {data['car']}")

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Orta Bazar Qiyməti", f"{data['average_price_azn']:,} AZN".replace(",", " "))
        m2.metric("Ən Ucuz", f"{data['min_price_azn']:,} AZN".replace(",", " "))
        m3.metric("Ən Bahalı", f"{data['max_price_azn']:,} AZN".replace(",", " "))
        m4.metric("Tapılan Elan", f"{len(data['ads'])} ədəd")

        if data["ads"]:
            st.markdown("### 🚘 Oxşar Real Elanlar")
            for ad in data["ads"]:
                with st.container(border=True):
                    c_img, c_info = st.columns(2)
                    with c_img:
                        if ad["image"]:
                            st.image(ad["image"], use_column_width=True)
                    with c_info:
                        st.markdown(f"#### {ad['title']} — **{ad['price']}**")
                        st.write(f"📋 Xüsusiyyətlər: {ad['details']}")
                        st.link_button("🔗 Elana Turbo.az-da bax", ad["link"])
        else:
            st.info("Bu il aralığı üçün birbaşa elan tapılmadı. Başqa il və ya model yoxlayın.")
            st.link_button("🔍 Bütün nəticələrə Turbo.az-da bax", data["search_url"])
