import csv
import io
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import TypedDict

from fastapi import HTTPException, UploadFile


CENT = Decimal("0.01")
MAX_FILE_SIZE = 10 * 1024 * 1024
POS_COLUMNS = {"date", "operator", "payment_method", "amount"}
SETTLEMENT_COLUMNS = {
    "date",
    "operator",
    "payment_method",
    "gross_amount",
    "fee",
    "net_amount",
}


ReconciliationKey = tuple[str, str, str]


class SettlementAmounts(TypedDict):
    gross: Decimal
    fee: Decimal
    net: Decimal


class ReconciliationSummaryData(TypedDict):
    sales_total: str
    settlement_total: str
    fees_total: str
    net_total: str
    difference_total: str
    matched: int
    pending: int
    groups: int


class ReconciliationDetailData(TypedDict):
    date: str
    operator: str
    payment_method: str
    sales_total: str
    settlement_gross: str
    fees: str
    net_received: str
    difference: str
    status: str


class ReconciliationReport(TypedDict):
    pos_filename: str
    settlement_filename: str
    summary: ReconciliationSummaryData
    details: list[ReconciliationDetailData]


def _money(value: str, filename: str, line: int, column: str) -> Decimal:
    normalized = value.strip().replace("R$", "").replace("$", "").replace(" ", "")
    if not normalized:
        raise HTTPException(
            status_code=422,
            detail=f"{filename}, linha {line}: campo '{column}' está vazio.",
        )
    if "," in normalized and "." in normalized:
        if normalized.rfind(",") > normalized.rfind("."):
            normalized = normalized.replace(".", "").replace(",", ".")
        else:
            normalized = normalized.replace(",", "")
    elif "," in normalized:
        normalized = normalized.replace(",", ".")
    try:
        amount = Decimal(normalized).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise HTTPException(
            status_code=422,
            detail=f"{filename}, linha {line}: valor inválido em '{column}'.",
        )
    if not amount.is_finite() or amount < 0:
        raise HTTPException(
            status_code=422,
            detail=f"{filename}, linha {line}: '{column}' não pode ser negativo.",
        )
    return amount


def _date(value: str, filename: str, line: int) -> str:
    value = value.strip()
    for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, date_format).date().isoformat()
        except ValueError:
            continue
    raise HTTPException(
        status_code=422,
        detail=f"{filename}, linha {line}: data inválida; use AAAA-MM-DD ou DD/MM/AAAA.",
    )


async def _read_csv(upload: UploadFile, required: set[str]) -> list[dict[str, str]]:
    filename = upload.filename or "arquivo.csv"
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail=f"{filename}: envie um arquivo CSV.")
    content = await upload.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"{filename}: limite de 10 MB excedido.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail=f"{filename}: o CSV deve estar em UTF-8.")
    if not text.strip():
        raise HTTPException(status_code=422, detail=f"{filename}: arquivo CSV vazio.")

    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if reader.fieldnames is None:
        raise HTTPException(status_code=422, detail=f"{filename}: cabeçalho não encontrado.")
    reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]
    missing = required - set(reader.fieldnames)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"{filename}: colunas obrigatórias ausentes: {', '.join(sorted(missing))}.",
        )
    rows = [
        {key: value or "" for key, value in row.items() if key is not None}
        for row in reader
    ]
    if not rows:
        raise HTTPException(status_code=422, detail=f"{filename}: nenhum registro encontrado.")
    return rows


def _key(date: str, operator: str, payment_method: str) -> tuple[str, str, str]:
    return date, operator.strip().casefold(), payment_method.strip().casefold()


