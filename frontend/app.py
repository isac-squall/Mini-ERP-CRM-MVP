import os
from decimal import Decimal
from typing import Any

import requests
import streamlit as st
from dotenv import load_dotenv


load_dotenv()
API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_USERNAME = os.getenv("API_USERNAME")
API_PASSWORD = os.getenv("API_PASSWORD")
AUTH = (API_USERNAME, API_PASSWORD) if API_USERNAME and API_PASSWORD else None

st.set_page_config(page_title="Mini ERP/CRM", page_icon="📦", layout="wide")
st.title("Mini ERP/CRM ")
st.caption(
    "Com PDV e conciliação de pagamentos, desenvolvido para demonstrar integração "
    "entre API, banco de dados e interface web."
)


def api(method: str, path: str, **kwargs: Any) -> Any:
    try:
        response = requests.request(
            method, f"{API_URL}{path}", auth=AUTH, timeout=10, **kwargs
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        detail = exc.response.text if exc.response is not None else str(exc)
        st.error(f"Falha ao acessar a API: {detail}")
        return None
    if response.status_code == 204:
        return True
    if response.headers.get("content-type", "").startswith(
        "application/vnd.openxmlformats-officedocument"
    ):
        return response.content
    return response.json()


def show_table(data: Any) -> None:
    dataframe: Any = getattr(st, "dataframe")
    dataframe(data, width="stretch", hide_index=True)


def integer_input(
    label: str, *, min_value: int, max_value: int, step: int = 1
) -> int:
    number_input: Any = getattr(st, "number_input")
    return int(
        number_input(
            label,
            min_value=min_value,
            max_value=max_value,
            step=step,
        )
    )


customers_tab, products_tab, orders_tab, pos_tab, reconciliation_tab = st.tabs(
    ["Clientes", "Produtos", "Pedidos", "PDV", "Conciliação PDV"]
)

with customers_tab:
    with st.form("new_customer", clear_on_submit=True):
        st.subheader("Novo cliente")
        name = str(st.text_input("Nome*"))
        email = str(st.text_input("E-mail"))
        phone = str(st.text_input("Telefone"))
        submitted = st.form_submit_button("Cadastrar cliente")
        if submitted:
            if not name.strip():
                st.error("Informe o nome do cliente.")
            else:
                data: dict[str, str | None] = {
                    "name": name.strip(),
                    "email": email or None,
                    "phone": phone or None,
                }
                if api("POST", "/customers", json=data):
                    st.success("Cliente cadastrado.")
                    st.rerun()
    st.subheader("Clientes cadastrados")
    customer_rows = api("GET", "/customers")
    if customer_rows is not None:
        show_table(customer_rows)
        if customer_rows:
            st.subheader("Remover cliente")
            customer_options = {
                f"{customer['name']} (#{customer['id']})": customer
                for customer in customer_rows
            }
            with st.form("delete_customer"):
                selected_customer = st.selectbox(
                    "Selecione o cliente",
                    list(customer_options),
                    key="customer_to_delete",
                )
                confirmed = st.checkbox("Confirmo que quero remover este cliente")
                delete_submitted = st.form_submit_button("Remover cliente")
                if delete_submitted:
                    if not confirmed:
                        st.error("Confirme a remoção antes de continuar.")
                    else:
                        customer = customer_options[selected_customer]
                        if api("DELETE", f"/customers/{customer['id']}"):
                            st.success(f"Cliente {customer['name']} removido.")
                            st.rerun()

with products_tab:
    with st.form("new_product", clear_on_submit=True):
        st.subheader("Novo produto")
        sku = st.text_input("SKU*")
        product_name = str(st.text_input("Nome do produto*"))
        price = st.number_input("Preço", min_value=0.0, step=0.01, format="%.2f")
        stock = st.number_input("Estoque inicial", min_value=0, step=1)
        submitted = st.form_submit_button("Cadastrar produto")
        if submitted:
            if not sku.strip() or not product_name.strip():
                st.error("SKU e nome são obrigatórios.")
            elif api(
                "POST",
                "/products",
                json={
                    "sku": sku.strip(),
                    "name": product_name.strip(),
                    "price": price,
                    "stock": stock,
                },
            ):
                st.success("Produto cadastrado.")
                st.rerun()
    st.subheader("Produtos cadastrados")
    product_rows = api("GET", "/products")
    if product_rows is not None:
        show_table(product_rows)
        if product_rows:
            st.subheader("Editar produto")
            product_options = {
                f"{product['name']} - {product['sku']} (#{product['id']})": product
                for product in product_rows
            }
            selected_product_label = st.selectbox(
                "Selecione o produto",
                list(product_options),
                key="product_to_edit",
            )
            selected_product = product_options[selected_product_label]
            with st.form("edit_product"):
                edit_sku = str(
                    st.text_input("SKU*", value=selected_product["sku"])
                )
                edit_name = str(
                    st.text_input(
                        "Nome do produto*",
                        value=selected_product["name"],
                    )
                )
                edit_price = st.number_input(
                    "Preço",
                    min_value=0.0,
                    step=0.01,
                    format="%.2f",
                    value=float(selected_product["price"]),
                )
                edit_stock = st.number_input(
                    "Estoque",
                    min_value=0,
                    step=1,
                    value=int(selected_product["stock"]),
                )
                edit_submitted = st.form_submit_button("Salvar alterações")
                if edit_submitted:
                    if not edit_sku.strip() or not edit_name.strip():
                        st.error("SKU e nome são obrigatórios.")
                    elif api(
                        "PUT",
                        f"/products/{selected_product['id']}",
                        json={
                            "sku": edit_sku.strip(),
                            "name": edit_name.strip(),
                            "price": edit_price,
                            "stock": edit_stock,
                        },
                    ):
                        st.success("Produto atualizado.")
                        st.rerun()

with orders_tab:
    customer_rows = api("GET", "/customers")
    product_rows = api("GET", "/products")
    st.subheader("Novo pedido")
    if customer_rows and product_rows:
        customer_options = {f"{c['name']} (#{c['id']})": c["id"] for c in customer_rows}
        product_options = {
            f"{p['name']} — estoque {p['stock']} (#{p['id']})": p
            for p in product_rows
            if p["stock"] > 0
        }
        if product_options:
            with st.form("new_order", clear_on_submit=True):
                selected_customer = st.selectbox("Cliente", list(customer_options))
                selected_product = st.selectbox("Produto", list(product_options))
                quantity = integer_input(
                    "Quantidade",
                    min_value=1,
                    max_value=product_options[selected_product]["stock"],
                )
                submitted = st.form_submit_button("Criar pedido")
                if submitted:
                    result = api(
                        "POST",
                        "/orders",
                        json={
                            "customer_id": customer_options[selected_customer],
                            "items": [
                                {
                                    "product_id": product_options[selected_product]["id"],
                                    "quantity": quantity,
                                }
                            ],
                        },
                    )
                    if result:
                        st.success(f"Pedido #{result['id']} criado.")
                        st.rerun()
        else:
            st.info("Não há produtos em estoque para criar pedidos.")
    else:
        st.info("Cadastre ao menos um cliente e um produto antes de criar pedidos.")

    st.subheader("Pedidos")
    order_rows = api("GET", "/orders")
    if order_rows is not None:
        show_table(order_rows)
        cancellable = [order for order in order_rows if order["status"] == "confirmed"]
        if cancellable:
            labels = {f"Pedido #{order['id']} — R$ {order['total']}": order["id"] for order in cancellable}
            with st.form("cancel_order"):
                selected_order = st.selectbox("Cancelar pedido", list(labels))
                submitted = st.form_submit_button("Cancelar e devolver estoque")
                if submitted:
                    result = api("POST", f"/orders/{labels[selected_order]}/cancel")
                    if result:
                        st.success("Pedido cancelado; estoque devolvido.")
                        st.rerun()

with pos_tab:
    st.subheader("Ponto de venda")
    if "pos_cart" not in st.session_state:
        st.session_state["pos_cart"] = {}
    if "pos_last_sale" not in st.session_state:
        st.session_state["pos_last_sale"] = None

    product_rows = api("GET", "/products")
    if product_rows is not None:
        available_products = [product for product in product_rows if product["stock"] > 0]
        search = str(
            st.text_input("Buscar por produto ou SKU", key="pos_search")
        ).strip().casefold()
        filtered_products = [
            product
            for product in available_products
            if search in product["name"].casefold() or search in product["sku"].casefold()
        ]
        if filtered_products:
            product_labels = {
                f"{product['sku']} · {product['name']} — R$ {product['price']} "
                f"(estoque {product['stock']})": product
                for product in filtered_products
            }
            with st.form("pos_add_item"):
                selected_label = st.selectbox("Produto", list(product_labels))
                selected_product = product_labels[selected_label]
                quantity = integer_input(
                    "Quantidade",
                    min_value=1,
                    max_value=selected_product["stock"],
                )
                add_item = st.form_submit_button("Adicionar ao carrinho")
            if add_item:
                cart = st.session_state["pos_cart"]
                product_id = selected_product["id"]
                current_quantity = cart.get(product_id, {}).get("quantity", 0)
                if current_quantity + quantity > selected_product["stock"]:
                    st.error("A quantidade no carrinho excede o estoque disponível.")
                else:
                    cart[product_id] = {
                        "product_id": product_id,
                        "sku": selected_product["sku"],
                        "name": selected_product["name"],
                        "price": str(selected_product["price"]),
                        "quantity": current_quantity + quantity,
                        "stock": selected_product["stock"],
                    }
                    st.rerun()
        elif available_products:
            st.info("Nenhum produto corresponde à busca.")
        else:
            st.info("Não há produtos disponíveis em estoque.")

        st.markdown("#### Carrinho")
        cart = st.session_state["pos_cart"]
        if cart:
            total = Decimal("0.00")
            for product_id, item in list(cart.items()):
                line_total = Decimal(item["price"]) * item["quantity"]
                total += line_total
                product_column, quantity_column, price_column, remove_column = st.columns(
                    [4, 1, 2, 1]
                )
                product_column.write(f"**{item['name']}** (`{item['sku']}`)")
                quantity_column.write(f"x {item['quantity']}")
                price_column.write(f"R$ {line_total:.2f}")
                if remove_column.button("Remover", key=f"pos_remove_{product_id}"):
                    del cart[product_id]
                    st.rerun()

            st.markdown(f"### Total: R$ {total:.2f}")
            customer_rows = api("GET", "/customers")
            customer_options = {"Consumidor final": None}
            if customer_rows:
                customer_options.update(
                    {
                        f"{customer['name']} (#{customer['id']})": customer["id"]
                        for customer in customer_rows
                        if customer["name"] != "Consumidor final"
                    }
                )
            customer_label = st.selectbox("Cliente", list(customer_options), key="pos_customer")
            payment_labels = {
                "Dinheiro": "dinheiro",
                "Cartão de crédito": "credito",
                "Cartão de débito": "debito",
                "PIX": "pix",
                "Voucher": "voucher",
            }
            payment_label = st.selectbox("Forma de pagamento", list(payment_labels))
            amount_tendered = None
            if payment_labels[payment_label] == "dinheiro":
                amount_tendered = float(
                    st.number_input(
                        "Valor recebido",
                        min_value=0.0,
                        value=float(total),
                        step=0.01,
                        format="%.2f",
                    )
                )
                if Decimal(str(amount_tendered)) < total:
                    st.warning("O valor recebido precisa cobrir o total da venda.")
            if st.button(
                "Finalizar venda",
                type="primary",
                disabled=(
                    payment_labels[payment_label] == "dinheiro"
                    and Decimal(str(amount_tendered)) < total
                ),
            ):
                result = api(
                    "POST",
                    "/pos/checkout",
                    json={
                        "customer_id": customer_options[customer_label],
                        "payment_method": payment_labels[payment_label],
                        "amount_tendered": amount_tendered,
                        "items": [
                            {"product_id": item["product_id"], "quantity": item["quantity"]}
                            for item in cart.values()
                        ],
                    },
                )
                if result:
                    st.session_state["pos_last_sale"] = result
                    st.session_state["pos_cart"] = {}
                    st.rerun()
        else:
            st.info("Adicione produtos para iniciar uma venda.")

    last_sale = st.session_state.get("pos_last_sale")
    if last_sale:
        st.success(
            f"Venda #{last_sale['id']} finalizada · Total R$ {last_sale['total']} · "
            f"Pagamento: {last_sale['payment_method']}"
        )
        if last_sale["payment_method"] == "dinheiro":
            st.info(f"Troco: R$ {last_sale['change_due']}")

    st.markdown("#### Vendas recentes")
    sales = api("GET", "/pos/sales")
    if sales:
        show_table(
            [
                {
                    "Venda": sale["id"],
                    "Data": sale["created_at"],
                    "Pagamento": sale["payment_method"],
                    "Total": sale["total"],
                    "Status": sale["status"],
                }
                for sale in sales[:20]
            ]
        )

with reconciliation_tab:
    st.subheader("Importar arquivos para conciliação")
    st.caption(
        "A comparação agrupa por data, operadora e forma de pagamento. "
        "Use a mesma data de referência nos dois arquivos."
    )
    st.code(
        "PDV: date,operator,payment_method,amount\n"
        "Extrato: date,operator,payment_method,gross_amount,fee,net_amount"
    )
    st.caption(
        "Datas aceitas: AAAA-MM-DD ou DD/MM/AAAA. Valores podem usar ponto ou vírgula decimal."
    )
    pos_file = st.file_uploader("Arquivo de vendas do PDV (.csv)", type=["csv"], key="pos_csv")
    settlement_file = st.file_uploader(
        "Arquivo de recebimentos (.csv)", type=["csv"], key="settlement_csv"
    )
    if st.button(
        "Conciliar arquivos",
        type="primary",
        disabled=pos_file is None or settlement_file is None,
    ) and pos_file is not None and settlement_file is not None:
        result = api(
            "POST",
            "/reconciliations",
            files={
                "pos_file": (pos_file.name, pos_file.getvalue(), "text/csv"),
                "settlement_file": (
                    settlement_file.name,
                    settlement_file.getvalue(),
                    "text/csv",
                ),
            },
        )
        if result:
            st.success(f"Conciliação #{result['id']} concluída.")
            st.rerun()

    st.subheader("Histórico e dashboard")
    batches = api("GET", "/reconciliations")
    if batches:
        batch_options = {
            f"#{batch['id']} · {batch['created_at']} · {batch['pos_filename']}": batch["id"]
            for batch in batches
        }
        selected_batch = st.selectbox("Conciliação", list(batch_options))
        batch_id = batch_options[selected_batch]
        report = api("GET", f"/reconciliations/{batch_id}")
        if report:
            summary = report["summary"]
            metric1, metric2, metric3, metric4 = st.columns(4)
            metric1.metric("Vendas PDV", f"R$ {summary['sales_total']}")
            metric2.metric("Recebido bruto", f"R$ {summary['settlement_total']}")
            metric3.metric("Taxas", f"R$ {summary['fees_total']}")
            metric4.metric("Pendências", summary["pending"])
            st.metric("Diferença (bruto recebido - PDV)", f"R$ {summary['difference_total']}")
            show_table(report["details"])
            export = api("GET", f"/reconciliations/{batch_id}/export")
            if export:
                st.download_button(
                    "Exportar relatório Excel",
                    data=export,
                    file_name=f"conciliacao-{batch_id}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
    elif batches is not None:
        st.info("Ainda não há conciliações. Importe os dois CSVs acima para começar.")
