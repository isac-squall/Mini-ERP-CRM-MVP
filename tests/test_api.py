from collections.abc import Iterator
from io import BytesIO
from typing import Any, Protocol, cast

import pytest
from fastapi.testclient import TestClient as FastAPITestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.app.database import Base, get_db
from api.app.main import app


class ApiResponse(Protocol):
    status_code: int
    headers: dict[str, str]
    content: bytes

    def json(self) -> Any: ...


class ApiTestClient(Protocol):
    def get(self, url: str) -> ApiResponse: ...

    def post(
        self, url: str, *, json: Any = None, files: Any = None
    ) -> ApiResponse: ...

    def put(self, url: str, *, json: Any = None) -> ApiResponse: ...

    def delete(self, url: str) -> ApiResponse: ...


@pytest.fixture
def client() -> Iterator[ApiTestClient]:
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(
        bind=test_engine, autoflush=False, expire_on_commit=False
    )
    Base.metadata.create_all(bind=test_engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with FastAPITestClient(app) as test_client:
        yield cast(ApiTestClient, test_client)
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


def setup_customer_and_product(
    client: ApiTestClient, stock: int = 5
) -> tuple[dict[str, Any], dict[str, Any]]:
    customer = client.post("/customers", json={"name": "Ada"}).json()
    product = client.post(
        "/products",
        json={"sku": "SKU-1", "name": "Teclado", "price": "99.90", "stock": stock},
    ).json()
    return customer, product


def test_customer_can_be_deleted_when_it_has_no_orders(client: ApiTestClient):
    customer = client.post("/customers", json={"name": "Cliente removível"}).json()

    response = client.delete(f"/customers/{customer['id']}")

    assert response.status_code == 204
    assert client.get(f"/customers/{customer['id']}").status_code == 404


def test_product_can_be_updated(client: ApiTestClient):
    _, product = setup_customer_and_product(client)

    response = client.put(
        f"/products/{product['id']}",
        json={"sku": "SKU-EDITADO", "name": "Teclado mecânico", "price": "149.90", "stock": 8},
    )

    assert response.status_code == 200
    assert response.json()["sku"] == "SKU-EDITADO"
    assert response.json()["name"] == "Teclado mecânico"
    assert response.json()["price"] == "149.90"
    assert response.json()["stock"] == 8


def test_customer_with_orders_cannot_be_deleted(client: ApiTestClient):
    customer, product = setup_customer_and_product(client)
    client.post(
        "/orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": product["id"], "quantity": 1}],
        },
    )

    response = client.delete(f"/customers/{customer['id']}")

    assert response.status_code == 409
    assert client.get(f"/customers/{customer['id']}").status_code == 200


def test_order_creation_decrements_stock_and_cancel_restores_it(client: ApiTestClient):
    customer, product = setup_customer_and_product(client)

    response = client.post(
        "/orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": product["id"], "quantity": 2}],
        },
    )

    assert response.status_code == 201
    assert response.json()["total"] == "199.80"
    assert client.get(f"/products/{product['id']}").json()["stock"] == 3

    cancelled = client.post(f"/orders/{response.json()['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.get(f"/products/{product['id']}").json()["stock"] == 5


def test_order_rejects_insufficient_stock_without_partial_changes(client: ApiTestClient):
    customer, product = setup_customer_and_product(client, stock=1)

    response = client.post(
        "/orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": product["id"], "quantity": 2}],
        },
    )

    assert response.status_code == 409
    assert client.get(f"/products/{product['id']}").json()["stock"] == 1
    assert client.get("/orders").json() == []


def test_order_update_replaces_lines_and_reconciles_stock(client: ApiTestClient):
    customer, first_product = setup_customer_and_product(client, stock=5)
    second_product = client.post(
        "/products",
        json={"sku": "SKU-2", "name": "Mouse", "price": "25.00", "stock": 4},
    ).json()
    order = client.post(
        "/orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": first_product["id"], "quantity": 2}],
        },
    ).json()

    response = client.put(
        f"/orders/{order['id']}",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": second_product["id"], "quantity": 3}],
        },
    )

    assert response.status_code == 200
    assert response.json()["total"] == "75.00"
    assert client.get(f"/products/{first_product['id']}").json()["stock"] == 5
    assert client.get(f"/products/{second_product['id']}").json()["stock"] == 1


def test_cannot_cancel_order_twice(client: ApiTestClient):
    customer, product = setup_customer_and_product(client)
    order = client.post(
        "/orders",
        json={
            "customer_id": customer["id"],
            "items": [{"product_id": product["id"], "quantity": 1}],
        },
    ).json()

    assert client.post(f"/orders/{order['id']}/cancel").status_code == 200
    assert client.post(f"/orders/{order['id']}/cancel").status_code == 409
    assert client.get(f"/products/{product['id']}").json()["stock"] == 5


