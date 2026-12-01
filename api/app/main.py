import json
import os
import secrets
from decimal import Decimal
from io import BytesIO
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Response, UploadFile, status, File
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import StreamingResponse
from sqlalchemy import inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .database import Base, engine, get_db
from .models import Customer, Order, OrderItem, Product, ReconciliationBatch
from .reconciliation import reconcile
from .schemas import (
    CustomerInput,
    CustomerOut,
    OrderInput,
    OrderOut,
    PosCheckoutInput,
    ProductInput,
    ProductOut,
    ReconciliationListOut,
    ReconciliationOut,
)

Base.metadata.create_all(bind=engine)
existing_order_columns = {
    column["name"] for column in inspect(engine).get_columns(Order.__tablename__)
}
with engine.begin() as connection:
    for column_name in ("created_at", "payment_method", "amount_tendered", "change_due"):
        if column_name not in existing_order_columns:
            column_type = Order.__table__.c[column_name].type.compile(dialect=engine.dialect)
            connection.execute(
                text(f"ALTER TABLE orders ADD {column_name} {column_type} NULL")
            )
app = FastAPI(title="Mini ERP/CRM API", version="1.0.0")
security = HTTPBasic(auto_error=False)


def require_auth(
    credentials: Annotated[HTTPBasicCredentials | None, Depends(security)],
) -> None:
    expected_user = os.getenv("API_USERNAME")
    expected_password = os.getenv("API_PASSWORD")
    if not expected_user and not expected_password:
        return
    if not expected_user or not expected_password:
        raise HTTPException(status_code=503, detail="Configure API_USERNAME e API_PASSWORD.")
    if credentials is None or not (
        secrets.compare_digest(credentials.username, expected_user)
        and secrets.compare_digest(credentials.password, expected_password)
    ):
        raise HTTPException(
            status_code=401,
            detail="Credenciais inválidas.",
            headers={"WWW-Authenticate": "Basic"},
        )


DbSession = Annotated[Session, Depends(get_db)]
Auth = Annotated[None, Depends(require_auth)]


def ensure_customer(db: Session, customer_id: int) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="Cliente não encontrado.")
    return customer


def load_order(db: Session, order_id: int) -> Order:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Pedido não encontrado.")
    return order


