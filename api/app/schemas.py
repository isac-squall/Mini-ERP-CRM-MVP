from decimal import Decimal
from datetime import datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class CustomerInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)


class CustomerOut(CustomerInput):
    model_config = ConfigDict(from_attributes=True)

    id: int


class ProductInput(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    stock: int = Field(ge=0)


class ProductOut(ProductInput):
    model_config = ConfigDict(from_attributes=True)

    id: int


class OrderLineInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0)


class OrderInput(BaseModel):
    customer_id: int = Field(gt=0)
    items: list[OrderLineInput] = Field(min_length=1)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: int
    quantity: int
    unit_price: Decimal


class OrderOut(BaseModel):
    id: int
    customer_id: int
    status: str
    total: Decimal
    created_at: datetime | None
    payment_method: str | None
    amount_tendered: Decimal | None
    change_due: Decimal | None
    items: list[OrderItemOut]

    model_config = ConfigDict(from_attributes=True)


class PosCheckoutInput(BaseModel):
    customer_id: int | None = Field(default=None, gt=0)
    payment_method: Literal["dinheiro", "credito", "debito", "pix", "voucher"]
    amount_tendered: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    items: list[OrderLineInput] = Field(min_length=1)


class ReconciliationSummary(BaseModel):
    sales_total: Decimal
    settlement_total: Decimal
    fees_total: Decimal
    net_total: Decimal
    difference_total: Decimal
    matched: int
    pending: int
    groups: int


class ReconciliationDetail(BaseModel):
    date: str
    operator: str
    payment_method: str
    sales_total: Decimal
    settlement_gross: Decimal
    fees: Decimal
    net_received: Decimal
    difference: Decimal
    status: str


class ReconciliationOut(BaseModel):
    id: int
    created_at: datetime
    pos_filename: str
    settlement_filename: str
    summary: ReconciliationSummary
    details: list[ReconciliationDetail]


class ReconciliationListOut(BaseModel):
    id: int
    created_at: datetime
    pos_filename: str
    settlement_filename: str
    sales_total: Decimal
    settlement_total: Decimal
    fees_total: Decimal
    net_total: Decimal
    difference_total: Decimal
