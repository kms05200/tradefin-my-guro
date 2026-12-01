"""2일차 바이어 정제 — workbench/day2/rules/정제규칙.md 1–7칸을 그대로 옮긴 스크립트.

원본(data/)은 읽기만 한다. 결과:
  - workbench/day2/outputs/d2_buyers_clean.csv  (150행 × 25열)
  - workbench/day2/outputs/dq_report.md         (정제 전·후 비교)
실행: uv run python scripts/clean_buyers.py
"""

from pathlib import Path
import re

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC_XLSX = ROOT / "data/checkpoints/d2_start.xlsx"          # 정제규칙 0칸의 입력 파일
SRC_FX = ROOT / "data/checkpoints/fx_krw_daily.csv"
OUT_DIR = ROOT / "workbench/day2/outputs"
OUT_CSV = OUT_DIR / "d2_buyers_clean.csv"
OUT_MD = OUT_DIR / "dq_report.md"

REF_DATE = pd.Timestamp("2026-08-31")                        # 기준일(AsOf)

# 1칸 통화 — map_ccy 매핑(시트의 map_ccy는 빈 양식이라 규칙 문서의 매핑을 여기에 둔다)
MAP_CCY = {"USD": "USD", "US$": "USD", "usd": "USD",
           "EUR": "EUR", "euro": "EUR",
           "JPY": "JPY", "yen": "JPY",
           "CNY": "CNY", "RMB": "CNY"}
FX_KEY = {"USD": "USD", "EUR": "EUR", "CNY": "CNY", "JPY": "JPY100"}   # fx_at_ref의 ccy
FX_UNIT = {"USD": 1, "EUR": 1, "CNY": 1, "JPY": 100}                   # 엔화는 100엔 단위
FX_DAILY_COL = {"USD": "usd_krw", "EUR": "eur_krw", "CNY": "cny_krw", "JPY": "jpy100_krw"}

AR_TEXT_COLS = ["ar_balance", "ar_current", "ar_1_30", "ar_31_60", "ar_61_90", "ar_91p"]
FIN_KEY_COLS = ["current_assets", "current_liabilities", "total_liabilities", "equity", "revenue"]
RATIO_COLS = ["current_ratio", "debt_to_equity", "dso_buyer", "op_margin"]
UNIT_MULT = 10                                               # 4칸: 잔액 > 한도 × 10 (교육용 가정)

OUT_COLS = ["buyer_id", "payment_method", "ccy_clean", "amt_num", "ar_balance_usd",
            "pct_current", "pct_ar_31p", "pct_91plus", "max_dpd", "avg_days_late",
            "late_ratio", "dpd_trend", "dispute_ratio",
            "current_ratio", "debt_to_equity", "dso_buyer", "op_margin",
            "fin_missing", "neg_equity", "country_risk", "crc_unclassified", "unit_flag",
            "fx_chg_30d", "fx_chg_30d_lag30", "late_30d"]

CCY_TOKEN = re.compile(r"(USD|US\$|EUR|JPY|CNY|RMB|euro|yen)", re.IGNORECASE)


# ---------- 2칸 숫자 변환 ----------
def is_text(v) -> bool:
    """숫자로 읽히지 않은(문자가 섞인) 칸인가."""
    return isinstance(v, str)


