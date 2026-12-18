"""
API endpoints liên quan đến dự báo giá nông sản.
"""

import csv
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.tables import Forecast, MarketPrice, Product
from app.schemas.price import ForecastOut

router = APIRouter(prefix="/api/forecasts", tags=["forecasts"])

BASE_DIR = Path(__file__).resolve().parents[3]
DIFF_RESULTS_CSV = BASE_DIR / "docs" / "differencing_results.csv"
_EVAL_CACHE: dict[tuple[Optional[int], int], tuple[float, dict]] = {}
_EVAL_CACHE_TTL = 300.0


@router.get("", response_model=list[ForecastOut])
def get_forecasts(
    product_id: Optional[int] = Query(None, description="Lọc theo ID sản phẩm"),
    crop_type: Optional[str] = Query(None, description="Lọc theo loại: rice/pepper/coffee"),
    model_name: Optional[str] = Query(None, description="Lọc theo tên model AI"),
    db: Session = Depends(get_db),
):
    """
    Lấy danh sách dự báo giá đã được model AI sinh ra.

    Có thể lọc theo product_id / crop_type / model_name.
    Nếu bảng forecasts rỗng → trả về mảng rỗng [].
    """
    stmt = (
        select(
            Forecast.id,
            Forecast.product_id,
            Product.crop_type,
            Product.category,
            Product.unit,
            Forecast.forecast_date,
            Forecast.predicted_price,
            Forecast.model_name,
        )
        .join(Product, Product.id == Forecast.product_id)
    )

    if product_id is not None:
        stmt = stmt.where(Forecast.product_id == product_id)
    if crop_type is not None:
        stmt = stmt.where(Product.crop_type == crop_type)
    if model_name is not None:
        stmt = stmt.where(Forecast.model_name == model_name)

    stmt = stmt.order_by(Product.id, Forecast.forecast_date)

    rows = db.execute(stmt).all()
    return rows


def _load_walk_forward_metrics() -> list[dict]:
    """Doc bang chi so MAE, RMSE, MAPE tu ket qua Walk-Forward Differencing."""
    if not DIFF_RESULTS_CSV.exists():
        return []
    raw_map = {}
    diff_rows = []
    with DIFF_RESULTS_CSV.open("r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            mode = row.get("mode", "")
            model = row.get("model", "")
            entry = {
                "model": model,
                "mode": mode,
                "n_folds": int(float(row.get("n_folds", 0))),
                "mae": float(row.get("mae_mean", 0)),
                "mae_std": float(row.get("mae_std", 0)),
                "rmse": float(row.get("rmse_mean", 0)),
                "mape": float(row.get("mape_mean", 0)),
            }
            if "Raw Price" in mode:
                raw_map[model] = entry
            else:
                diff_rows.append(entry)

    results = []
    if "Naive" in raw_map:
        n = raw_map["Naive"]
        results.append({**n, "raw_mae": n["mae"], "raw_mape": n["mape"]})
    for d in diff_rows:
        r = raw_map.get(d["model"], {})
        results.append(
            {
                **d,
                "raw_mae": r.get("mae"),
                "raw_mape": r.get("mape"),
            }
        )
    results.sort(key=lambda x: x["mae"])
    return results


@router.get("/evaluation")
def get_forecast_evaluation(
    product_id: Optional[int] = Query(None, description="ID sản phẩm cần đối chiếu Actual vs Predicted"),
    limit: int = Query(30, ge=5, le=90, description="Số ngày gần nhất"),
    db: Session = Depends(get_db),
):
    """
    Trả về bảng chỉ số sai số (MAE, RMSE, MAPE) của từng mô hình
    và chuỗi đối chiếu Giá thực tế vs Giá dự báo (Actual vs Predicted) theo ngày.
    """
    cache_key = (product_id, limit)
    now = time.monotonic()
    cached = _EVAL_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _EVAL_CACHE_TTL:
        return cached[1]

    metrics = _load_walk_forward_metrics()

    if product_id is None:
        first_prod = db.execute(
            select(Product.id).where(Product.crop_type == "rice").order_by(Product.id).limit(1)
        ).scalar()
        product_id = first_prod

    series = []
    if product_id is not None:
        actual_rows = db.execute(
            select(MarketPrice.price_date, MarketPrice.price_min, MarketPrice.price_max)
            .where(MarketPrice.product_id == product_id)
            .order_by(MarketPrice.price_date)
        ).all()

        actual_by_date = {}
        for d, pmin, pmax in actual_rows:
            if pmin is not None and pmax is not None:
                actual_by_date[d.isoformat()] = round((float(pmin) + float(pmax)) / 2.0, 2)

        fc_rows = db.execute(
            select(Forecast.forecast_date, Forecast.model_name, Forecast.predicted_price)
            .where(Forecast.product_id == product_id)
            .order_by(Forecast.forecast_date)
        ).all()

        by_date = {}
        for d, mname, pred in fc_rows:
            ds = d.isoformat()
            if ds not in actual_by_date:
                continue
            if ds not in by_date:
                by_date[ds] = {"date": ds, "actual": actual_by_date[ds]}
            by_date[ds][mname] = round(float(pred), 2)

        series = [by_date[k] for k in sorted(by_date.keys())][-limit:]

    payload = {
        "product_id": product_id,
        "metrics": metrics,
        "actual_vs_predicted": series,
    }
    _EVAL_CACHE[cache_key] = (now, payload)
    if product_id is not None:
        _EVAL_CACHE[(product_id, limit)] = (now, payload)
    return payload