def adjust_stock(db: Session, product_id: int, delta: int) -> Product:
    updated_product_id = db.scalar(
        update(Product)
        .where(Product.id == product_id, Product.stock + delta >= 0)
        .values(stock=Product.stock + delta)
        .returning(Product.id)
    )
    if updated_product_id is None:
        product = db.get(Product, product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Produto não encontrado.")
        raise HTTPException(
            status_code=409,
            detail=f"Estoque insuficiente para o produto '{product.name}'.",
        )
    product = db.get(Product, updated_product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return product


def replace_order_items(db: Session, order: Order, payload: OrderInput) -> None:
    ensure_customer(db, payload.customer_id)
    for item in order.items:
        adjust_stock(db, item.product_id, item.quantity)

    db.flush()
    products: dict[int, Product] = {}
    for line in payload.items:
        product = db.get(Product, line.product_id)
        if product is None:
            raise HTTPException(status_code=404, detail="Produto não encontrado.")
        adjust_stock(db, product.id, -line.quantity)
        products[product.id] = product

    order.customer_id = payload.customer_id
    order.items.clear()
    order.total = Decimal("0.00")
    db.flush()
    total = Decimal("0.00")
    for line in payload.items:
        product = products[line.product_id]
        price = Decimal(product.price)
        order.items.append(
            OrderItem(
                product_id=product.id,
                quantity=line.quantity,
                unit_price=price,
            )
        )
        total += price * line.quantity
    order.total = total


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/customers", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
def create_customer(payload: CustomerInput, db: DbSession, _: Auth):
    customer = Customer(**payload.model_dump())
    db.add(customer)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="E-mail já cadastrado.")
    db.refresh(customer)
    return customer


@app.get("/customers", response_model=list[CustomerOut])
def list_customers(db: DbSession, _: Auth):
    return db.scalars(select(Customer).order_by(Customer.id)).all()


@app.get("/customers/{customer_id}", response_model=CustomerOut)
def get_customer(customer_id: int, db: DbSession, _: Auth):
    return ensure_customer(db, customer_id)


@app.put("/customers/{customer_id}", response_model=CustomerOut)
def update_customer(customer_id: int, payload: CustomerInput, db: DbSession, _: Auth):
    customer = ensure_customer(db, customer_id)
    for key, value in payload.model_dump().items():
        setattr(customer, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="E-mail já cadastrado.")
    db.refresh(customer)
    return customer


@app.delete("/customers/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_customer(customer_id: int, db: DbSession, _: Auth):
    customer = ensure_customer(db, customer_id)
    if db.scalar(select(Order.id).where(Order.customer_id == customer_id).limit(1)):
        raise HTTPException(status_code=409, detail="Cliente possui pedidos cadastrados.")
    db.delete(customer)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(payload: ProductInput, db: DbSession, _: Auth):
    product = Product(**payload.model_dump())
    db.add(product)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU já cadastrado.")
    db.refresh(product)
    return product


@app.get("/products", response_model=list[ProductOut])
def list_products(db: DbSession, _: Auth):
    return db.scalars(select(Product).order_by(Product.id)).all()


@app.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: DbSession, _: Auth):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    return product


@app.put("/products/{product_id}", response_model=ProductOut)
def update_product(product_id: int, payload: ProductInput, db: DbSession, _: Auth):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    for key, value in payload.model_dump().items():
        setattr(product, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU já cadastrado.")
    db.refresh(product)
    return product


@app.delete("/products/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(product_id: int, db: DbSession, _: Auth):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Produto não encontrado.")
    if db.scalar(select(OrderItem.id).where(OrderItem.product_id == product_id).limit(1)):
        raise HTTPException(status_code=409, detail="Produto possui histórico de pedidos.")
    db.delete(product)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def create_order(payload: OrderInput, db: DbSession, _: Auth):
    order = Order(customer_id=payload.customer_id, status="confirmed", total=Decimal("0.00"))
    replace_order_items(db, order, payload)
    db.add(order)
    db.commit()
    return load_order(db, order.id)


@app.get("/orders", response_model=list[OrderOut])
def list_orders(db: DbSession, _: Auth):
    return db.scalars(
        select(Order).options(selectinload(Order.items)).order_by(Order.id)
    ).all()


@app.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int, db: DbSession, _: Auth):
    return load_order(db, order_id)


@app.put("/orders/{order_id}", response_model=OrderOut)
def update_order(order_id: int, payload: OrderInput, db: DbSession, _: Auth):
    order = load_order(db, order_id)
    if order.status == "cancelled":
        raise HTTPException(status_code=409, detail="Pedido cancelado não pode ser alterado.")
    replace_order_items(db, order, payload)
    db.commit()
    return load_order(db, order_id)


@app.delete("/orders/{order_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_order(order_id: int, db: DbSession, _: Auth):
    order = load_order(db, order_id)
    if order.status == "confirmed":
        for item in order.items:
            adjust_stock(db, item.product_id, item.quantity)
    db.delete(order)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: int, db: DbSession, _: Auth):
    order = load_order(db, order_id)
    if order.status == "cancelled":
        raise HTTPException(status_code=409, detail="Pedido já está cancelado.")
    for item in order.items:
        adjust_stock(db, item.product_id, item.quantity)
    order.status = "cancelled"
    db.commit()
    return load_order(db, order_id)


def walk_in_customer(db: Session) -> Customer:
    customer = db.scalar(
        select(Customer).where(Customer.name == "Consumidor final").order_by(Customer.id).limit(1)
    )
    if customer is None:
        customer = Customer(name="Consumidor final")
        db.add(customer)
        db.flush()
    return customer


@app.post("/pos/checkout", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def checkout_pos(payload: PosCheckoutInput, db: DbSession, _: Auth):
    customer = (
        ensure_customer(db, payload.customer_id)
        if payload.customer_id is not None
        else walk_in_customer(db)
    )
    order = Order(
        customer_id=customer.id,
        payment_method=payload.payment_method,
        amount_tendered=payload.amount_tendered,
        change_due=Decimal("0.00"),
        status="confirmed",
        total=Decimal("0.00"),
    )
    order_input = OrderInput(
        customer_id=customer.id,
        items=payload.items,
    )
    replace_order_items(db, order, order_input)

    if payload.payment_method == "dinheiro":
        if payload.amount_tendered is None:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail="Informe o valor recebido em dinheiro.",
            )
        if payload.amount_tendered < order.total:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail="Valor recebido insuficiente para concluir a venda.",
            )
        order.change_due = payload.amount_tendered - order.total
    elif payload.amount_tendered is not None:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail="Valor recebido só deve ser informado para pagamento em dinheiro.",
        )

    db.add(order)
    db.commit()
    return load_order(db, order.id)


