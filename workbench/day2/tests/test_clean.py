"""2일차 정제 결과 검증 — workbench/day2/rules/정제규칙.md의 실행 가능한 판.

대상: workbench/day2/outputs/d2_buyers_clean.csv (scripts/clean_buyers.py가 만든다)
실행: uv run pytest -q
"""

from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[3]
CLEAN = ROOT / "workbench/day2/outputs/d2_buyers_clean.csv"
SRC = ROOT / "data/checkpoints/d2_start.xlsx"


@pytest.fixture(scope="module")
def clean() -> pd.DataFrame:
    assert CLEAN.exists(), "먼저 uv run python scripts/clean_buyers.py 를 실행할 것"
    return pd.read_csv(CLEAN, encoding="utf-8-sig")


@pytest.fixture(scope="module")
def raw() -> pd.DataFrame:
    return pd.read_excel(SRC, sheet_name="buyers")


def test_row_count(clean, raw):
    """150행 — 원천 buyers와 같은 수."""
    assert len(clean) == 150
    assert len(clean) == len(raw)


def test_buyer_id_unique(clean, raw):
    """buyer_id는 첫 열 · 빈칸 없음 · 유일 · 원천과 같은 집합."""
    assert clean.columns[0] == "buyer_id"
    assert clean.buyer_id.notna().all()
    assert clean.buyer_id.is_unique
    assert set(clean.buyer_id) == set(raw.buyer_id)


def test_currency_four_kinds(clean):
    """1칸: ccy_clean은 USD · EUR · JPY · CNY 4종뿐."""
    assert set(clean.ccy_clean) == {"USD", "EUR", "JPY", "CNY"}
    assert clean.ccy_clean.notna().all()


def test_currency_mapping_matches_raw(clean, raw):
    """1칸: 원천 표기별로 정해진 표준 코드로 바뀌었다(예: US$ → USD, RMB → CNY)."""
    m = raw[["buyer_id", "currency"]].merge(clean[["buyer_id", "ccy_clean"]], on="buyer_id")
    expected = {"USD": "USD", "US$": "USD", "usd": "USD", "EUR": "EUR", "euro": "EUR",
                "JPY": "JPY", "yen": "JPY", "CNY": "CNY", "RMB": "CNY"}
    assert (m.currency.str.strip().map(expected) == m.ccy_clean).all()


@pytest.mark.parametrize("col", ["amt_num", "ar_balance_usd"])
def test_amounts_numeric_nonnegative(clean, col):
    """2칸: 금액은 모두 숫자이고 빈칸 없이 0 이상."""
    assert pd.api.types.is_numeric_dtype(clean[col])
    assert clean[col].notna().all()
    assert (clean[col] >= 0).all()


def test_b072_unit_flag(clean):
    """4칸: B072(euro 8,320,000, 한도 USD 10,000)는 unit_flag=1, 잔액 ÷1,000 → 8,320."""
    r = clean.set_index("buyer_id").loc["B072"]
    assert r.unit_flag == 1
    assert r.amt_num == pytest.approx(8320)
    assert r.ar_balance_usd <= 10 * 10000          # 바로잡은 뒤에는 한도 × 10 이하


def test_unit_flag_only_b072(clean):
    """4칸: USD로 환산해 판정하면 엔화 · 위안화 큰 숫자는 걸리지 않는다 — 이번 데이터에서는 B072 한 건."""
    assert clean.loc[clean.unit_flag == 1, "buyer_id"].tolist() == ["B072"]
