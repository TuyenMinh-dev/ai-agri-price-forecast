from datetime import datetime

from sqlalchemy import (
    Column,
    Integer,
    String,
    Date,
    Numeric,
    ForeignKey,
    TIMESTAMP,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class Product(Base):
    """Danh mục mặt hàng đang theo dõi. Đã có dữ liệu: có."""
    __tablename__ = "products"

    id = Column(Integer, primary_key=True)
    crop_type = Column(String(20), nullable=False)
    category = Column(String(100), nullable=False)
    unit = Column(String(20), nullable=False)
    created_at = Column(TIMESTAMP, default=datetime.utcnow)


class MarketPrice(Base):
    """Giá theo ngày - bảng chính, target để model dự đoán. Đã có dữ liệu: có."""
    __tablename__ = "market_prices"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    price_date = Column(Date, nullable=False)
    price_min = Column(Numeric(12, 2))
    price_max = Column(Numeric(12, 2))
    source = Column(String(255))
    created_at = Column(TIMESTAMP, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("product_id", "price_date", "source", name="uq_market_price"),
        Index("idx_market_prices_product_date", "product_id", "price_date"),
    )


class Forecast(Base):
    """Kết quả dự báo do model AI sinh ra. Đã có dữ liệu: có."""
    __tablename__ = "forecasts"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    forecast_date = Column(Date, nullable=False)
    predicted_price = Column(Numeric(12, 2), nullable=False)
    model_name = Column(String(50), nullable=False)
    created_at = Column(TIMESTAMP, default=datetime.utcnow)

    __table_args__ = (
        Index("idx_forecasts_product_date", "product_id", "forecast_date"),
    )
