"""ฝึกแบบจำลอง Linear Regression สำหรับพยากรณ์ค่าฝุ่นพรุ่งนี้ ด้วย scikit-learn

เรียกใช้ (ต้องติดตั้ง requirements-train.txt ก่อน)
    python -m scripts.train_forecast_lr

ผลที่ได้เขียนลง app/forecast_lr.json ระบบอ่านค่าสัมประสิทธิ์จากไฟล์นั้นไปคำนวณเอง
เซิร์ฟเวอร์และ GitHub Actions จึงไม่ต้องติดตั้ง scikit-learn

ทำไมใช้ Linear Regression
    ลองเทียบสามแบบจำลองของ scikit-learn บนข้อมูลชุดเดียวกัน
    Linear Regression คลาดน้อยที่สุดในช่วงทดสอบ ส่วน Random Forest กับ Gradient Boosting
    คลาดมากกว่าการเดาว่าพรุ่งนี้เท่าวันนี้ เพราะข้อมูลฝึกเกือบทั้งหมดเป็นหน้าฝน
    แบบจำลองที่ซับซ้อนจึงจำรูปแบบของหน้าฝนไว้มากเกินไป
    และ Linear Regression เป็นสมการที่อ่านได้ว่าแต่ละตัวแปรมีน้ำหนักเท่าไร

ข้อมูลชุดเดียวกับที่ scripts/calibrate_forecast.py ใช้ปรับสูตรของระบบ
    ค่าเฉลี่ย 24 ชม. ก่อนหน้า + 24 ชม. ล่าสุด + พยากรณ์อากาศของ 24 ชม. ถัดไป
    แล้วทายค่าเฉลี่ยของ 24 ชม. ถัดไป ตัวแปรเข้าจึงเท่ากับสูตรของระบบทุกตัว

วิธีวัดผล
    ฝึกด้วยข้อมูลก่อน VALIDATE_FROM แล้วทดสอบกับข้อมูลตั้งแต่วันนั้น ซึ่งแบบจำลองไม่เคยเห็น
    แบ่งตามเวลา ไม่สุ่ม เพราะการพยากรณ์จริงคือการทายอนาคตจากอดีตเสมอ
    จากนั้นจึงฝึกรอบสุดท้ายด้วยข้อมูลทั้งหมด เพื่อให้แบบจำลองที่ใช้จริงเห็นข้อมูลมากที่สุด
"""

import json
import sqlite3
import statistics
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression

from app.forecast_demo import (
    HEAT_MAX_CUT,
    HUMIDITY_MAX_CUT,
    RAIN_MAX_CUT,
    TREND_WEIGHT,
    WIND_MAX_CUT,
)
from scripts.calibrate_forecast import (
    DB,
    WINDOW,
    predict as formula,
    province_series,
    window_mean,
    window_weather,
)

ROOT = Path(__file__).resolve().parent.parent
# แคชพยากรณ์อากาศย้อนหลัง ลบไฟล์นี้เมื่ออยากดึงใหม่
CACHE = ROOT / "data" / "train_weather.json"
OUT = ROOT / "app" / "forecast_lr.json"

# ข้อมูลตั้งแต่วันนี้ใช้ทดสอบ ก่อนหน้านั้นใช้ฝึก
# เลือกต้นเดือนพฤศจิกายน เพราะเป็นช่วงเปลี่ยนจากหน้าฝนเข้าหน้าหนาว
# ทดสอบกับช่วงที่ต่างจากข้อมูลฝึกจึงบอกได้ว่าแบบจำลองใช้กับฤดูใหม่ได้แค่ไหน
VALIDATE_FROM = datetime(2026, 11, 1)

# ตัวแปรเข้า เรียงตามลำดับสัมประสิทธิ์ในไฟล์ผลลัพธ์
FEATURES = ["previous", "latest", "rain", "wind", "humidity", "heat"]

FORMULA_NOW = (TREND_WEIGHT, RAIN_MAX_CUT, WIND_MAX_CUT, HUMIDITY_MAX_CUT, HEAT_MAX_CUT)