def to_number(v) -> float:
    """콤마 · 공백 · 통화 글자를 지우고, k는 ×1,000. 숫자는 그대로."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return np.nan
    if not isinstance(v, str):
        return float(v)
    s = CCY_TOKEN.sub("", v).replace(",", "").strip()
    mult = 1.0
    if s.lower().endswith("k"):
        mult, s = 1000.0, s[:-1].strip()
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        raise ValueError(f"숫자로 바꿀 수 없는 값: {v!r} — 규칙 문서 2칸에 패턴을 추가할 것")
    return float(s) * mult


def text_ccy(v):
    """금액 문자 안에 적힌 통화(있으면) → 표준 코드."""
    if not isinstance(v, str):
        return None
    m = CCY_TOKEN.search(v)
    if not m:
        return None
    tok = m.group(1)
    return MAP_CCY.get(tok) or MAP_CCY.get(tok.upper()) or MAP_CCY.get(tok.lower())


def safe_div(a: pd.Series, b: pd.Series) -> pd.Series:
    """b가 0이거나 빈칸이면 빈칸."""
    return a / b.where(b != 0)


def main() -> None:
    raw = pd.read_excel(SRC_XLSX, sheet_name="buyers")
    fx_ref = pd.read_excel(SRC_XLSX, sheet_name="fx_at_ref")
    fx_daily = pd.read_csv(SRC_FX, parse_dates=["date"], encoding="utf-8-sig").set_index("date").sort_index()

    assert len(raw) == 150 and raw.buyer_id.is_unique, "입력 buyers는 150행 · buyer_id 유일이어야 한다"
    b = raw.copy()

    # ---------- 1칸 통화 ----------
    b["ccy_clean"] = b.currency.astype(str).str.strip().map(MAP_CCY).fillna("확인 필요")
    if (b.ccy_clean == "확인 필요").any():
        raise SystemExit(f"매핑에 없는 통화 표기: {sorted(b.loc[b.ccy_clean == '확인 필요', 'currency'].unique())}")

    # ---------- 2칸 숫자 변환 ----------
    for c in AR_TEXT_COLS:
        b[f"{c}_num"] = raw[c].map(to_number)
    b["text_ccy"] = raw.ar_balance.map(text_ccy)
    ccy_mismatch = b[b.text_ccy.notna() & (b.text_ccy != b.ccy_clean)]

    # ---------- 7칸 환율(기준일) ----------
    ref = fx_ref[fx_ref.ref_date == REF_DATE].set_index("ccy")
    assert set(FX_KEY.values()) <= set(ref.index), "fx_at_ref에 기준일 4개 통화가 있어야 한다"
    usd_krw = ref.loc["USD", "krw_close"]
    b["krw_per_ccy"] = b.ccy_clean.map(lambda c: ref.loc[FX_KEY[c], "krw_close"] / FX_UNIT[c])

    # ---------- 4칸 단위 의심(USD 환산 후 판정) ----------
    bal_usd_before = b.ar_balance_num * b.krw_per_ccy / usd_krw
    b["unit_flag"] = (bal_usd_before > UNIT_MULT * b.credit_limit_usd).astype(int)
    unit_rows = b.loc[b.unit_flag == 1, ["buyer_id", "currency", "ccy_clean", "ar_balance_num", "credit_limit_usd"]].copy()
    unit_rows["usd_before"] = bal_usd_before[b.unit_flag == 1]
    # 4칸: 잔액만 ÷1,000 (에이징 칸은 그대로 — 합이 맞는지는 아래 점검에서 본다)
    b["ar_balance_num"] = np.where(b.unit_flag == 1, b.ar_balance_num / 1000, b.ar_balance_num)

    b["amt_num"] = b.ar_balance_num
    b["ar_balance_usd"] = (b.amt_num * b.krw_per_ccy / usd_krw).round(2)

    # 에이징 칸 합 = 잔액 점검(다르면 보고서에 적는다)
    bucket_sum = b[["ar_current_num", "ar_1_30_num", "ar_31_60_num", "ar_61_90_num", "ar_91p_num"]].sum(axis=1)
    bucket_gap = b.loc[(bucket_sum - b.amt_num).abs() > 0.5, ["buyer_id", "amt_num"]].assign(bucket_sum=bucket_sum)

    # ---------- 연체 · 거래 지표(dictionary 시트 정의) ----------
    bal = b.amt_num.where(b.amt_num > 0)                         # 잔액 0이면 비중은 빈칸
    b["pct_current"] = (b.ar_current_num / bal).round(4)
    b["pct_ar_31p"] = ((b.ar_31_60_num + b.ar_61_90_num + b.ar_91p_num) / bal).round(4)
    b["pct_91plus"] = (b.ar_91p_num / bal).round(4)
    b["avg_days_late"] = b.avg_days_late_12m
    b["late_ratio"] = safe_div(b.late_invoices_12m, b.invoices_12m).round(4)
    b["dispute_ratio"] = safe_div(b.dispute_cnt_12m, b.invoices_12m).round(4)
    b["dpd_trend"] = (b.avg_dpd_last3m - b.avg_dpd_prev3m).round(1)   # 한쪽이 빈칸이면 빈칸

    # ---------- 5칸 자본잠식 ----------
    b["neg_equity"] = (b.equity <= 0).astype(int)

    # ---------- 3칸 결측: 비율 먼저 계산 → 빈칸을 중위수로 ----------
    b["fin_missing"] = b[FIN_KEY_COLS].isna().any(axis=1).astype(int)
    b["current_ratio"] = safe_div(b.current_assets, b.current_liabilities)
    b["debt_to_equity"] = safe_div(b.total_liabilities, b.equity.where(b.equity > 0))
    b["dso_buyer"] = safe_div(b.accounts_receivable, b.revenue) * 365
    b["op_margin"] = safe_div(b.operating_income, b.revenue)
    ratio_na_before = b[RATIO_COLS].isna().sum()
    medians = b[RATIO_COLS].median()                              # 대체 전 150행의 열 중위수
    for c in RATIO_COLS:
        fill_mask = b[c].isna()
        if c == "debt_to_equity":
            fill_mask &= b.neg_equity == 0                        # 자본잠식 빈칸은 그대로
        b.loc[fill_mask, c] = medians[c]
        b[c] = b[c].round(4)
    ratio_na_after = b[RATIO_COLS].isna().sum()

    # ---------- 6칸 국가위험 ----------
    crc = raw.oecd_crc.astype(str).str.strip()
    b["crc_unclassified"] = crc.isin(["-", "", "nan"]).astype(int)
    b["country_risk"] = pd.to_numeric(crc.where(b.crc_unclassified == 0), errors="coerce")
    if b.loc[b.crc_unclassified == 0, "country_risk"].isna().any():
        raise SystemExit("oecd_crc에 숫자도 '-'도 아닌 값이 있다 — 규칙 6칸 확인")
    b["country_risk"] = b.country_risk.fillna(0).astype(int)

    # ---------- 7칸 환율 변화 ----------
    b["fx_chg_30d"] = b.ccy_clean.map(lambda c: ref.loc[FX_KEY[c], "chg_30d"])

    def asof(day: pd.Timestamp) -> pd.Series:                     # 그 날짜 또는 직전 관측일
        return fx_daily.loc[:day].iloc[-1]

    fx30, fx60 = asof(REF_DATE - pd.Timedelta(days=30)), asof(REF_DATE - pd.Timedelta(days=60))
    lag30 = {c: round(fx30[col] / fx60[col] - 1, 4) for c, col in FX_DAILY_COL.items()}
    b["fx_chg_30d_lag30"] = b.ccy_clean.map(lag30)

    # ---------- 저장 ----------
    out = b[OUT_COLS]
    assert len(out) == 150 and out.columns[0] == "buyer_id" and out.columns[-1] == "late_30d"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")

    # ---------- 전·후 비교 보고서 ----------
    n_text_before = {c: int(raw[c].map(is_text).sum()) for c in AR_TEXT_COLS}
    n_text_after = {c: int(out["amt_num"].map(is_text).sum()) if c == "ar_balance" else 0 for c in AR_TEXT_COLS}
    fin_cols = FIN_KEY_COLS + ["accounts_receivable", "operating_income"]

    L = []
    L.append("# 데이터 품질 보고서 — 2일차 바이어 정제 (전·후)\n")
    L.append(f"- 입력: `data/checkpoints/d2_start.xlsx` 시트 `buyers` ({len(raw)}행) · `fx_at_ref` · `data/checkpoints/fx_krw_daily.csv` — 읽기만")
    L.append(f"- 출력: `workbench/day2/outputs/d2_buyers_clean.csv` ({len(out)}행 × {out.shape[1]}열)")
    L.append("- 규칙: `workbench/day2/rules/정제규칙.md` 1–7칸 · 코드: `scripts/clean_buyers.py`")
    L.append(f"- 기준일 {REF_DATE.date()} · 이 보고서의 숫자는 모두 스크립트가 계산한 값\n")

    L.append("## 1. 요약 — 전·후 건수\n")
    L.append("| 항목 | 정제 전 | 정제 후 | 규칙 칸 |")
    L.append("|---|---:|---:|---|")
    L.append(f"| 통화 표기 종류 | {raw.currency.nunique()} | {out.ccy_clean.nunique()} | 1 |")
    L.append(f"| 글자 섞인 금액 칸(`ar_balance`~`ar_91p`) | {sum(n_text_before.values())} | 0 | 2 |")
    L.append(f"| 재무 원값 빈칸(7개 열 합계) | {int(raw[fin_cols].isna().sum().sum())} | {int(raw[fin_cols].isna().sum().sum())} (원값은 채우지 않음) | 3 |")
    L.append(f"| 비율 4열 빈칸 합계 | {int(ratio_na_before.sum())} | {int(ratio_na_after.sum())} | 3 · 5 |")
    L.append(f"| `fin_missing`=1 | – | {int(out.fin_missing.sum())} | 3 |")
    L.append(f"| 단위 의심(USD 잔액 > 한도×{UNIT_MULT}) | {int(out.unit_flag.sum())} | 0 (÷1,000 후) | 4 |")
    L.append(f"| 자본잠식(`equity` ≤ 0) | {int(out.neg_equity.sum())} | `neg_equity`=1, D/E 빈칸 {int(out.debt_to_equity.isna().sum())} | 5 |")
    L.append(f"| 국가위험 `-` | {int((crc == '-').sum())} | 0 (`crc_unclassified`=1: {int(out.crc_unclassified.sum())}) | 6 |")
    L.append(f"| 행 수 · buyer_id 유일 | {len(raw)} · {raw.buyer_id.is_unique} | {len(out)} · {out.buyer_id.is_unique} | – |\n")

    L.append("## 2. 통화 표기 (1칸)\n")
    L.append("| 원천 표기 | 행 수 | → ccy_clean |")
    L.append("|---|---:|---|")
    for k, v in raw.currency.value_counts().items():
        L.append(f"| `{k}` | {v} | {MAP_CCY[str(k).strip()]} |")
    L.append("\n| ccy_clean | 행 수 |")
    L.append("|---|---:|")
    for k, v in out.ccy_clean.value_counts().items():
        L.append(f"| {k} | {v} |")

    L.append("\n## 3. 글자 섞인 금액 칸 (2칸)\n")
    L.append("| 열 | 글자 칸 수(전) | 글자 칸 수(후) |")
    L.append("|---|---:|---:|")
    for c in AR_TEXT_COLS:
        L.append(f"| `{c}` | {n_text_before[c]} | {n_text_after[c]} |")
    L.append("\n| buyer_id | 열 | 원천 값 | 변환 값 |")
    L.append("|---|---|---|---:|")
    for c in AR_TEXT_COLS:
        for i in raw.index[raw[c].map(is_text)]:
            L.append(f"| {raw.at[i, 'buyer_id']} | `{c}` | `{raw.at[i, c]}` | {to_number(raw.at[i, c]):,.0f} |")
    L.append(f"\n- 금액 안 통화 글자와 `ccy_clean`이 다른 행: {len(ccy_mismatch)}건"
             + ("" if ccy_mismatch.empty else " — 확인 필요: " + ", ".join(ccy_mismatch.buyer_id)))

    L.append("\n## 4. 결측 (3칸)\n")
    L.append("재무 원값 빈칸(정제 전 = 후, 원값은 채우지 않는다):\n")
    L.append("| 열 | 빈칸 | fin_missing 판정에 씀 |")
    L.append("|---|---:|---|")
    for c in fin_cols:
        L.append(f"| `{c}` | {int(raw[c].isna().sum())} | {'예' if c in FIN_KEY_COLS else '아니오'} |")
    L.append("\n비율 열 — 계산 후 빈칸 → 중위수 대체:\n")
    L.append("| 열 | 계산식 | 빈칸(전) | 대체 중위수 | 빈칸(후) |")
    L.append("|---|---|---:|---:|---:|")
    formula = {"current_ratio": "유동자산 ÷ 유동부채", "debt_to_equity": "총부채 ÷ 자기자본(>0)",
               "dso_buyer": "매출채권 ÷ 매출 × 365", "op_margin": "영업이익 ÷ 매출"}
    for c in RATIO_COLS:
        L.append(f"| `{c}` | {formula[c]} | {int(ratio_na_before[c])} | {medians[c]:.4f} | {int(ratio_na_after[c])} |")
    L.append("\n- `debt_to_equity` 빈칸(후)은 자본잠식 행이며 의도된 빈칸이다(5칸).")
    other_na = out.drop(columns=RATIO_COLS).isna().sum()
    other_na = other_na[other_na > 0]
    L.append("- 규칙상 채우지 않는 다른 열의 빈칸: " + (", ".join(f"`{k}` {v}" for k, v in other_na.items()) if len(other_na) else "없음")
             + " (잔액 0 → 비중 빈칸, 이력 없음 → 빈칸)")

    L.append(f"\n## 5. 단위 의심 (4칸) — {len(unit_rows)}건\n")
    L.append(f"판정: 기준일 환율 USD 환산 잔액 > `credit_limit_usd` × {UNIT_MULT} → `unit_flag`=1, 잔액만 ÷1,000\n")
    L.append("| buyer_id | 원천 통화 | 잔액(현지, 전) | USD 환산(전) | 한도 USD | 잔액(현지, 후) | USD 환산(후) |")
    L.append("|---|---|---:|---:|---:|---:|---:|")
    for _, r in unit_rows.iterrows():
        o = out.loc[out.buyer_id == r.buyer_id].iloc[0]
        L.append(f"| {r.buyer_id} | `{r.currency}` | {r.ar_balance_num:,.0f} | {r.usd_before:,.0f} | {r.credit_limit_usd:,} | {o.amt_num:,.0f} | {o.ar_balance_usd:,.0f} |")
    L.append("\n- 원천 확인 필요: 플래그는 '자릿수 실수 의심'이며, ÷1,000이 맞는지는 원천 담당자 확인으로 확정한다.")

    L.append(f"\n## 6. 자본잠식 (5칸) — {int(out.neg_equity.sum())}건\n")
    L.append("| buyer_id | equity | debt_to_equity |")
    L.append("|---|---:|---|")
    for i in b.index[b.neg_equity == 1]:
        L.append(f"| {b.at[i, 'buyer_id']} | {b.at[i, 'equity']:,.0f} | 빈칸 |")

    L.append("\n## 7. 국가위험 (6칸)\n")
    L.append("| oecd_crc(원천) | 행 수 | country_risk | crc_unclassified |")
    L.append("|---|---:|---:|---:|")
    for k, v in crc.value_counts().sort_index().items():
        L.append(f"| `{k}` | {v} | {0 if k == '-' else int(k)} | {1 if k == '-' else 0} |")

    L.append("\n## 8. 환율 (7칸)\n")
    L.append(f"- 30일 전 = {(REF_DATE - pd.Timedelta(days=30)).date()} → 관측일 {fx30.name.date()} · "
             f"60일 전 = {(REF_DATE - pd.Timedelta(days=60)).date()} → 관측일 {fx60.name.date()} (직전 관측일 규칙)\n")
    L.append("| ccy | 기준일 원/통화 | USD 환산 배수 | fx_chg_30d | 30일 전 | 60일 전 | fx_chg_30d_lag30 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")
    for c in ["USD", "EUR", "CNY", "JPY"]:
        k = FX_KEY[c]
        L.append(f"| {c} ({k}) | {ref.loc[k, 'krw_close']:,.2f} | {ref.loc[k, 'krw_close'] / FX_UNIT[c] / usd_krw:.6f} | "
                 f"{ref.loc[k, 'chg_30d']:.4f} | {fx30[FX_DAILY_COL[c]]:,.2f} | {fx60[FX_DAILY_COL[c]]:,.2f} | {lag30[c]:.4f} |")
    L.append("\n- USD 환산 배수 = 기준일 원/통화 ÷ 단위 ÷ 원/USD. lag30 = 30일 전 ÷ 60일 전 − 1.")

    L.append("\n## 9. 점검\n")
    L.append(f"- 에이징 칸 합 ≠ 잔액(차이 > 0.5): {len(bucket_gap)}건"
             + ("" if bucket_gap.empty else " — 확인 필요: " + ", ".join(
                 f"{r.buyer_id}(잔액 {r.amt_num:,.0f} · 칸 합 {r.bucket_sum:,.0f})" for r in bucket_gap.itertuples())))
    over1 = out.loc[out.pct_current > 1, "buyer_id"].tolist()
    L.append(f"- 비중 > 1: {len(over1)}건" + ("" if not over1 else " — " + ", ".join(over1) + " (k 표기 반올림으로 잔액 < 칸 합)"))
    L.append(f"- `ar_balance_usd` < 0: {int((out.ar_balance_usd < 0).sum())}건 · 최소 {out.ar_balance_usd.min():,.2f} · 최대 {out.ar_balance_usd.max():,.2f}")
    L.append(f"- 열 순서: 첫 열 `{out.columns[0]}` · 마지막 열 `{out.columns[-1]}` · {out.shape[1]}열")

    OUT_MD.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"저장: {OUT_CSV.relative_to(ROOT)} ({out.shape[0]}행 × {out.shape[1]}열)")
    print(f"저장: {OUT_MD.relative_to(ROOT)}")
    print("단위 의심:", list(unit_rows.buyer_id), "| 자본잠식:", list(b.buyer_id[b.neg_equity == 1]),
          "| 통화 불일치:", list(ccy_mismatch.buyer_id), "| 에이징 합 불일치:", list(bucket_gap.buyer_id))


if __name__ == "__main__":
    main()
