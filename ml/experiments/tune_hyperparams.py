"""
Tinh chinh sieu tham so tu dong cho Random Forest, XGBoost (GridSearchCV + TimeSeriesSplit)
va Early Stopping cho mang PriceLSTM tren tap du lieu gia lua gao DBSCL.

Nguyen tac chong ro ri du lieu (No Data Leakage):
- Tach Train/Test theo trinh tu thoi gian 80/20 cho tung chung loai san pham.
- GridSearchCV dung TimeSeriesSplit(n_splits=5) chi chay tren tap Train (da sap xep theo price_date).
- Early Stopping cua PriceLSTM dung tap Validation theo thoi gian (20% cuoi cua tap Train tung loai).
- Danh gia doi chung Mac dinh vs Sau tinh chinh tren cung tap Test doc lap.
- Xuat ket qua ra: docs/hyperparam_tuning_results.csv
"""

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import GridSearchCV, TimeSeriesSplit
from sklearn.preprocessing import MinMaxScaler
from xgboost import XGBRegressor

BASE_DIR = Path(__file__).resolve().parents[2]
sys.path.append(str(BASE_DIR / "ml" / "features"))
sys.path.append(str(BASE_DIR / "ml" / "models"))

from build_features import build_features, load_price_data
from train_baseline import (
    FEATURE_COLUMNS,
    LSTM_EPOCHS,
    LSTM_HIDDEN,
    LSTM_LR,
    LSTM_WINDOW,
    PriceLSTM,
    SEED,
    TARGET_COLUMN,
    TEST_SIZE_RATIO,
    set_seed,
    train_and_predict_lstm,
)

OUTPUT_CSV = BASE_DIR / "docs" / "hyperparam_tuning_results.csv"


def split_time_series(df: pd.DataFrame, test_ratio: float = TEST_SIZE_RATIO):
    """Tach Train/Test theo thoi gian cho tung mat hang (khong shuffle)."""
    train_parts, test_parts = [], []
    for _, group in df.groupby("category", sort=False):
        group = group.sort_values("price_date").reset_index(drop=True)
        n = len(group)
        if n < 5:
            continue
        split_idx = max(1, int(n * (1 - test_ratio)))
        train_parts.append(group.iloc[:split_idx])
        test_parts.append(group.iloc[split_idx:])
    train_df = pd.concat(train_parts, ignore_index=True).sort_values("price_date").reset_index(drop=True)
    test_df = pd.concat(test_parts, ignore_index=True).sort_values("price_date").reset_index(drop=True)
    return train_df, test_df


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    diff = y_true - y_pred
    mae = float(np.mean(np.abs(diff)))
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    nonzero = y_true != 0
    mape = float(np.mean(np.abs(diff[nonzero] / y_true[nonzero])) * 100.0) if np.any(nonzero) else 0.0
    return {"MAE": round(mae, 2), "RMSE": round(rmse, 2), "MAPE": round(mape, 2)}


def train_and_predict_lstm_early_stopping(
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    window: int = LSTM_WINDOW,
    max_epochs: int = 200,
    patience: int = 15,
    val_ratio: float = 0.2,
) -> tuple[np.ndarray, float]:
    """Huan luyen PriceLSTM co Early Stopping tren 20% cuoi tap Train tung category."""
    preds_map = {}
    stopped_epochs = []

    for category, test_group in test_df.groupby("category", sort=False):
        train_group = train_df[train_df["category"] == category].sort_values("price_date")
        test_group = test_group.sort_values("price_date")

        train_prices = train_group[TARGET_COLUMN].to_numpy(dtype=float)
        test_prices = test_group[TARGET_COLUMN].to_numpy(dtype=float)

        if len(train_prices) <= window + 5:
            fallback = test_group["lag_1"].to_numpy(dtype=float)
            preds_map[category] = list(fallback)
            continue

        scaler = MinMaxScaler(feature_range=(0, 1))
        scaler.fit(train_prices.reshape(-1, 1))
        train_scaled = scaler.transform(train_prices.reshape(-1, 1)).flatten()

        X_all, y_all = [], []
        for i in range(len(train_scaled) - window):
            X_all.append(train_scaled[i : i + window])
            y_all.append(train_scaled[i + window])

        X_all = np.array(X_all, dtype=np.float32)
        y_all = np.array(y_all, dtype=np.float32)

        split_v = max(1, int(len(X_all) * (1 - val_ratio)))
        if split_v >= len(X_all):
            split_v = len(X_all) - 1

        X_tr = torch.tensor(X_all[:split_v]).unsqueeze(-1)
        y_tr = torch.tensor(y_all[:split_v])
        X_val = torch.tensor(X_all[split_v:]).unsqueeze(-1)
        y_val = torch.tensor(y_all[split_v:])

        set_seed(SEED)
        model = PriceLSTM(input_size=1, hidden_size=LSTM_HIDDEN)
        criterion = nn.MSELoss()
        optimizer = torch.optim.Adam(model.parameters(), lr=LSTM_LR)

        best_loss = float("inf")
        best_state = copy.deepcopy(model.state_dict())
        best_epoch = 1
        no_improve = 0

        for epoch in range(1, max_epochs + 1):
            model.train()
            optimizer.zero_grad()
            loss = criterion(model(X_tr), y_tr)
            loss.backward()
            optimizer.step()

            model.eval()
            with torch.no_grad():
                val_loss = float(criterion(model(X_val), y_val).item())

            if val_loss < best_loss - 1e-6:
                best_loss = val_loss
                best_state = copy.deepcopy(model.state_dict())
                best_epoch = epoch
                no_improve = 0
            else:
                no_improve += 1
                if no_improve >= patience:
                    break

        model.load_state_dict(best_state)
        stopped_epochs.append(best_epoch)

        combined_prices = np.concatenate([train_prices[-window:], test_prices])
        combined_scaled = scaler.transform(combined_prices.reshape(-1, 1)).flatten()

        preds_scaled = []
        model.eval()
        with torch.no_grad():
            for i in range(len(test_prices)):
                seq = combined_scaled[i : i + window]
                seq_t = torch.tensor(seq, dtype=torch.float32).unsqueeze(0).unsqueeze(-1)
                preds_scaled.append(float(model(seq_t).item()))

        preds = scaler.inverse_transform(np.array(preds_scaled).reshape(-1, 1)).flatten()
        preds_map[category] = list(preds)

    # Reassemble predictions matching test_df row order
    cat_counters = {cat: 0 for cat in preds_map}
    ordered_preds = []
    for _, row in test_df.iterrows():
        cat = row["category"]
        idx = cat_counters[cat]
        ordered_preds.append(preds_map[cat][idx])
        cat_counters[cat] += 1

    avg_best_epoch = round(float(np.mean(stopped_epochs)), 1) if stopped_epochs else float(LSTM_EPOCHS)
    return np.array(ordered_preds, dtype=float), avg_best_epoch