def weather(coords: dict) -> dict:
    """พยากรณ์อากาศรายชั่วโมงย้อนหลัง 92 วันของทุกจังหวัด ดึงครั้งเดียวแล้วเก็บแคช"""
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    out = {}
    for index, (province, (lat, lon)) in enumerate(coords.items(), 1):
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&hourly=precipitation_probability,wind_speed_10m,relative_humidity_2m,temperature_2m"
            "&timezone=Asia%2FBangkok&past_days=92&forecast_days=1"
        )
        out[province] = json.load(urllib.request.urlopen(url, timeout=90))["hourly"]
        print(f"  อากาศ {index}/{len(coords)} {province}", flush=True)
    CACHE.write_text(json.dumps(out), encoding="utf-8")
    return out


def build_cases(hourly: dict, air: dict) -> list[dict]:
    """หนึ่งแถวต่อหนึ่งจังหวัด-วัน วิธีเดียวกับ scripts/calibrate_forecast.py"""
    cases = []
    for province, series in hourly.items():
        if province not in air or not series:
            continue
        first, last = min(series), max(series)
        point = first + timedelta(hours=2 * WINDOW)
        while point + timedelta(hours=WINDOW) <= last:
            previous = window_mean(series, point - timedelta(hours=2 * WINDOW), point - timedelta(hours=WINDOW))
            latest = window_mean(series, point - timedelta(hours=WINDOW), point)
            actual = window_mean(series, point, point + timedelta(hours=WINDOW))
            w = window_weather(air[province], point, point + timedelta(hours=WINDOW))
            if None not in (previous, latest, actual) and w:
                cases.append(
                    {"province": province, "point": point, "previous": previous,
                     "latest": latest, "actual": actual, **w}
                )
            point += timedelta(hours=WINDOW)
    return cases


def matrix(cases: list[dict], medians=None):
    """แปลงเป็นตารางตัวเลข ช่องที่ไม่มีค่าอากาศเติมด้วยค่ามัธยฐานของชุดฝึก

    เก็บค่ามัธยฐานไว้ในไฟล์ผลลัพธ์ด้วย ตอนใช้งานจริงจะได้เติมแบบเดียวกัน
    """
    raw = np.array([[np.nan if c[f] is None else c[f] for f in FEATURES] for c in cases], dtype=float)
    if medians is None:
        medians = np.nanmedian(raw, axis=0)
    return raw, np.where(np.isnan(raw), medians, raw), medians


def level(value: float) -> int:
    """ระดับคุณภาพอากาศของค่าเฉลี่ย 24 ชม. ตามเกณฑ์กรมควบคุมมลพิษ"""
    value = round(value, 1)
    return 0 if value <= 15 else 1 if value <= 25 else 2 if value <= 37.5 else 3 if value <= 75 else 4


def score(predicted: list[float], cases: list[dict]) -> dict:
    actual = [c["actual"] for c in cases]
    errors = [p - a for p, a in zip(predicted, actual)]
    return {
        "mae": round(statistics.fmean(abs(e) for e in errors), 2),
        "bias": round(statistics.fmean(errors), 2),
        "level_hit_pct": round(100 * statistics.fmean(level(p) == level(a) for p, a in zip(predicted, actual)), 1),
    }