def test_reconciliation_groups_rows_finds_missing_and_mismatched_payments(
    client: ApiTestClient,
):
    pos_csv = (
        "date;operator;payment_method;amount\n"
        "2026-11-28;Acquirer A;credit;100,00\n"
        "2026-11-28;Acquirer A;credit;50,00\n"
        "2026-11-28;Acquirer B;debit;20,00\n"
    )
    settlement_csv = (
        "date;operator;payment_method;gross_amount;fee;net_amount\n"
        "28/11/2026;Acquirer A;credit;148,00;4,50;143,50\n"
        "28/11/2026;Acquirer C;pix;10,00;0,00;10,00\n"
    )

    response = client.post(
        "/reconciliations",
        files={
            "pos_file": ("pdv.csv", pos_csv.encode(), "text/csv"),
            "settlement_file": ("extrato.csv", settlement_csv.encode(), "text/csv"),
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["summary"]["sales_total"] == "170.00"
    assert body["summary"]["settlement_total"] == "158.00"
    assert body["summary"]["fees_total"] == "4.50"
    assert body["summary"]["pending"] == 3
    statuses = {row["operator"]: row["status"] for row in body["details"]}
    assert statuses == {
        "Acquirer A": "divergente",
        "Acquirer B": "sem_recebimento",
        "Acquirer C": "sem_venda",
    }

    history = client.get("/reconciliations")
    assert history.status_code == 200
    assert history.json()[0]["id"] == body["id"]


def test_reconciliation_rejects_inconsistent_settlement_amounts(client: ApiTestClient):
    pos_csv = "date,operator,payment_method,amount\n2026-11-28,A,credit,100.00\n"
    settlement_csv = (
        "date,operator,payment_method,gross_amount,fee,net_amount\n"
        "2026-11-28,A,credit,100.00,2.00,99.00\n"
    )
    response = client.post(
        "/reconciliations",
        files={
            "pos_file": ("pdv.csv", pos_csv.encode(), "text/csv"),
            "settlement_file": ("extrato.csv", settlement_csv.encode(), "text/csv"),
        },
    )

    assert response.status_code == 422
    assert client.get("/reconciliations").json() == []


def test_reconciliation_exports_excel_with_pending_sheet(client: ApiTestClient):
    pos_csv = "date,operator,payment_method,amount\n2026-11-28,A,credit,100.00\n"
    settlement_csv = (
        "date,operator,payment_method,gross_amount,fee,net_amount\n"
        "2026-11-28,A,credit,98.00,2.00,96.00\n"
    )
    created = client.post(
        "/reconciliations",
        files={
            "pos_file": ("pdv.csv", pos_csv.encode(), "text/csv"),
            "settlement_file": ("extrato.csv", settlement_csv.encode(), "text/csv"),
        },
    )

    exported = client.get(f"/reconciliations/{created.json()['id']}/export")

    assert exported.status_code == 200
    assert "spreadsheetml" in exported.headers["content-type"]
    assert exported.content[:2] == b"PK"
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(exported.content), read_only=True)
    assert workbook.sheetnames == ["Resumo", "Conciliação", "Pendências"]
    assert workbook["Pendências"].max_row == 2


def test_pos_checkout_records_sale_calculates_change_and_decrements_stock(
    client: ApiTestClient,
):
    product = client.post(
        "/products",
        json={"sku": "POS-1", "name": "Café", "price": "12.50", "stock": 4},
    ).json()

    response = client.post(
        "/pos/checkout",
        json={
            "payment_method": "dinheiro",
            "amount_tendered": "30.00",
            "items": [{"product_id": product["id"], "quantity": 2}],
        },
    )

    assert response.status_code == 201
    sale = response.json()
    assert sale["payment_method"] == "dinheiro"
    assert sale["total"] == "25.00"
    assert sale["change_due"] == "5.00"
    assert sale["customer_id"] > 0
    assert client.get(f"/products/{product['id']}").json()["stock"] == 2
    assert [row["id"] for row in client.get("/pos/sales").json()] == [sale["id"]]


def test_pos_rejects_insufficient_cash_without_decrementing_stock(
    client: ApiTestClient,
):
    product = client.post(
        "/products",
        json={"sku": "POS-2", "name": "Chá", "price": "15.00", "stock": 3},
    ).json()

    response = client.post(
        "/pos/checkout",
        json={
            "payment_method": "dinheiro",
            "amount_tendered": "10.00",
            "items": [{"product_id": product["id"], "quantity": 1}],
        },
    )

    assert response.status_code == 422
    assert client.get(f"/products/{product['id']}").json()["stock"] == 3
    assert client.get("/pos/sales").json() == []


def test_pos_requires_cash_received_only_for_cash_sales(client: ApiTestClient):
    product = client.post(
        "/products",
        json={"sku": "POS-3", "name": "Suco", "price": "8.00", "stock": 2},
    ).json()
    payload: dict[str, Any] = {
        "payment_method": "pix",
        "amount_tendered": "8.00",
        "items": [{"product_id": product["id"], "quantity": 1}],
    }

    response = client.post("/pos/checkout", json=payload)

    assert response.status_code == 422
    assert client.get(f"/products/{product['id']}").json()["stock"] == 2
