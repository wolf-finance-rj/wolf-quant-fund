# Issue #12 — Validação temporal Momentum

A rotina `wqf.validation.momentum` utiliza o motor existente de `wqf.backtest.engine`.
**Não define a estratégia oficial do fundo:** a regra demonstrativa é long/flat em
um único ativo, com quantidade inteira fixa, retorno de fechamento em `lookback`
sessões e limiar parametrizável. A aprovação econômica dos parâmetros é externa
à Issue #12.

## Contrato temporal

- `train_end` e `validation_end` são datas **inclusivas**; `train <= train_end`,
  `train_end < validation <= validation_end`, `test > validation_end`.
- As datas são ordenadas, únicas e exigem ao menos uma sessão em cada período.
- Só o período de **treino** seleciona parâmetros dentre candidatos informados,
  usando maior retorno líquido do treino (empate: primeiro candidato). Nenhum
  ajuste adicional é realizado usando validação ou teste.
- A decisão de Momentum em `t` utiliza apenas `close[t]` e
  `close[t - lookback]`; a ordem é executada em `open[t+1]` pelo motor existente.
  O histórico anterior é permitido como aquecimento de janelas no início de
  validação/teste, sem informações posteriores à data da decisão.
- O backtest final é **contínuo**, sem reiniciar posição/caixa nas fronteiras.
  Os retornos de cada período usam o NAV do fechamento anterior à sua primeira
  sessão; custos e contagem de execuções são atribuídos pela data da execução.
- Não inclui calibração de parâmetros via validação, walk-forward com refitting,
  dados proprietários, dividendos, margem, execução real ou CDI implícito.
  A rotina de exemplo desabilita CDI; não representa uma execução oficial do fundo.

## Exemplo reproduzível (dados sintéticos)

Na raiz do repositório, execute:

```bash
uv sync --group dev
uv run pytest tests/integration/test_momentum_validation.py -v
uv run pytest -q
uv run ruff check .
```

Para gerar `JSON` e `CSV` estruturados (sem exportar preços):

```python
from datetime import date, timedelta
from decimal import Decimal
from wqf.backtest.costs import CostRates
from wqf.backtest.engine import MarketBar
from wqf.validation import (
    MomentumParameters,
    ValidationSplit,
    run_momentum_validation,
    write_report,
)

bars = [
    MarketBar(date(2026, 1, 1) + timedelta(days=i), "PETR4", Decimal(10 + i), Decimal(10 + i))
    for i in range(12)
]
report = run_momentum_validation(
    bars,
    ValidationSplit(date(2026, 1, 5), date(2026, 1, 8)),
    [MomentumParameters(lookback=1), MomentumParameters(lookback=2)],
    starting_cash=Decimal("1000"),
    rates=CostRates(other_rate=Decimal("0.0015"), annual_borrow_rate=Decimal("0.02")),
)
write_report(report, "reports/issue12")
```

Os campos `return_pct` e `max_drawdown_pct` são percentuais, não frações. O
relatório salva datas, métricas por período e parâmetros selecionados. As
observações de mercado usadas em cada decisão devem estar disponíveis de fato
naquele fechamento: a rotina de exemplo assume disponibilidade do fechamento
para decisão depois do pregão, consistente com `TargetSignal.available_at`.