@app.get("/pos/sales", response_model=list[OrderOut])
def list_pos_sales(db: DbSession, _: Auth):
    return db.scalars(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.payment_method.is_not(None))
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).all()


def reconciliation_output(batch: ReconciliationBatch) -> ReconciliationOut:
    report = json.loads(batch.report_json)
    return ReconciliationOut(
        id=batch.id,
        created_at=batch.created_at,
        pos_filename=batch.pos_filename,
        settlement_filename=batch.settlement_filename,
        summary=report["summary"],
        details=report["details"],
    )


def get_reconciliation(db: Session, batch_id: int) -> ReconciliationBatch:
    batch = db.get(ReconciliationBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Conciliação não encontrada.")
    return batch


@app.post(
    "/reconciliations",
    response_model=ReconciliationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_reconciliation(
    db: DbSession,
    _: Auth,
    pos_file: Annotated[UploadFile, File()],
    settlement_file: Annotated[UploadFile, File()],
):
    report = await reconcile(pos_file, settlement_file)
    summary = report["summary"]
    batch = ReconciliationBatch(
        pos_filename=report["pos_filename"],
        settlement_filename=report["settlement_filename"],
        sales_total=Decimal(summary["sales_total"]),
        settlement_total=Decimal(summary["settlement_total"]),
        fees_total=Decimal(summary["fees_total"]),
        net_total=Decimal(summary["net_total"]),
        difference_total=Decimal(summary["difference_total"]),
        report_json=json.dumps(
            {"summary": summary, "details": report["details"]},
            ensure_ascii=False,
        ),
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)
    return reconciliation_output(batch)


@app.get("/reconciliations", response_model=list[ReconciliationListOut])
def list_reconciliations(db: DbSession, _: Auth):
    return db.scalars(
        select(ReconciliationBatch).order_by(ReconciliationBatch.created_at.desc())
    ).all()


@app.get("/reconciliations/{batch_id}", response_model=ReconciliationOut)
def read_reconciliation(batch_id: int, db: DbSession, _: Auth):
    return reconciliation_output(get_reconciliation(db, batch_id))


@app.get("/reconciliations/{batch_id}/export")
def export_reconciliation(batch_id: int, db: DbSession, _: Auth):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter as openpyxl_column_letter

    report = reconciliation_output(get_reconciliation(db, batch_id))
    workbook: Any = Workbook()
    summary_sheet: Any = workbook.active
    if summary_sheet is None:
        raise HTTPException(status_code=500, detail="Não foi possível gerar a planilha.")
    summary_sheet.title = "Resumo"
    summary = report.summary
    summary_rows: list[tuple[str, str | int | Decimal]] = [
        ("Indicador", "Valor"),
        ("Total de vendas PDV", summary.sales_total),
        ("Total bruto recebido", summary.settlement_total),
        ("Taxas", summary.fees_total),
        ("Valor líquido recebido", summary.net_total),
        ("Diferença bruto recebido - vendas", summary.difference_total),
        ("Grupos conciliados", summary.matched),
        ("Pendências", summary.pending),
    ]
    for row in summary_rows:
        summary_sheet.append(row)

    headers = [
        "Data",
        "Operadora",
        "Forma de pagamento",
        "Vendas PDV",
        "Recebido bruto",
        "Taxas",
        "Recebido líquido",
        "Diferença",
        "Status",
    ]
    detail_sheet: Any = workbook.create_sheet("Conciliação")
    pending_sheet: Any = workbook.create_sheet("Pendências")
    for sheet in (detail_sheet, pending_sheet):
        sheet.append(headers)
    for item in report.details:
        values: list[str | float] = [
            item.date,
            item.operator,
            item.payment_method,
            float(item.sales_total),
            float(item.settlement_gross),
            float(item.fees),
            float(item.net_received),
            float(item.difference),
            item.status,
        ]
        detail_sheet.append(values)
        if item.status != "conciliado":
            pending_sheet.append(values)

    sheets: list[Any] = workbook.worksheets
    for sheet in sheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        for column_index, column in enumerate(sheet.columns, start=1):
            width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 36)
            sheet.column_dimensions[openpyxl_column_letter(column_index)].width = width

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="conciliacao-{batch_id}.xlsx"'
        },
    )