async def reconcile(
    pos_upload: UploadFile, settlement_upload: UploadFile
) -> ReconciliationReport:
    pos_filename = pos_upload.filename or "pdv.csv"
    settlement_filename = settlement_upload.filename or "recebimentos.csv"
    pos_rows = await _read_csv(pos_upload, POS_COLUMNS)
    settlement_rows = await _read_csv(settlement_upload, SETTLEMENT_COLUMNS)

    sales: defaultdict[ReconciliationKey, Decimal] = defaultdict(
        lambda: Decimal("0.00")
    )
    settlements: defaultdict[ReconciliationKey, SettlementAmounts] = defaultdict(
        lambda: {"gross": Decimal("0.00"), "fee": Decimal("0.00"), "net": Decimal("0.00")}
    )
    display: dict[ReconciliationKey, tuple[str, str, str]] = {}

    for line, row in enumerate(pos_rows, start=2):
        date = _date(row["date"], pos_filename, line)
        operator = (row["operator"] or "").strip()
        method = (row["payment_method"] or "").strip()
        if not operator or not method:
            raise HTTPException(
                status_code=422,
                detail=f"{pos_filename}, linha {line}: operadora e forma de pagamento são obrigatórias.",
            )
        key = _key(date, operator, method)
        display.setdefault(key, (date, operator, method))
        sales[key] += _money(row["amount"], pos_filename, line, "amount")

    for line, row in enumerate(settlement_rows, start=2):
        date = _date(row["date"], settlement_filename, line)
        operator = (row["operator"] or "").strip()
        method = (row["payment_method"] or "").strip()
        if not operator or not method:
            raise HTTPException(
                status_code=422,
                detail=f"{settlement_filename}, linha {line}: operadora e forma de pagamento são obrigatórias.",
            )
        key = _key(date, operator, method)
        display.setdefault(key, (date, operator, method))
        gross = _money(row["gross_amount"], settlement_filename, line, "gross_amount")
        fee = _money(row["fee"], settlement_filename, line, "fee")
        net = _money(row["net_amount"], settlement_filename, line, "net_amount")
        if abs(gross - fee - net) > CENT:
            raise HTTPException(
                status_code=422,
                detail=f"{settlement_filename}, linha {line}: valor líquido deve ser bruto menos taxa.",
            )
        settlements[key]["gross"] += gross
        settlements[key]["fee"] += fee
        settlements[key]["net"] += net

    details: list[ReconciliationDetailData] = []
    for key in sorted(set(sales) | set(settlements)):
        date, operator, method = display[key]
        sale_total = sales[key]
        receipt = settlements[key]
        difference = receipt["gross"] - sale_total
        if not sale_total:
            reconciliation_status = "sem_venda"
        elif not receipt["gross"]:
            reconciliation_status = "sem_recebimento"
        elif abs(difference) > CENT:
            reconciliation_status = "divergente"
        else:
            reconciliation_status = "conciliado"
        details.append(
            {
                "date": date,
                "operator": operator,
                "payment_method": method,
                "sales_total": f"{sale_total:.2f}",
                "settlement_gross": f"{receipt['gross']:.2f}",
                "fees": f"{receipt['fee']:.2f}",
                "net_received": f"{receipt['net']:.2f}",
                "difference": f"{difference:.2f}",
                "status": reconciliation_status,
            }
        )

    sales_total = sum(sales.values(), Decimal("0.00"))
    settlement_total = sum((row["gross"] for row in settlements.values()), Decimal("0.00"))
    fees_total = sum((row["fee"] for row in settlements.values()), Decimal("0.00"))
    net_total = sum((row["net"] for row in settlements.values()), Decimal("0.00"))
    return {
        "pos_filename": pos_filename[-255:],
        "settlement_filename": settlement_filename[-255:],
        "summary": {
            "sales_total": f"{sales_total:.2f}",
            "settlement_total": f"{settlement_total:.2f}",
            "fees_total": f"{fees_total:.2f}",
            "net_total": f"{net_total:.2f}",
            "difference_total": f"{settlement_total - sales_total:.2f}",
            "matched": sum(row["status"] == "conciliado" for row in details),
            "pending": sum(row["status"] != "conciliado" for row in details),
            "groups": len(details),
        },
        "details": details,
    }
