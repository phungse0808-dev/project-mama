"""พยากรณ์ค่าฝุ่นด้วยแบบจำลอง Linear Regression ที่ฝึกด้วย scikit-learn

ทำงานคู่กับสูตรของระบบใน app/forecast_demo.py ไม่ได้แทนที่
ใช้ตัวแปรเข้าชุดเดียวกันทุกตัว ต่างกันที่น้ำหนักของแต่ละตัวแปร
    สูตรของระบบ  คนกำหนดรูปสมการ แล้วลองตัวคูณ 1,296 ชุด เลือกชุดที่คลาดน้อยสุด
    Linear Regression  ให้คอมพิวเตอร์หาน้ำหนักเองจากข้อมูลจริง ด้วยวิธีกำลังสองน้อยที่สุด

ค่าสัมประสิทธิ์มาจาก app/forecast_lr.json ซึ่ง scripts/train_forecast_lr.py เขียนไว้
ไฟล์นี้คำนวณด้วย Python ธรรมดา เซิร์ฟเวอร์และ GitHub Actions จึงไม่ต้องติดตั้ง scikit-learn
ผลเหมือนเรียก model.predict() ทุกประการ เพราะ Linear Regression คือผลรวมถ่วงน้ำหนักเท่านั้น

ถ้าอ่านไฟล์ไม่ได้ ทุกฟังก์ชันคืน None ระบบจะแสดงแค่ค่าของสูตรเดิมตามปกติ
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

SOURCE = Path(__file__).resolve().parent / "forecast_lr.json"

# ชื่อตัวแปรอากาศที่หน้าพยากรณ์ใช้ เทียบกับชื่อที่ใช้ตอนฝึก
# ความหมายตรงกันทุกตัว ฝน ลม อุณหภูมิ ใช้ค่าสูงสุดของช่วง ความชื้นใช้ค่าเฉลี่ย
WEATHER_KEYS = {
    "rain": "rain_chance_pct",
    "wind": "wind_max_kmh",
    "humidity": "humidity_mean_pct",
    "heat": "temp_max_c",
}


@lru_cache(maxsize=1)
def trained() -> dict | None:
    """ผลการฝึกทั้งไฟล์ อ่านครั้งเดียวแล้วเก็บไว้"""
    try:
        return json.loads(SOURCE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("อ่าน %s ไม่ได้ ข้ามการพยากรณ์ด้วย Linear Regression", SOURCE)
        return None


def predict(previous: float, latest: float, weather: dict) -> float | None:
    """ค่าเฉลี่ย 24 ชม. ถัดไป จากค่าเฉลี่ย 24 ชม. สองช่วงล่าสุดกับพยากรณ์อากาศของช่วงถัดไป

    ตัวแปรอากาศที่ไม่มีค่า เติมด้วยค่ามัธยฐานของชุดฝึก แบบเดียวกับตอนฝึก
    ตัดที่ศูนย์ เพราะค่าฝุ่นติดลบไม่มีความหมาย
    """
    model = trained()
    if model is None:
        return None
    values = {"previous": previous, "latest": latest}
    for name, key in WEATHER_KEYS.items():
        value = weather.get(key)
        values[name] = model["medians"][name] if value is None else value
    total = model["intercept"] + sum(model["coef"][name] * values[name] for name in model["features"])
    return round(max(0.0, total), 1)


def info() -> dict | None:
    """ข้อมูลของแบบจำลองสำหรับหน้าเว็บ สมการ ช่วงข้อมูลที่ฝึก และผลทดสอบ"""
    model = trained()
    if model is None:
        return None
    labels = {
        "previous": "C₋₁", "latest": "C₀", "rain": "ฝน", "wind": "ลม",
        "humidity": "ชื้น", "heat": "ร้อน",
    }
    terms = " ".join(
        f"{'+' if value >= 0 else '−'} {abs(value):.3f}·{labels[name]}"
        for name, value in model["coef"].items()
    )
    return {
        "name": "Linear Regression",
        "library": model["library"],
        "equation": f"Ĉ = {model['intercept']:.2f} {terms}",
        "trained_from": model["trained_from"],
        "trained_to": model["trained_to"],
        "cases": model["cases"],
        "provinces": model["provinces"],
        "validation": model["validation"],
    }
