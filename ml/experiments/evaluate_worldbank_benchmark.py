"""
Benchmark doi chung tren du lieu Public chuan quoc te: World Bank Commodity Price Data ("Pink Sheet").
Nguon: data/external/worldbank_rice_coffee_monthly.csv

Muc tieu:
- Kiem chung hieu nang cua 5 mo hinh (Naive, Linear Regression, Random Forest, XGBoost, LSTM)
  tren 2 chuoi gia gao dai han theo thang (USD/tan):
  1) rice_vietnam_5_usd_ton (Gao 5% tam Viet Nam, ~20 nam)
  2) rice_thai_5_usd_ton (Gao 5% tam Thai Lan, 65 nam)
- So sanh ca 2 che do: Raw Price (y_t) vs Differencing (Delta y_t = y_t - y_{t-1})
  bang Walk-Forward Validation (Expanding Window, 6 folds), Zero Data Leakage.
- Xuat ket qua ra: docs/worldbank_benchmark_results.csv
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import MinMaxScaler
from xgboost import XGBRegressor

BASE_DIR = Path(__file__).resolve().parents[2]
sys.path.append(str(BASE_DIR / "ml" / "models"))
sys.path.append(str(BASE_DIR / "ml" / "experiments"))

from evaluate_walk_forward import make_folds
from train_baseline import (
    LSTM_EPOCHS,
    LSTM_HIDDEN,
    LSTM_LR,
    LSTM_WINDOW,
    PriceLSTM,
    SEED,
    set_seed,
)

DATA_CSV = BASE_DIR / "data" / "external" / "worldbank_rice_coffee_monthly.csv"
OUTPUT_CSV = BASE_DIR / "docs" / "worldbank_benchmark_results.csv"

RAW_FEATURES = ["lag_1", "rolling_mean_3", "month"]
DIFF_FEATURES = ["delta_lag_1", "momentum_3", "month"]

RICE_SERIES = {
    "rice_vietnam_5_usd_ton": "Gao 5% tam Viet Nam (USD/tan)",
    "rice_thai_5_usd_ton": "Gao 5% tam Thai Lan (USD/tan)",
}


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> tuple[float, float, float]:
    diff = y_true - y_pred
    mae = float(np.mean(np.abs(diff)))
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    non_zero = y_true != 0
    mape = float(np.mean(np.abs(diff[non_zero] / y_true[non_zero])) * 100.0) if np.any(non_zero) else 0.0
    return mae, rmse, mape


def run_lstm_series(train_series: np.ndarray, test_len: int, full_history_tail: np.ndarray, scale_range=(0, 1)) -> np.ndarray:
    if len(train_series) <= LSTM_WINDOW:
        return np.full(test_len, float(train_series[-1]) if len(train_series) > 0 else 0.0)

    scaler = MinMaxScaler(feature_range=scale_range)
    scaler.fit(train_series.reshape(-1, 1))
    train_scaled = scaler.transform(train_series.reshape(-1, 1)).flatten()

    X_list, y_list = [], []
    for i in range(len(train_scaled) - LSTM_WINDOW):
        X_list.append(train_scaled[i : i + LSTM_WINDOW])
        y_list.append(train_scaled[i + LSTM_WINDOW])

    X_t = torch.tensor(np.array(X_list, dtype=np.float32)).unsqueeze(-1)
    y_t = torch.tensor(np.array(y_list, dtype=np.float32))

    set_seed(SEED)
    model = PriceLSTM(input_size=1, hidden_size=LSTM_HIDDEN)
    criterion = nn.MSELoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=LSTM_LR)

    model.train()
    for _ in range(LSTM_EPOCHS):
        optimizer.zero_grad()
        loss = criterion(model(X_t), y_t)
        loss.backward()
        optimizer.step()

    combined_scaled = scaler.transform(full_history_tail.reshape(-1, 1)).flatten()
    preds_scaled = []
    model.eval()
    with torch.no_grad():
        for idx in range(test_len):
            seq = combined_scaled[idx : idx + LSTM_WINDOW]
            seq_t = torch.tensor(seq, dtype=torch.float32).unsqueeze(0).unsqueeze(-1)
            preds_scaled.append(float(model(seq_t).item()))

    return scaler.inverse_transform(np.array(preds_scaled).reshape(-1, 1)).flatten()


def evaluate_series(col_name: str, label: str, df: pd.DataFrame) -> list[dict]:
    sub = df[["date", col_name]].dropna().copy()
    sub["date_dt"] = pd.to_datetime(sub["date"])
    sub = sub.sort_values("date_dt").reset_index(drop=True)

    sub["target"] = sub[col_name].astype(float)
    sub["lag_1"] = sub["target"].shift(1)
    sub["rolling_mean_3"] = sub["target"].shift(1).rolling(3).mean()
    sub["month"] = sub["date_dt"].dt.month
    sub["delta_target"] = sub["target"] - sub["lag_1"]
    sub["delta_lag_1"] = sub["lag_1"] - sub["lag_1"].shift(1)
    sub["momentum_3"] = sub["lag_1"] - sub["rolling_mean_3"]

    sub = sub.dropna(subset=RAW_FEATURES + DIFF_FEATURES + ["delta_target"]).reset_index(drop=True)
    folds = make_folds(len(sub))
    print(f"Series '{label}': {len(sub)} valid monthly rows, {len(folds)} Walk-Forward folds")

    records = []
    for fold_idx, (train_end, test_end) in enumerate(folds, start=1):
        train_df = sub.iloc[:train_end]
        test_df = sub.iloc[train_end:test_end]

        y_train = train_df["target"].to_numpy(dtype=float)
        y_test = test_df["target"].to_numpy(dtype=float)
        lag1_test = test_df["lag_1"].to_numpy(dtype=float)

        # 1. Raw Price Mode
        X_tr_raw = train_df[RAW_FEATURES]
        X_te_raw = test_df[RAW_FEATURES]
        raw_preds = {
            "Naive": lag1_test,
            "Linear Regression": LinearRegression().fit(X_tr_raw, y_train).predict(X_te_raw),
            "Random Forest": RandomForestRegressor(n_estimators=100, random_state=SEED).fit(X_tr_raw, y_train).predict(X_te_raw),
            "XGBoost": XGBRegressor(n_estimators=100, random_state=SEED, verbosity=0).fit(X_tr_raw, y_train).predict(X_te_raw),
            "LSTM": run_lstm_series(
                y_train,
                len(test_df),
                np.concatenate([y_train[-LSTM_WINDOW:], y_test[:-1]]) if len(y_test) > 1 else y_train[-LSTM_WINDOW:],
                scale_range=(0, 1),
            ),
        }
        for model_name, y_pred in raw_preds.items():
            mae, rmse, mape = compute_metrics(y_test, y_pred)
            records.append(
                {
                    "series": label,
                    "mode": "Raw Price",
                    "model": model_name,
                    "fold": fold_idx,
                    "mae": mae,
                    "rmse": rmse,
                    "mape": mape,
                }
            )

        # 2. Differencing Mode
        d_train = train_df["delta_target"].to_numpy(dtype=float)
        d_test = test_df["delta_target"].to_numpy(dtype=float)
        X_tr_diff = train_df[DIFF_FEATURES]
        X_te_diff = test_df[DIFF_FEATURES]
        diff_preds = {
            "Linear Regression": LinearRegression().fit(X_tr_diff, d_train).predict(X_te_diff),
            "Random Forest": RandomForestRegressor(n_estimators=100, random_state=SEED).fit(X_tr_diff, d_train).predict(X_te_diff),
            "XGBoost": XGBRegressor(n_estimators=100, random_state=SEED, verbosity=0).fit(X_tr_diff, d_train).predict(X_te_diff),
            "LSTM": run_lstm_series(
                d_train,
                len(test_df),
                np.concatenate([d_train[-LSTM_WINDOW:], d_test[:-1]]) if len(d_test) > 1 else d_train[-LSTM_WINDOW:],
                scale_range=(-1, 1),
            ),
        }
        for model_name, d_pred in diff_preds.items():
            mae, rmse, mape = compute_metrics(y_test, lag1_test + d_pred)
            records.append(
                {
                    "series": label,
                    "mode": "Differencing (Delta y_t)",
                    "model": model_name,
                    "fold": fold_idx,
                    "mae": mae,
                    "rmse": rmse,
                    "mape": mape,
                }
            )

    return records


def main():
    df = pd.read_csv(DATA_CSV)
    all_records = []
    for col, label in RICE_SERIES.items():
        all_records.extend(evaluate_series(col, label, df))

    res_df = pd.DataFrame(all_records)
    summary = (
        res_df.groupby(["series", "mode", "model"], sort=False)
        .agg(
            n_folds=("fold", "count"),
            mae_mean=("mae", "mean"),
            mae_std=("mae", "std"),
            rmse_mean=("rmse", "mean"),
            mape_mean=("mape", "mean"),
        )
        .reset_index()
    )
    for c in ["mae_mean", "mae_std", "rmse_mean", "mape_mean"]:
        summary[c] = summary[c].round(2)

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    summary.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print("\n=== KET QUA BENCHMARK WORLD BANK (WALK-FORWARD) ===")
    print(summary.to_string(index=False))
    print(f"\nDa luu ket qua tai: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