def validate(cases: list[dict]) -> dict:
    """ฝึกกับช่วงต้น ทดสอบกับช่วงหลัง เทียบทุกวิธีบนแถวทดสอบชุดเดียวกัน"""
    train = [c for c in cases if c["point"] < VALIDATE_FROM]
    test = [c for c in cases if c["point"] >= VALIDATE_FROM]
    y = np.array([c["actual"] for c in train])
    raw_train, filled_train, medians = matrix(train)
    raw_test, filled_test, _ = matrix(test, medians)

    linear = LinearRegression().fit(filled_train, y)
    forest = RandomForestRegressor(n_estimators=300, min_samples_leaf=5, random_state=0, n_jobs=-1).fit(filled_train, y)
    boosting = HistGradientBoostingRegressor(
        max_iter=300, learning_rate=0.05, min_samples_leaf=20, random_state=0
    ).fit(raw_train, y)

    rows = [
        ("persistence", "เดาว่าพรุ่งนี้เท่ากับวันนี้", [c["latest"] for c in test]),
        ("formula", "สูตรของระบบ", [formula(c["previous"], c["latest"], c, FORMULA_NOW) for c in test]),
        ("linear_regression", "Linear Regression", list(np.maximum(0, linear.predict(filled_test)))),
        ("random_forest", "Random Forest", list(forest.predict(filled_test))),
        ("gradient_boosting", "Gradient Boosting", list(boosting.predict(raw_test))),
    ]
    return {
        "train_from": min(c["point"] for c in train).date().isoformat(),
        "train_to": max(c["point"] for c in train).date().isoformat(),
        "test_from": min(c["point"] for c in test).date().isoformat(),
        "test_to": max(c["point"] for c in test).date().isoformat(),
        "train_cases": len(train),
        "test_cases": len(test),
        "rows": [{"key": key, "name_th": name, **score(pred, test)} for key, name, pred in rows],
    }


def main() -> None:
    con = sqlite3.connect(DB)
    hourly, coords = province_series(con)
    print(f"จังหวัดที่มีข้อมูลพอ {len(hourly)}", flush=True)
    air = weather(coords)

    # ใช้เฉพาะช่วงที่มีพยากรณ์อากาศย้อนหลัง แถวที่อยู่นอกช่วงจะหลุดไปเองใน window_weather
    cases = build_cases(hourly, air)
    print(f"ชุดข้อมูล {len(cases):,} จังหวัด-วัน", flush=True)

    check = validate(cases)
    print(
        f"\nทดสอบกับข้อมูลที่ไม่เคยเห็น ฝึก {check['train_cases']:,} แถว ({check['train_from']} ถึง {check['train_to']})"
        f" ทดสอบ {check['test_cases']:,} แถว ({check['test_from']} ถึง {check['test_to']})"
    )
    for row in check["rows"]:
        print(f"  {row['name_th']:<32} MAE {row['mae']:5.2f}  bias {row['bias']:+5.2f}  ระดับถูก {row['level_hit_pct']:4.1f}%")

    # รอบสุดท้าย ฝึกด้วยข้อมูลทั้งหมด
    y = np.array([c["actual"] for c in cases])
    _, filled, medians = matrix(cases)
    model = LinearRegression().fit(filled, y)
    fitted = score(list(np.maximum(0, model.predict(filled))), cases)

    result = {
        "model": "LinearRegression",
        "library": f"scikit-learn {sklearn.__version__}",
        "trained_at": datetime.now().isoformat(timespec="minutes"),
        "trained_from": min(c["point"] for c in cases).date().isoformat(),
        "trained_to": max(c["point"] for c in cases).date().isoformat(),
        "cases": len(cases),
        "provinces": len({c["province"] for c in cases}),
        "features": FEATURES,
        "intercept": round(float(model.intercept_), 4),
        "coef": {name: round(float(value), 4) for name, value in zip(FEATURES, model.coef_)},
        "medians": {name: round(float(value), 2) for name, value in zip(FEATURES, medians)},
        "fitted": fitted,
        "validation": check,
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    terms = " ".join(f"{'+' if v >= 0 else '−'} {abs(v)}·{k}" for k, v in result["coef"].items())
    print(f"\nสมการที่ได้  Ĉ = {result['intercept']} {terms}")
    # ไม่ใช้รายงาน เพราะวัดกับข้อมูลที่แบบจำลองเห็นมาแล้ว ตัวเลขที่รายงานคือผลทดสอบด้านบน
    print(f"บนข้อมูลที่ใช้ฝึกเอง MAE {fitted['mae']}  (ไม่ใช้รายงาน ใช้ผลทดสอบด้านบนแทน)")
    print(f"เขียนไฟล์ {OUT}")


if __name__ == "__main__":
    main()
