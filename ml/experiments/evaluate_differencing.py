"""
Thuc nghiem doi chung Du bao Sai phan bac 1 (Delta y_t = y_t - y_{t-1})
so voi Du bao Gia goc (Raw Price) bang Walk-Forward Validation.

Muc tieu khoa hoc:
- Kiem chung xem viec chuyen bien muc tieu sang bien thien gia theo ngay (Delta y_t)
  va cong nguoc y_hat_t = y_{t-1} + Delta_y_hat_t co giup cac mo hinh cay (Random Forest,
  XGBoost) va mang LSTM khac phuc han che khong ngoai suy khi gia vuot dinh lich su hay khong.
- Tuan thu nghiem ngat Zero Data Leakage: moi dac trung sai phan va MinMaxScaler deu
  chi tinh tren qua khu va tap Train cua tung fold.
- Xuat ket qua ra: docs/differencing_results.csv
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
sys.path.append(str(BASE_DIR / "ml" / "features"))
sys.path.append(str(BASE_DIR / "ml" / "models"))
sys.path.append(str(BASE_DIR / "ml" / "experiments"))

from build_features import build_features, load_price_data
from evaluate_walk_forward import MIN_FOLDS, make_folds
from train_baseline import (
    FEATURE_COLUMNS,
    LSTM_EPOCHS,
    LSTM_HIDDEN,
    LSTM_LR,
    LSTM_WINDOW,
    PriceLSTM,
    SEED,
    set_seed,
)

OUTPUT_CSV = BASE_DIR / "docs" / "differencing_results.csv"
DIFF_FEATURES = ["delta_lag_1", "momentum_3", "day_of_week"]


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> tuple[float, float, float]:
    """Tinh MAE, RMSE va MAPE (%)."""
    diff = y_true - y_pred
    mae = float(np.mean(np.abs(diff)))
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    non_zero = y_true != 0
    mape = float(np.mean(np.abs(diff[non_zero] / y_true[non_zero])) * 100.0) if np.any(non_zero) else 0.0
    return mae, rmse, mape


def run_lstm_series(train_series: np.ndarray, test_len: int, full_history_tail: np.ndarray, scale_range=(0, 1)) -> np.ndarray:
    """Huan luyen PriceLSTM tren chuoi train_series va du bao tuan tu cho test_len buoc (dung gia tri that qua khu)."""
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

    # Du bao tung buoc mot (one-step-ahead) tren tap test cua fold
    combined_scaled = scaler.transform(full_history_tail.reshape(-1, 1)).flatten()
    preds_scaled = []
    model.eval()
    with torch.no_grad():
        for idx in range(test_len):
            seq = combined_scaled[idx : idx + LSTM_WINDOW]
            seq_t = torch.tensor(seq, dtype=torch.float32).unsqueeze(0).unsqueeze(-1)
            preds_scaled.append(float(model(seq_t).item()))

    preds = scaler.inverse_transform(np.array(preds_scaled).reshape(-1, 1)).flatten()
    return preds


def evaluate_category(category: str, group: pd.DataFrame) -> list[dict]:
    """Chay Walk-Forward doi chung Raw Price vs Differencing cho mot mat hang."""
    group = group.sort_values("price_date").reset_index(drop=True)
    # Tao dac trung sai phan hoan toan tu qua khu (Zero Data Leakage)
    group["delta_target"] = group["target"] - group["lag_1"]
    group["delta_lag_1"] = group["lag_1"] - group["lag_1"].shift(1)
    group["momentum_3"] = group["lag_1"] - group["rolling_mean_3"]
    group = group.dropna(subset=DIFF_FEATURES + ["delta_target"]).reset_index(drop=True)

    n_rows = len(group)
    folds = make_folds(n_rows)
    if len(folds) < MIN_FOLDS:
        return []

    records = []
    for fold_idx, (train_end, test_end) in enumerate(folds, start=1):
        train_df = group.iloc[:train_end]
        test_df = group.iloc[train_end:test_end]

        y_train = train_df["target"].to_numpy(dtype=float)
        y_test = test_df["target"].to_numpy(dtype=float)
        lag1_test = test_df["lag_1"].to_numpy(dtype=float)

        # --- 1. RAW PRICE MODE ---
        X_tr_raw = train_df[FEATURE_COLUMNS]
        X_te_raw = test_df[FEATURE_COLUMNS]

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
                    "category": category,
                    "mode": "Raw Price (Truoc)",
                    "model": model_name,
                    "fold": fold_idx,
                    "mae": mae,
                    "rmse": rmse,
                    "mape": mape,
                }
            )

        # --- 2. DIFFERENCING MODE (Delta y_t = y_t - y_{t-1}) ---
        d_train = train_df["delta_target"].to_numpy(dtype=float)
        d_test = test_df["delta_target"].to_numpy(dtype=float)
        X_tr_diff = train_df[DIFF_FEATURES]
        X_te_diff = test_df[DIFF_FEATURES]

        diff_models = {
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

        for model_name, d_pred in diff_models.items():
            y_pred_reconstructed = lag1_test + d_pred
            mae, rmse, mape = compute_metrics(y_test, y_pred_reconstructed)
            records.append(
                {
                    "category": category,
                    "mode": "Differencing Delta (Sau)",
                    "model": model_name,
                    "fold": fold_idx,
                    "mae": mae,
                    "rmse": rmse,
                    "mape": mape,
                }
            )

    return records


def main():
    print("Dang tai du lieu gia lua gao tu Neon PostgreSQL...")
    raw_df = load_price_data("rice")
    feat_df = build_features(raw_df)

    all_records = []
    for category, group in feat_df.groupby("category", sort=False):
        recs = evaluate_category(category, group)
        if recs:
            all_records.extend(recs)

    res_df = pd.DataFrame(all_records)
    summary = (
        res_df.groupby(["mode", "model"], sort=False)
        .agg(
            n_folds=("fold", "count"),
            mae_mean=("mae", "mean"),
            mae_std=("mae", "std"),
            rmse_mean=("rmse", "mean"),
            rmse_std=("rmse", "std"),
            mape_mean=("mape", "mean"),
        )
        .reset_index()
    )
    for col in ["mae_mean", "mae_std", "rmse_mean", "rmse_std", "mape_mean"]:
        summary[col] = summary[col].round(2)

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    summary.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print("\n=== KET QUA DOI CHUNG WALK-FORWARD: RAW PRICE VS DIFFERENCING (Delta y_t) ===")
    print(summary.to_string(index=False))
    print(f"\nDa luu ket qua chi tiet tai: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
