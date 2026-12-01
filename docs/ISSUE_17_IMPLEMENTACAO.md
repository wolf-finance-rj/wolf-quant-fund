# Issue #17 — QA financeiro, temporal e reproducibilidade (base `main`)

## Escopo

Esta entrega **somente adiciona testes e um gate explícito no CI**; não altera
regras de contabilidade, execução, taxas ou ingestão. O caso versionado
`tests/fixtures/qa_issue17_expected.json` foi calculado manualmente e não é
gerado a partir do resultado do motor (evita teste circular).

O cenário contém duas estratégias (momentum long e pairs short), 5 sessões,
rebalanceamento apenas na primeira sessão observada de fevereiro e março,
0,15% sobre o valor negociado e aluguel de 2% ao ano com ACT/365. O resultado
esperado final é caixa **R$ 969,33** e NAV **R$ 1.034,33**. Durante o mês,
há custos de aluguel de **R$ 0,01** e **R$ 0,13**, cobrados separadamente.

## Como executar

Da raiz do repositório, com Python 3.12:

```bash
uv sync --locked --group dev
uv run pytest tests/financial/test_qa_regressions.py tests/contracts/test_qa_temporal.py tests/integration/test_qa_offline_pipeline.py -v
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```

No Docker Desktop:

```bash
docker compose build app
docker compose run --rm app uv run pytest tests/financial/test_qa_regressions.py tests/contracts/test_qa_temporal.py tests/integration/test_qa_offline_pipeline.py -v
docker compose run --rm checks
```

Em mounts do Docker Desktop no Windows, arquivos podem aparecer com
permissão executável, causando Ruff `EXE002` não relacionado ao código.
Nesse caso diagnostique `git ls-files -s`; corrija permissões na árvore Git
ou execute lint no ambiente Linux do GitHub Actions para o resultado oficial.
Não desabilitar outras regras silenciosamente.

## Proteções

1. **Ledger:** fixtures com valores explícitos verificam caixa, posições,
   NAV, custos, aluguel e negócios. Mutações propositais de preço de execução,
   saldo e NAV devem ser rejeitadas pelo reconciliador.
2. **Tempo:** proibição de `available_at` no futuro, execução no próximo
   pregão (não no fechamento do sinal), invariância do histórico diante de
   alteração em preço futuro e calendário mensal.
3. **Integração offline:** adaptadores em memória -> pipeline de ingestão ->
   Parquet raw/curated -> hash do manifesto -> `run_backtest` -> reconciliação
   -> projeção JSON canônica. Duas rodadas com timestamp fixado têm hashes,
   arquivos e resultados idênticos. Arquivos adulterados são rejeitados.
4. **CI:** passo próprio `Financial and temporal regression gates` com saída
   do pytest e código de erro não-zero em caso de falha, além da suíte geral.

### Limitações conhecidas

- O motor atual **não contabiliza o pagamento de dividendos em caixa**. O
  teste de proventos avalia apenas o ajuste causal da ingestão e seu isolamento
  temporal, sem alegar validação de `dividend cash flow` em backtests.
- Os sinais na integração são sintéticos e determinados por dados disponíveis
  em cada data, **não** um algoritmo completo de Momentum. O pipeline não
  garante linhagem externa de sinais nem evita uma estratégia externa mal
  implementada; isso exigirá contratos de proveniência posteriores.
- Ao usar um timestamp não fixado, o campo `collected_at` do manifesto pode
  mudar entre execuções. A prova de determinismo fixa esse instante.
- O calendário de sessões da fixture é sintético, não uma lista de pregões B3
  completa. A remuneração de caixa por CDI foi testada em #9 e não é assumida
  no cenário de golden-file.

## PR

Referenciar `Closes #17` e manter a branch separada da `main` até revisão.