def main():
    print("Dang tai du lieu gia lua gao tu Neon PostgreSQL...")
    raw_df = load_price_data("rice")
    feat_df = build_features(raw_df)
    train_df, test_df = split_time_series(feat_df)

    print(f"So mau Train: {len(train_df)} | So mau Test: {len(test_df)}")
    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df[TARGET_COLUMN].to_numpy(dtype=float)
    X_test = test_df[FEATURE_COLUMNS]
    y_test = test_df[TARGET_COLUMN].to_numpy(dtype=float)

    tscv = TimeSeriesSplit(n_splits=5)
    rows = []

    # 1. Random Forest: Default vs GridSearchCV (TimeSeriesSplit)
    rf_def = RandomForestRegressor(n_estimators=100, random_state=SEED)
    rf_def.fit(X_train, y_train)
    m_rf_def = compute_metrics(y_test, rf_def.predict(X_test))
    rows.append({
        "model": "Random Forest",
        "mode": "Mac dinh",
        "best_params": "n_estimators=100, max_depth=None",
        **m_rf_def,
    })

    rf_grid = GridSearchCV(
        RandomForestRegressor(random_state=SEED),
        param_grid={
            "n_estimators": [50, 100, 200],
            "max_depth": [5, 10, None],
            "min_samples_split": [2, 5],
        },
        cv=tscv,
        scoring="neg_mean_absolute_error",
        n_jobs=-1,
    )
    rf_grid.fit(X_train, y_train)
    m_rf_tuned = compute_metrics(y_test, rf_grid.best_estimator_.predict(X_test))
    rows.append({
        "model": "Random Forest",
        "mode": "GridSearchCV (TimeSeriesSplit)",
        "best_params": str(rf_grid.best_params_),
        **m_rf_tuned,
    })

    # 2. XGBoost: Default vs GridSearchCV (TimeSeriesSplit)
    xgb_def = XGBRegressor(n_estimators=100, random_state=SEED, verbosity=0)
    xgb_def.fit(X_train, y_train)
    m_xgb_def = compute_metrics(y_test, xgb_def.predict(X_test))
    rows.append({
        "model": "XGBoost",
        "mode": "Mac dinh",
        "best_params": "n_estimators=100, max_depth=6, lr=0.3",
        **m_xgb_def,
    })

    xgb_grid = GridSearchCV(
        XGBRegressor(random_state=SEED, verbosity=0),
        param_grid={
            "n_estimators": [50, 100, 200],
            "max_depth": [3, 5, 7],
            "learning_rate": [0.05, 0.1, 0.2],
        },
        cv=tscv,
        scoring="neg_mean_absolute_error",
        n_jobs=-1,
    )
    xgb_grid.fit(X_train, y_train)
    m_xgb_tuned = compute_metrics(y_test, xgb_grid.best_estimator_.predict(X_test))
    rows.append({
        "model": "XGBoost",
        "mode": "GridSearchCV (TimeSeriesSplit)",
        "best_params": str(xgb_grid.best_params_),
        **m_xgb_tuned,
    })

    # 3. PriceLSTM: Fixed 100 epochs vs Early Stopping (patience=15)
    lstm_def_pred = train_and_predict_lstm(train_df, test_df, window=LSTM_WINDOW)
    m_lstm_def = compute_metrics(y_test, lstm_def_pred)
    rows.append({
        "model": "PriceLSTM",
        "mode": "Mac dinh (co dinh epochs)",
        "best_params": f"epochs={LSTM_EPOCHS}, hidden={LSTM_HIDDEN}, lr={LSTM_LR}",
        **m_lstm_def,
    })

    lstm_es_pred, avg_best_epoch = train_and_predict_lstm_early_stopping(
        train_df, test_df, window=LSTM_WINDOW, max_epochs=200, patience=15, val_ratio=0.2
    )
    m_lstm_es = compute_metrics(y_test, lstm_es_pred)
    rows.append({
        "model": "PriceLSTM",
        "mode": "Early Stopping (patience=15)",
        "best_params": f"avg_best_epoch={avg_best_epoch}, hidden={LSTM_HIDDEN}, lr={LSTM_LR}",
        **m_lstm_es,
    })

    res_df = pd.DataFrame(rows)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    res_df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print("\n=== KET QUA TINH CHINH SIEU THAM SO TU DONG ===")
    print(res_df.to_string(index=False))
    print(f"\nDa luu tai: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
